"""Simulation V2: workcell, collision checking, planning, grippers and sensors.

All tests are offline (no PyBullet). PyBullet integration lives in
``test_tc_sim_pybullet.py``.
"""

from __future__ import annotations

import numpy as np
import pytest

from edgegrip.simulation.config import CameraConfig, GripperConfig, SimulationConfig
from edgegrip.simulation.environment.objects import ObjectRegistry, ObjectSpec
from edgegrip.simulation.environment.workcell import Workcell
from edgegrip.simulation.grippers.adaptive_three_finger import AdaptiveThreeFingerGripper
from edgegrip.simulation.grippers.parallel_jaw import ParallelJawGripper
from edgegrip.simulation.grippers.tool_changer import ToolChanger, ToolChangerError
from edgegrip.simulation.planning.collision_checker import CollisionChecker, ObstacleBox
from edgegrip.simulation.planning.ik import solve_topdown_tip
from edgegrip.simulation.planning.motion_planner import CartesianPlanner, RRTConnectPlanner
from edgegrip.simulation.planning.trajectory import (
    validate_trajectory,
    waypoint_trajectory,
)
from edgegrip.simulation.robot.kinematics import RobotKinematics
from edgegrip.simulation.robot.loader import load_arm_model
from edgegrip.simulation.sensors.depth_camera import DepthCamera
from edgegrip.simulation.sensors.rgb_camera import RGBCamera
from edgegrip.simulation.tasks.pick import PickPose, plan_pick
from edgegrip.simulation.tasks.place import PlacePose, plan_place


def _kinematics() -> RobotKinematics:
    config = SimulationConfig()
    return RobotKinematics(
        load_arm_model(),
        base_position=config.base_position,
        tool_length=config.tool_tip_offset_m,
    )


def _topdown_joints(kinematics: RobotKinematics, x: float, y: float, z: float):
    result = solve_topdown_tip(kinematics, x, y, z)
    assert result.ok, result.reason
    return result.joints


# ------------------------------------------------------------------ TC-SIM-08
def test_tc_sim_08_workcell_and_collision_checker():
    workcell = Workcell()
    summary = workcell.summary()
    assert summary["table_top_z"] == pytest.approx(0.75)
    assert summary["table_half_extents"] == [0.45, 0.28]
    obstacle_names = {item["name"] for item in summary["obstacles"]}
    assert {"back_rail", "divider"} <= obstacle_names
    registry = ObjectRegistry()
    spec = ObjectSpec("block", 0.1, 0.0, 0.79)
    assert spec.to_dict()["mass_kg"] == 0.35
    assert registry.get("block") is None

    kinematics = _kinematics()
    obstacle = ObstacleBox("rail", 0.02, 0.265, 0.79, 0.3, 0.015, 0.04)
    assert obstacle.contains((0.02, 0.265, 0.79))
    assert not obstacle.contains((0.02, 0.40, 0.79))
    assert obstacle.distance((0.02, 0.40, 0.79)) == pytest.approx(0.12, abs=1e-6)
    checker = CollisionChecker(
        kinematics,
        table_top_z=0.75,
        obstacles=(obstacle, ObstacleBox("blocker", 0.15, 0.0, 0.86, 0.02, 0.02, 0.02)),
    )
    joints = _topdown_joints(kinematics, 0.15, 0.0, 0.80)
    report = checker.check_pose(joints)
    assert report.checks > 0
    # With the blocker removed the same pose is collision-free.
    free_checker = CollisionChecker(kinematics, table_top_z=0.75, obstacles=(obstacle,))
    free = free_checker.check_pose(joints)
    assert free.collides is False, free.reasons
    blocked = checker.check_pose(joints)
    assert blocked.collides is True
    assert any("blocker" in reason or "table" in reason for reason in blocked.reasons)
    out_of_limits = free_checker.check_pose((0.0, -3.0, 0.0, 0.0, 0.0, 0.0))
    assert out_of_limits.collides is True and out_of_limits.reasons
    path = free_checker.check_path([joints, joints])
    assert path.collides is False
    assert free_checker.edge_free(_topdown_joints(kinematics, 0.15, 0.0, 0.86), joints)


# ------------------------------------------------------------------ TC-SIM-09
def test_tc_sim_09_pick_place_and_rrt_plans_are_valid():
    kinematics = _kinematics()
    checker = CollisionChecker(kinematics, table_top_z=0.75)
    start = _topdown_joints(kinematics, 0.15, 0.0, 0.92)
    assert checker.check_pose(start).collides is False
    planner = CartesianPlanner(kinematics, checker)
    pick = plan_pick(planner, start, PickPose(0.15, 0.0, 0.80), use_rrt=True)
    assert pick.ok, pick.reasons
    assert len(pick.waypoints) == 3
    assert len(pick.path) >= 2
    place = plan_place(planner, start, PlacePose(0.12, 0.05, 0.80), use_rrt=True)
    assert place.ok, place.reasons
    assert len(place.waypoints) == 3
    pick_pose = PickPose(0.15, 0.0, 0.80)
    assert [item["z"] for item in pick_pose.waypoints()] == pytest.approx([0.90, 0.80, 0.90])
    place_pose = PlacePose(0.12, 0.05, 0.80)
    assert [item["z"] for item in place_pose.waypoints()] == pytest.approx([0.90, 0.80, 0.90])
    unreachable = plan_pick(planner, start, PickPose(2.0, 2.0, 1.0), use_rrt=False)
    assert unreachable.status == "UNREACHABLE"
    assert unreachable.reasons
    rrt = RRTConnectPlanner(kinematics, checker)
    goal = _topdown_joints(kinematics, 0.10, -0.08, 0.86)
    segment = rrt.plan(start, goal)
    assert segment.ok, segment.reasons
    assert segment.path[0] == pytest.approx(start)
    assert segment.path[-1] == pytest.approx(goal)
    assert segment.collision_checks > 0
    trajectory = waypoint_trajectory(
        [(start, None), (goal, None)],
        velocity_limits=kinematics.velocity_limits,
        samples_per_segment=12,
    )
    assert trajectory.joint_count == 6
    assert trajectory.duration_s > 0
    ok, problems = validate_trajectory(
        trajectory,
        lower_limits=kinematics.lower_limits,
        upper_limits=kinematics.upper_limits,
        velocity_limits=kinematics.velocity_limits,
    )
    assert ok, problems


# ------------------------------------------------------------------ TC-SIM-10
def test_tc_sim_10_tool_changer_attaches_and_clamps_both_grippers():
    kinematics = _kinematics()
    changer = ToolChanger(kinematics)
    assert changer.available_tools == ("parallel", "three_finger")
    assert changer.attached is False
    with pytest.raises(ToolChangerError):
        changer.opening_command(0.02)
    with pytest.raises(ToolChangerError):
        changer.attach("no_such_tool")
    attached = changer.attach("parallel")
    assert attached["attached"] is True
    assert attached["tool_name"] == "parallel"
    assert attached["gripper"]["finger_count"] == 2
    high = changer.opening_command(0.25)
    assert high["target_opening_m"] == pytest.approx(0.085)
    low = changer.opening_command(-0.01)
    assert low["target_opening_m"] == pytest.approx(0.0)
    gripper = changer.gripper
    gripper.set_contact_state([1, 1])
    assert gripper.state.grasp_valid is True
    gripper.set_contact_state([1, 0])
    assert gripper.state.grasp_valid is False
    switched = changer.attach("three_finger")
    assert switched["attached"] is True
    assert switched["tool_name"] == "three_finger"
    assert switched["gripper"]["finger_count"] == 3
    three = changer.gripper
    three.set_contact_state([1, 0, 1])
    assert three.state.grasp_valid is True
    three.set_contact_state([1, 0, 0])
    assert three.state.grasp_valid is False
    closed = changer.adaptive_close([])
    assert closed["finger_count"] == 3
    assert changer.detach()["attached"] is False
    assert changer.gripper is None

    config = GripperConfig(parallel_max_opening_m=0.06)
    parallel = ParallelJawGripper(config)
    parallel.command(0.2)
    assert parallel.state.target_opening_m == pytest.approx(0.06)
    assert parallel.command_force == pytest.approx(config.parallel_force_n)
    adaptive = AdaptiveThreeFingerGripper()
    assert len(adaptive.targets_for_opening(0.04)) == 3
    assert adaptive.validate_grasp([1, 1, 0]) is True


# ------------------------------------------------------------------ TC-SIM-11
def test_tc_sim_11_camera_projection_and_depth_round_trip():
    config = CameraConfig()
    camera = RGBCamera(config)
    calibration = camera.calibration_dict()
    assert calibration["width"] == config.width
    assert calibration["height"] == config.height
    assert len(camera.view_matrix()) == 16
    assert len(camera.projection_matrix()) == 16
    point = (0.15, 0.05, config.table_plane_z)
    projected = camera.project(point)
    assert projected is not None
    u, v, depth = projected
    assert 0 <= u <= config.width and 0 <= v <= config.height
    plane_point = camera.pixel_to_plane(u, v, config.table_plane_z)
    assert plane_point is not None
    assert plane_point[0] == pytest.approx(point[0], abs=1e-6)
    assert plane_point[1] == pytest.approx(point[1], abs=1e-6)
    assert camera.project(tuple(camera.eye + camera.forward * -1.0)) is None
    assert camera.pixel_to_plane(u, v, config.eye[2] + 5.0) is None
    depth_camera = DepthCamera(camera)
    near, far = depth_camera.near, depth_camera.far
    assert depth_camera.depth_buffer_to_meters([0.0])[0] == pytest.approx(near)
    assert depth_camera.depth_buffer_to_meters([1.0])[0] == pytest.approx(far)
    depth_m = np.full((config.height, config.width), depth)
    world = depth_camera.pixel_to_world(depth_m, u, v)
    assert world is not None
    assert world[0] == pytest.approx(point[0], abs=2e-3)
    assert world[1] == pytest.approx(point[1], abs=2e-3)
    assert world[2] == pytest.approx(point[2], abs=2e-3)
    cloud = depth_camera.pointcloud(depth_m, stride=160)
    assert cloud.shape[1] == 3 and cloud.shape[0] >= 1
    far_depth = np.full((config.height, config.width), far * 2.0)
    assert depth_camera.pointcloud(far_depth, stride=160).shape[0] == 0
    assert depth_camera.depth_at_pixel(depth_m, -1, 0) is None

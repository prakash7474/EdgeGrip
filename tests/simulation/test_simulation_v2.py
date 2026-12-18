"""Tests for EdgeGrip Simulation V2 (offline, no PyBullet required)."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from edgegrip.simulation.config import (
    ARM_URDF,
    GRIPPER_URDFS,
    SimulationConfig,
    load_robot_spec,
)
from edgegrip.simulation.control.joint_controller import JointController
from edgegrip.simulation.control.trajectory_controller import TrajectoryController
from edgegrip.simulation.environment.obstacles import DEFAULT_OBSTACLES
from edgegrip.simulation.environment.workcell import Workcell
from edgegrip.simulation.grippers.adaptive_three_finger import AdaptiveThreeFingerGripper
from edgegrip.simulation.grippers.parallel_jaw import ParallelJawGripper
from edgegrip.simulation.grippers.tool_changer import ToolChanger, ToolChangerError
from edgegrip.simulation.planning.collision_checker import CollisionChecker
from edgegrip.simulation.planning.ik import solve_topdown_tip
from edgegrip.simulation.planning.motion_planner import CartesianPlanner, RRTConnectPlanner
from edgegrip.simulation.planning.trajectory import (
    quintic_trajectory,
    validate_trajectory,
    waypoint_trajectory,
)
from edgegrip.simulation.robot.dynamics import max_supported_payload, validate_payload
from edgegrip.simulation.robot.kinematics import RobotKinematics, downward_orientation
from edgegrip.simulation.robot.loader import load_arm_model, load_gripper_model
from edgegrip.simulation.safety.emergency_stop import EmergencyStop, EmergencyStopActive
from edgegrip.simulation.safety.limits import enforce_joint_limits, limits_from_kinematics
from edgegrip.simulation.sensors.depth_camera import DepthCamera
from edgegrip.simulation.sensors.rgb_camera import RGBCamera
from edgegrip.simulation.tasks.place import PlacePose, plan_place
from edgegrip.simulation.tasks.pick import PickPose, plan_pick

BASE = (-0.30, -0.05, 0.75)
HOME = (0.0, -1.39, 2.17, 0.0, 0.79, 0.0)


@pytest.fixture(scope="module")
def model():
    return load_arm_model()


@pytest.fixture(scope="module")
def kinematics(model):
    return RobotKinematics(model, base_position=BASE, tool_length=0.085)


@pytest.fixture(scope="module")
def checker(kinematics):
    return CollisionChecker(
        kinematics,
        table_top_z=0.75,
        obstacles=tuple(obstacle.to_box() for obstacle in DEFAULT_OBSTACLES),
    )


# 1. URDF loading
def test_urdf_loading_and_validation(model):
    assert model.name == "edgegrip_industrial_arm_v2"
    assert len(model.links) == 8
    assert model.total_mass_kg > 15.0
    for link in model.links.values():
        assert link.inertial.mass > 0
        assert link.has_visual and link.has_collision
    for tool in ("parallel", "three_finger"):
        gripper = load_gripper_model(tool)
        assert gripper.links
    spec = load_robot_spec()
    assert spec.payload_target_kg == 2.0
    dims = spec.dimensions_m
    assert dims["base_diameter"] == 0.18
    assert dims["upper_arm_length"] == 0.35
    assert dims["forearm_length"] == 0.30
    assert dims["wrist_assembly_length"] == 0.16
    assert abs(
        dims["upper_arm_length"] + dims["forearm_length"] + dims["wrist_assembly_length"] - 0.81
    ) < 1e-9
    assert ARM_URDF.exists() and all(path.exists() for path in GRIPPER_URDFS.values())


# 2. Six-joint detection
def test_six_revolute_joints_detected(model, kinematics):
    assert len(model.revolute_joints) == 6
    assert kinematics.joint_names == (
        "J1_base", "J2_shoulder", "J3_elbow",
        "J4_wrist_roll", "J5_wrist_pitch", "J6_wrist_yaw",
    )
    assert len(set(kinematics.joint_names)) == 6
    assert len(kinematics.lower_limits) == 6


# 3. Joint-limit enforcement
def test_joint_limits_are_enforced(kinematics):
    limits = limits_from_kinematics(kinematics)
    assert enforce_joint_limits(HOME, limits) == HOME
    with pytest.raises(ValueError):
        enforce_joint_limits((0.0, 0.0, 0.0, 0.0, 0.0, math.radians(190)), limits)
    with pytest.raises(ValueError):
        enforce_joint_limits((0.0, 0.0), limits)
    controller = JointController(kinematics)
    with pytest.raises(ValueError):
        controller.command((0.0, math.radians(130), 0.0, 0.0, 0.0, 0.0))
    assert kinematics.clamp_joints((10.0, -10.0, 0.0, 0.0, 0.0, 0.0))[0] == pytest.approx(
        kinematics.upper_limits[0]
    )


# 4. Forward kinematics
def test_forward_kinematics_matches_urdf_chain(kinematics):
    result = kinematics.forward(HOME)
    assert result.flange_position[2] > 0.75
    assert result.tip_position[2] < result.flange_position[2]
    # Tool +X points straight down at the home pose.
    assert result.flange[:3, 0] == pytest.approx([0.0, 0.0, -1.0], abs=1e-3)
    # Zero pose: arm extends along +X from the base.
    zero = kinematics.forward((0.0, 0.0, 0.0, 0.0, 0.0, 0.0))
    assert zero.tip_position[0] == pytest.approx(BASE[0] + 0.35 + 0.30 + 0.16 + 0.085, abs=1e-6)
    assert zero.tip_position[2] == pytest.approx(BASE[2] + 0.295, abs=1e-6)
    # Jacobian has six columns and finite values.
    jac = kinematics.jacobian(HOME)
    assert jac.shape == (6, 6)
    assert np.all(np.isfinite(jac))


# 5. Inverse kinematics
@pytest.mark.parametrize(
    "target",
    [
        (0.005, 0.045, 0.768),
        (0.100, -0.145, 0.768),
        (0.160, 0.030, 0.868),
        (0.205, -0.105, 0.968),
    ],
)
def test_inverse_kinematics_reaches_workspace_targets(kinematics, target):
    result = solve_topdown_tip(kinematics, *target, yaw=0.3)
    assert result.ok, result.reason
    assert result.pos_error < 1e-3
    assert result.rot_error < 5e-3
    tip = kinematics.tip_position(result.joints)
    assert math.dist(tip, target) < 2e-3
    valid, problems = kinematics.validate_joints(result.joints)
    assert valid, problems


def test_inverse_kinematics_reports_unreachable_target(kinematics):
    result = solve_topdown_tip(kinematics, 2.0, 2.0, 1.0)
    assert not result.ok
    assert result.joints is None


# 6. Joint trajectory tracking
def test_quintic_trajectory_endpoints_and_limits(kinematics):
    start = HOME
    goal = (0.2, -1.2, 2.0, 0.1, 0.7, 0.2)
    trajectory = quintic_trajectory(
        start, goal, velocity_limits=kinematics.velocity_limits, samples=40
    )
    assert trajectory.positions[0] == pytest.approx(start)
    assert trajectory.positions[-1] == pytest.approx(goal)
    assert np.allclose(trajectory.velocities[0], 0.0, atol=1e-9)
    assert np.allclose(trajectory.velocities[-1], 0.0, atol=1e-9)
    assert np.allclose(trajectory.accelerations[0], 0.0, atol=1e-9)
    valid, problems = validate_trajectory(
        trajectory,
        lower_limits=kinematics.lower_limits,
        upper_limits=kinematics.upper_limits,
        velocity_limits=kinematics.velocity_limits,
    )
    assert valid, problems


def test_trajectory_controller_tracks_joint_targets(kinematics):
    controller = JointController(kinematics)
    goal = (0.2, -1.2, 2.0, 0.1, 0.7, 0.2)
    trajectory = waypoint_trajectory(
        [(HOME, None), (goal, None)],
        velocity_limits=kinematics.velocity_limits,
        samples_per_segment=10,
    )
    result = TrajectoryController(controller, trajectory, EmergencyStop()).execute()
    assert result.status == "COMPLETED"
    assert result.samples_executed == len(trajectory.times)
    assert result.final_error_rad < 1e-6
    assert controller.joint_positions() == pytest.approx(goal)


def test_emergency_stop_interrupts_trajectory(kinematics):
    controller = JointController(kinematics)
    stop = EmergencyStop()
    stop.trigger("test stop")
    trajectory = quintic_trajectory(HOME, (0.2, -1.2, 2.0, 0.1, 0.7, 0.2), duration=1.0)
    result = TrajectoryController(controller, trajectory, stop).execute()
    assert result.status == "EMERGENCY_STOP"
    assert result.samples_executed == 0
    with pytest.raises(EmergencyStopActive):
        stop.check()


# 7. Collision detection
def test_collision_checker_detects_table_and_obstacles(kinematics, checker):
    assert not checker.check_pose(HOME).collides
    # A top-down pose whose tool tip is below the table top.
    low_target = solve_topdown_tip(kinematics, 0.10, 0.0, 0.70)
    assert low_target.ok, low_target.reason
    low = kinematics.forward(low_target.joints)
    assert low.tip_position[2] < 0.75
    report = checker.check_pose(low_target.joints)
    assert report.collides
    assert any("table" in reason for reason in report.reasons)
    # Out-of-limit joints are rejected by the collision checker too.
    assert checker.check_pose((0.0, 0.0, 0.0, 0.0, 0.0, 4.0)).collides


def test_rrt_connect_plans_collision_free_path(kinematics, checker):
    goal = (0.2, -1.2, 2.0, 0.1, 0.7, 0.2)
    planner = RRTConnectPlanner(kinematics, checker, max_iterations=400)
    plan = planner.plan(HOME, goal)
    assert plan.ok, plan.reasons
    assert plan.path[0] == pytest.approx(HOME)
    assert plan.path[-1] == pytest.approx(goal)
    assert not checker.check_path(plan.path).collides


# 8. Gripper attachment and detachment
def test_tool_changer_attach_detach_and_identity(kinematics):
    changer = ToolChanger(kinematics)
    assert not changer.attached
    status = changer.attach("parallel")
    assert status["attached"] is True
    assert status["tool_name"] == "parallel"
    assert status["attachment_valid"] is True
    status = changer.attach("three_finger")
    assert status["tool_name"] == "three_finger"
    assert status["gripper"]["finger_count"] == 3
    status = changer.detach()
    assert status["attached"] is False
    assert status["tool_name"] is None
    with pytest.raises(ToolChangerError):
        changer.attach("unknown_tool")
    with pytest.raises(ToolChangerError):
        changer.opening_command(0.02)


# 9. Gripper opening and closing
def test_parallel_jaw_synchronized_opening():
    gripper = ParallelJawGripper()
    gripper.command(0.06)
    assert gripper.state.target_opening_m == pytest.approx(0.06)
    left, right = gripper.state.finger_positions
    assert left == pytest.approx(0.03)
    assert right == pytest.approx(-0.03)
    assert gripper.opening_from_positions([left, right]) == pytest.approx(0.06)
    gripper.command(0.5)
    assert gripper.state.target_opening_m == pytest.approx(gripper.max_opening_m)
    gripper.set_contact_state([1, 1])
    assert gripper.state.grasp_valid is True
    gripper.set_contact_state([1, 0])
    assert gripper.state.grasp_valid is False


def test_three_finger_independent_control_and_adaptive_close():
    gripper = AdaptiveThreeFingerGripper()
    gripper.command(0.085)
    assert len(gripper.state.finger_positions) == 3
    assert all(v == pytest.approx(gripper.open_angle_rad) for v in gripper.state.finger_positions)
    gripper.command_independent([0.1, -0.2, 0.0])
    assert gripper.state.finger_positions == pytest.approx([0.1, -0.2, 0.0])
    gripper.set_contact_state([1, 1, 0])
    assert gripper.state.grasp_valid is True
    gripper.set_contact_state([1, 0, 0])
    assert gripper.state.grasp_valid is False
    # Adaptive close without physics moves each finger to its closed limit.
    gripper.adaptive_close([])
    assert all(v == pytest.approx(gripper.closed_angle_rad) for v in gripper.state.finger_positions)


# 10. Physical object contact (logic-level; physics test is in the pybullet module)
def test_contact_validation_requires_finger_contact():
    gripper = ParallelJawGripper()
    assert gripper.update_contacts([]) == 0
    assert gripper.state.grasp_valid is False
    gripper.set_contact_state([2, 2])
    assert gripper.state.finger_contacts == 4
    assert gripper.state.grasp_valid is True


# 11. Payload testing
def test_payload_target_validation():
    checks = validate_payload(2.0)
    assert len(checks) == 6
    assert all(check.within_limit for check in checks)
    assert any(check.estimated_torque_nm > 0 for check in checks)
    heavy = validate_payload(100.0)
    assert not all(check.within_limit for check in heavy)
    assert max_supported_payload() >= 2.0


# 12. RGB camera
def test_rgb_camera_projection_and_calibration():
    camera = RGBCamera()
    calibration = camera.calibration_dict()
    assert calibration["width"] == 640 and calibration["height"] == 480
    point = (0.05, 0.0, 0.75)
    projected = camera.project(point)
    assert projected is not None
    u, v, depth = projected
    assert 0 <= u <= 640 and 0 <= v <= 480 and depth > 0
    table_xy = camera.pixel_to_plane(u, v, 0.75)
    assert table_xy == pytest.approx((point[0], point[1]), abs=1e-6)
    world = camera.camera_to_world(camera.world_to_camera(point))
    assert world == pytest.approx(point, abs=1e-9)


# 13. Depth camera
def test_depth_camera_conversion_and_pointcloud():
    camera = RGBCamera()
    depth_camera = DepthCamera(camera)
    near, far = depth_camera.near, depth_camera.far
    # Buffer value 0 maps to near, 1 maps to far.
    assert depth_camera.depth_buffer_to_meters(np.array([[0.0]]))[0, 0] == pytest.approx(near)
    assert depth_camera.depth_buffer_to_meters(np.array([[1.0]]))[0, 0] == pytest.approx(far)
    # Round-trip a known depth through the buffer mapping.
    z = 1.2
    buffer = (far - far * near / z) / (far - near)
    assert depth_camera.depth_buffer_to_meters(np.array([[buffer]]))[0, 0] == pytest.approx(z)
    depth = np.full((480, 640), z)
    cloud = depth_camera.pointcloud(depth, stride=160)
    assert cloud.shape[0] > 0 and cloud.shape[1] == 3
    assert np.all(np.isfinite(cloud))
    world = depth_camera.pixel_to_world(depth, 320, 240)
    assert world is not None
    assert world[2] < 1.34


# 14. Pick-and-place planning
def test_pick_and_place_planning_is_collision_free(kinematics, checker):
    planner = CartesianPlanner(kinematics, checker)
    pick = plan_pick(planner, HOME, PickPose(0.005, 0.045, 0.768, yaw=0.3))
    assert pick.ok, pick.reasons
    assert len(pick.waypoints) == 3
    assert not checker.check_path(pick.path).collides
    place = plan_place(planner, pick.waypoints[-1], PlacePose(0.20, 0.05, 0.795, yaw=0.3))
    assert place.ok, place.reasons
    assert not checker.check_path(place.path).collides


# 15. API integration
def test_robot_lab_api_exposes_six_axis_simulation_controls():
    from fastapi.testclient import TestClient

    from edgegrip.robot_lab.config import LabConfig
    from edgegrip.robot_lab.engine import RobotLabEngine
    from ui.server import create_app

    engine = RobotLabEngine(LabConfig())
    client = TestClient(create_app(demo=True, robot_lab=engine))

    status = client.get("/api/robot-lab/status").json()
    assert status["arm"]["dof"] == 6
    assert len(status["arm"]["joint_names"]) == 6
    assert status["arm"]["end_effector"]["position"]
    assert status["tool"]["tool_name"] == "parallel"

    joints = client.post(
        "/api/robot-lab/joints",
        json={"joints": [0.0, -1.39, 2.17, 0.0, 0.79, 0.0]},
    )
    assert joints.status_code == 200
    assert joints.json()["ok"] is True

    bad = client.post(
        "/api/robot-lab/joints",
        json={"joints": [0.0, 0.0, 0.0, 0.0, 0.0, 4.0]},
    )
    assert bad.status_code == 400

    tool = client.post("/api/robot-lab/tool", json={"tool": "three_finger"})
    assert tool.status_code == 200
    assert tool.json()["tool"]["tool_name"] == "three_finger"

    gripper = client.post("/api/robot-lab/gripper", json={"action": "close"})
    assert gripper.status_code == 200
    assert gripper.json()["ok"] is True

    detach = client.post("/api/robot-lab/tool/detach", json={})
    assert detach.status_code == 200
    assert detach.json()["tool"]["attached"] is False

    refused = client.post("/api/robot-lab/gripper", json={"action": "close"})
    assert refused.status_code == 400

    telemetry = client.get("/api/robot-lab/telemetry")
    assert telemetry.status_code == 200
    assert telemetry.json()["simulation_only"] is True


# 16. Dashboard integration
def test_dashboard_has_six_axis_controls_and_no_legacy_panda():
    from fastapi.testclient import TestClient

    from ui.server import create_app

    client = TestClient(create_app(demo=True))
    html = client.get("/").text
    for element in (
        'id="rl-joint-inputs"',
        'id="rl-apply-joints"',
        'id="rl-tool-select"',
        'id="rl-attach-tool"',
        'id="rl-detach-tool"',
        'id="rl-gripper-open"',
        'id="rl-gripper-close"',
        'id="rl-ee-pose"',
        'id="rl-workcell"',
        'id="rl-frame"',
    ):
        assert element in html
    assert 'data-screen="panda"' not in html
    assert 'href="#/panda"' not in html
    script = client.get("/static/app.js").text
    for endpoint in (
        "/api/robot-lab/joints",
        "/api/robot-lab/tool",
        "/api/robot-lab/tool/detach",
        "/api/robot-lab/gripper",
        "/api/robot-lab/telemetry",
    ):
        assert endpoint in script
    assert "loadPanda" not in script


# 17. Existing EdgeGrip regression: Robot Lab pipeline uses the six-axis arm
def test_robot_lab_pick_pipeline_with_six_axis_arm():
    from edgegrip.robot_lab.config import LabConfig
    from edgegrip.robot_lab.engine import RobotLabEngine
    from edgegrip.robot_lab.types import AutonomyMode

    engine = RobotLabEngine(LabConfig())
    engine.set_mode(AutonomyMode.AUTO_SIMULATION)
    engine.infer()
    task = engine.create_task("Pick the screwdriver.")
    assert task.state.value == "OBJECT_SELECTED"
    task = engine.plan_task(task.task_id)
    assert task.state.value == "AWAITING_APPROVAL", task.reasons
    assert len(task.motion_plan.waypoints[0].joints) == 6
    task = engine.execute_task(task.task_id)
    assert task.state.value == "COMPLETED", task.reasons
    assert task.result["execution"]["lift_verified"] is True


# 18. Robot Lab uses the single Simulation V2 arm/camera configuration
def test_robot_lab_config_matches_simulation_v2():
    from edgegrip.robot_lab.config import (
        ArmConfig,
        CameraConfig as LabCameraConfig,
        LabConfig,
    )
    from edgegrip.simulation.config import (
        CameraConfig as SimulationCameraConfig,
        SimulationConfig,
        load_robot_spec,
    )

    spec = load_robot_spec()
    sim = SimulationConfig()
    arm = ArmConfig()
    dims = spec.dimensions_m

    assert arm.joint_names == spec.joint_names
    assert arm.joint_limits == spec.joint_limits_rad
    assert arm.shoulder_height == dims["shoulder_height_from_ground"]
    assert arm.upper_arm_m == dims["upper_arm_length"]
    assert arm.forearm_m == dims["forearm_length"]
    assert arm.wrist_to_tool_m == dims["wrist_assembly_length"]
    assert (arm.base_x, arm.base_y, arm.base_z) == sim.base_position

    lab_camera = LabCameraConfig()
    sim_camera = SimulationCameraConfig()
    for field_name in (
        "width", "height", "fov_deg", "eye", "target", "up",
        "table_plane_z", "settle_steps",
    ):
        assert getattr(lab_camera, field_name) == getattr(sim_camera, field_name)

    lab = LabConfig()
    assert lab.table_top_z == sim.table_top_z
    assert lab.table_half_extents == sim.table_half_extents

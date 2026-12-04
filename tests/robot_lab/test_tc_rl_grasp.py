"""TC-RL grasp planning tests: valid grasps, hand limits and collisions."""

from __future__ import annotations

from dataclasses import replace

from edgegrip.robot_lab.calibration import pinhole_homography
from edgegrip.robot_lab.config import LabConfig, ObstacleBox
from edgegrip.robot_lab.grasp.planner import GraspPlanner
from edgegrip.robot_lab.motion.collision_checker import CollisionChecker
from edgegrip.robot_lab.motion.kinematics import ArmKinematics
from edgegrip.robot_lab.perception import MockPerceptionAdapter
from edgegrip.robot_lab.types import AutonomyMode, ObjectGeometry

from .conftest import make_engine


def _planner(config: LabConfig) -> GraspPlanner:
    kinematics = ArmKinematics(config.arm)
    return GraspPlanner(
        config, kinematics, CollisionChecker(config, kinematics),
    )


def _screwdriver_box(config: LabConfig):
    calibration = pinhole_homography(config.camera)
    adapter = MockPerceptionAdapter(config, calibration)
    detections = [item for item in adapter.detect().detections if item.label == "screwdriver"]
    assert len(detections) == 1
    return calibration, detections[0]


def test_tc_rl_09_valid_grasp_candidate_is_generated():
    engine = make_engine()
    engine.set_mode(AutonomyMode.PLAN_ONLY)
    engine.infer()
    task = engine.create_task("Pick the screwdriver.")
    task = engine.plan_task(task.task_id)

    assert task.state.value == "AWAITING_APPROVAL"
    plan = task.grasp_plan
    assert plan is not None and plan.status == "VALID"
    assert plan.selected is not None
    selected = plan.selected
    assert selected.valid is True
    assert selected.rejection_reasons == []
    assert 0 < selected.opening_m <= engine.config.hand.max_opening_m
    assert selected.quality > 0
    assert task.motion_plan is not None and task.motion_plan.status == "VALID"


def test_tc_rl_10_invalid_finger_opening_is_rejected():
    config = LabConfig()
    planner = _planner(config)
    geometry = ObjectGeometry(
        center_x=0.02, center_y=0.04, length_m=0.20, width_m=0.12,
        yaw_rad=0.0, height_m=0.03, grasp_width_m=0.12,
    )
    plan = planner.plan(
        track_id="track-001", label="wrench", geometry=geometry, confidence=0.9,
    )

    assert plan.status == "NO_VALID_GRASP"
    assert plan.selected is None
    assert any("finger_opening_exceeds_limit" in reason for reason in plan.reasons)
    assert all(candidate.valid is False for candidate in plan.candidates)


def test_tc_rl_11_candidate_colliding_with_an_obstacle_is_rejected():
    base_config = LabConfig()
    calibration, detection = _screwdriver_box(base_config)
    object_x, object_y = calibration.image_point_to_table(*detection.box.center)
    blocked = replace(
        base_config,
        obstacles=(
            ObstacleBox(
                "test_block", object_x, object_y, base_config.table_top_z + 0.06,
                half_x=0.08, half_y=0.08, half_z=0.08,
            ),
        ),
    )
    planner = _planner(blocked)
    geometry = planner.geometry_for(detection.box, calibration, label="screwdriver")
    plan = planner.plan(
        track_id="track-001", label="screwdriver", geometry=geometry, confidence=0.9,
    )

    assert plan.status == "NO_VALID_GRASP"
    assert any("collision" in reason for reason in plan.reasons), plan.reasons
    assert any(
        "test_block" in reason for reason in plan.reasons
    ), "the blocking obstacle must be named in the rejection"


def test_tc_rl_19_perception_to_grasp_planning_integration():
    engine = make_engine()
    engine.set_mode(AutonomyMode.PLAN_ONLY)
    objects = engine.infer()["inventory"]["objects"]
    screwdriver = next(obj for obj in objects if obj["label"] == "screwdriver")

    task = engine.create_task("Pick the screwdriver.")
    task = engine.plan_task(task.task_id)

    plan = task.grasp_plan
    assert plan is not None and plan.status == "VALID"
    assert plan.track_id == screwdriver["track_id"]
    selected = plan.selected
    distance = (
        (selected.grasp_x - screwdriver["location"]["x"]) ** 2
        + (selected.grasp_y - screwdriver["location"]["y"]) ** 2
    ) ** 0.5
    assert distance <= 0.06
    assert plan.geometry is not None
    assert plan.geometry.source == "catalog_prior"

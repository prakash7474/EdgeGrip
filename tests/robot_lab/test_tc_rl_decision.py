"""TC-RL decision tests: deterministic target selection and no-target paths."""

from __future__ import annotations

from edgegrip.robot_lab.config import LabConfig
from edgegrip.robot_lab.types import AutonomyMode

from .conftest import detection, make_engine, make_scripted_engine


def test_tc_rl_05_requested_screwdriver_is_selected():
    engine = make_engine()
    engine.set_mode(AutonomyMode.PLAN_ONLY)
    engine.infer()

    task = engine.create_task("Pick the screwdriver.")

    assert task.state.value == "OBJECT_SELECTED"
    assert task.label == "screwdriver"
    selected = engine.inventory.get(task.track_id)
    assert selected is not None
    assert selected.label == "screwdriver"
    assert selected.state.value == "reserved"


def test_tc_rl_06_missing_requested_target_produces_no_target(config):
    engine = make_engine(config, detections=[])
    task = engine.create_task("Pick the hammer.")

    assert task.state.value == "NO_TARGET"
    assert task.track_id is None
    assert any("no reachable hammer" in reason for reason in task.reasons)
    assert engine.inventory.all_objects() == []


def test_tc_rl_07_multiple_candidates_use_the_defined_selection_policy(
    config, calibration,
):
    engine, _ = make_scripted_engine(
        config,
        [
            detection(calibration, "screwdriver", -0.02, 0.02),
            detection(calibration, "screwdriver", 0.12, 0.0),
        ],
    )
    engine.infer()

    ambiguous = engine.create_task("Pick the screwdriver.")
    assert ambiguous.state.value == "AMBIGUOUS_TARGET"
    assert len(ambiguous.selection["candidates"]) == 2

    nearest = engine.create_task("Pick the nearest reachable screwdriver.")
    assert nearest.state.value == "OBJECT_SELECTED"
    selected = engine.inventory.get(nearest.track_id)
    assert selected is not None
    chosen_distance = engine.selector.robot_distance(selected)
    other = [
        obj for obj in engine.inventory.all_objects() if obj.track_id != selected.track_id
    ]
    assert all(chosen_distance <= engine.selector.robot_distance(candidate) for candidate in other)


def test_tc_rl_08_object_outside_workspace_is_rejected(config, calibration):
    engine, _ = make_scripted_engine(
        config,
        [
            detection(calibration, "screwdriver", 0.70, 0.20),
            detection(calibration, "screwdriver", 0.004, 0.04),
        ],
    )
    payload = engine.infer()
    outside = [obj for obj in payload["inventory"]["objects"] if not obj["reachable"]]
    assert outside, "the far fixture object should be unreachable"
    assert outside[0]["rejection_reason"] == "outside_workspace"

    task = engine.create_task("Pick the nearest reachable screwdriver.")
    assert task.state.value == "OBJECT_SELECTED"
    assert engine.inventory.get(task.track_id).reachable is True


def test_tc_rl_18_perception_to_target_selection_integration():
    engine = make_engine()
    engine.set_mode(AutonomyMode.PLAN_ONLY)
    inventory = engine.infer()["inventory"]["objects"]
    screwdrivers = [obj for obj in inventory if obj["label"] == "screwdriver"]
    assert len(screwdrivers) == 1

    task = engine.create_task("Pick the screwdriver.")

    assert task.state.value == "OBJECT_SELECTED"
    assert task.track_id == screwdrivers[0]["track_id"]
    assert task.selection["status"] == "SELECTED"


def test_tc_rl_25_ambiguous_target_never_starts_motion(config, calibration):
    engine, _ = make_scripted_engine(
        config,
        [
            detection(calibration, "wrench", -0.02, 0.02),
            detection(calibration, "wrench", 0.10, 0.02),
        ],
    )
    engine.set_mode(AutonomyMode.AUTO_SIMULATION)
    engine.infer()
    task = engine.create_task("Pick the wrench.")

    assert task.state.value == "AMBIGUOUS_TARGET"
    assert engine.backend.command_log == []
    assert engine.tasks.active() is None


def test_tc_rl_26_duplicate_execution_is_refused():
    import pytest

    from edgegrip.robot_lab.engine import TaskConflict

    engine = make_engine()
    task = None
    engine.set_mode(AutonomyMode.AUTO_SIMULATION)
    engine.infer()
    task = engine.create_task("Pick the screwdriver.")
    task = engine.plan_task(task.task_id)
    assert task.state.value == "AWAITING_APPROVAL"
    first = engine.execute_task(task.task_id)
    assert first.state.value == "COMPLETED"

    with pytest.raises(TaskConflict):
        engine.execute_task(task.task_id)

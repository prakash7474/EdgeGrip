"""TC-RL pick verification and the camera-to-simulated-pick integration."""

from __future__ import annotations

from fastapi.testclient import TestClient

from edgegrip.robot_lab.config import LabConfig
from edgegrip.robot_lab.perception import GroundingDinoPerception
from edgegrip.robot_lab.types import AutonomyMode
from ui.server import create_app

from .conftest import make_engine, prepare_task


class FailingDetector:
    """Stand-in for a real model that cannot run (missing weights or torch)."""

    def detect(self, *args, **kwargs):
        raise RuntimeError("model weights are unavailable in this environment")


def test_tc_rl_15_successful_finger_contact_is_detected():
    engine = make_engine()
    task = prepare_task(engine, "Pick the screwdriver.")
    executed = engine.execute_task(task.task_id)

    execution = executed.result["execution"]
    assert executed.state.value == "COMPLETED"
    assert execution["contacts"] == engine.config.hand.finger_count
    assert engine.backend.finger_contacts() > 0


def test_tc_rl_16_lift_verification_checks_object_displacement():
    engine = make_engine()
    task = prepare_task(engine, "Pick the wrench.")
    executed = engine.execute_task(task.task_id)

    execution = executed.result["execution"]
    assert execution["lift_verified"] is True
    assert execution["object_lift_m"] >= engine.config.lift_height_m * 0.45
    assert execution["verification_source"] == "simulator_ground_truth"
    assert "COMPLETED" == executed.state.value


def test_tc_rl_17_failed_grasp_is_reported_as_grasp_failed():
    engine = make_engine()
    engine.backend.fail_grasp = True
    task = prepare_task(engine, "Pick the screwdriver.")
    executed = engine.execute_task(task.task_id)

    assert executed.state.value == "GRASP_FAILED"
    execution = executed.result["execution"]
    assert execution["status"] == "GRASP_FAILED"
    assert execution["contacts"] == 0
    assert "contact" in execution["detail"]
    assert engine.tasks.get(task.task_id).state.value == "GRASP_FAILED"


def test_tc_rl_20_complete_camera_to_simulated_pick():
    engine = make_engine()
    engine.set_mode(AutonomyMode.AUTO_SIMULATION)
    perceived = engine.infer()
    assert len(perceived["inventory"]["objects"]) >= 4

    task = engine.create_task("Pick the screwdriver.")
    task = engine.plan_task(task.task_id)
    task = engine.execute_task(task.task_id)

    assert task.state.value == "COMPLETED"
    states = [event.state.value for event in task.history]
    for expected in (
        "OBJECT_SELECTED", "PLANNING", "VALIDATING", "AWAITING_APPROVAL",
        "EXECUTING", "VERIFYING", "COMPLETED",
    ):
        assert expected in states
    assert task.result["execution"]["lift_verified"] is True
    metrics = engine.metrics.summary()
    assert metrics["grasp_trials"] == 1
    assert metrics["grasp_successes"] == 1
    assert metrics["grasp_success_rate"] == 1.0


def test_tc_rl_27_unavailable_real_model_returns_503_not_a_fabricated_result():
    engine = make_engine()
    engine.perception = GroundingDinoPerception(
        engine.config, detector=FailingDetector(),
    )
    app = create_app(demo=True, robot_lab=engine)
    client = TestClient(app)

    response = client.post("/api/robot-lab/perception/run", json={})

    assert response.status_code == 503
    assert "Grounding DINO" in response.json()["detail"]
    assert engine.last_perception is None
    assert engine.inventory.all_objects() == []

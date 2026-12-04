"""TC-RL motion tests: pre-grasp poses, joint limits and emergency stop."""

from __future__ import annotations

import threading

import pytest

from edgegrip.robot_lab.config import LabConfig
from edgegrip.robot_lab.motion.executor import MotionExecutor
from edgegrip.robot_lab.motion.planner import MotionPlanner
from edgegrip.robot_lab.safety import SafetyController
from edgegrip.robot_lab.types import (
    AutonomyMode,
    GraspCandidate,
    GraspPlan,
    ObjectGeometry,
)

from .conftest import SlowMockBackend, make_engine, prepare_task


def test_tc_rl_12_robot_reaches_a_valid_pre_grasp_pose():
    engine = make_engine()
    task = prepare_task(engine, "Pick the screwdriver.")
    assert task.motion_plan is not None

    executed = engine.execute_task(task.task_id)

    assert executed.state.value == "COMPLETED"
    phases = executed.result["execution"]["phases"]
    assert phases[:3] == ["home", "pre_grasp", "approach"]
    assert "close_fingers" in phases and phases[-1] == "lift"
    assert any(entry["action"] == "fingers" for entry in engine.backend.command_log)
    for waypoint in task.motion_plan.waypoints:
        allowed, problems = engine.arm_kinematics.within_limits(waypoint.joints)
        assert allowed, problems
    final = engine.backend.get_joint_positions()
    assert final == pytest.approx(task.motion_plan.waypoints[-1].joints)


def test_tc_rl_13_joint_limit_or_reach_failure_prevents_execution():
    config = LabConfig()
    engine = make_engine(config)
    geometry = ObjectGeometry(
        center_x=1.5, center_y=1.5, length_m=0.2, width_m=0.03,
        yaw_rad=0.0, height_m=0.03,
    )
    candidate = GraspCandidate(
        candidate_id="grasp-99", grasp_x=1.5, grasp_y=1.5,
        grasp_z=config.table_top_z + 0.018, yaw_rad=0.0,
        opening_m=0.04, preshape="spread", approach_z=0.87, lift_z=0.97,
    )
    grasp = GraspPlan(
        track_id="track-001", label="screwdriver", geometry=geometry,
        status="VALID", selected=candidate,
    )
    motion = MotionPlanner(
        config, engine.arm_kinematics, engine.collision_checker,
    ).plan_pick("task-test", grasp)

    assert motion.status == "UNREACHABLE"
    assert any("beyond" in reason for reason in motion.reasons)

    executor = MotionExecutor(engine.backend, config, SafetyController(
        config, mode=AutonomyMode.AUTO_SIMULATION,
    ))
    before = len(engine.backend.command_log)
    with pytest.raises(ValueError):
        executor.execute(motion, track_id="track-001", verification_point=(1.5, 1.5))
    assert len(engine.backend.command_log) == before


def test_tc_rl_14_emergency_stop_interrupts_simulated_movement():
    config = LabConfig()
    backend = SlowMockBackend(config)
    engine = make_engine(config, backend=backend)
    task = prepare_task(engine, "Pick the screwdriver.")
    assert task.motion_plan is not None

    def run() -> None:
        # ExecutionInterrupted is handled by the engine and recorded on the task.
        engine.execute_task(task.task_id)

    thread = threading.Thread(target=run, name="robot-lab-execute", daemon=True)
    thread.start()
    assert backend.started.wait(timeout=5.0), "execution did not start"
    engine.stop()
    thread.join(timeout=10.0)

    assert not thread.is_alive()
    refreshed = engine.tasks.get(task.task_id)
    assert refreshed.state.value == "SAFETY_STOP"
    assert engine.safety.estop is True
    assert engine.safety.execution_allowed()[0] is False

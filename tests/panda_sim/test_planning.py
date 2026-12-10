"""Collision checking, motion planning, trajectories and workspace safety."""

from __future__ import annotations

import math

import pytest

from edgegrip.panda_sim.errors import PandaSimError, SafetyViolation


def test_home_configuration_is_collision_free(engine):
    result = engine.collision.check_configuration(engine.kinematics.get_joint_positions())
    assert not result.collided, result.pairs


def test_direct_joint_plan(engine):
    start = engine.kinematics.get_joint_positions()
    plan = engine.planner.plan_joint_path(start, start)
    assert plan.ok
    assert plan.method == "direct"
    assert plan.path[0] == start


def test_planned_path_stays_within_joint_limits(engine):
    target = [0.0, -0.6, 0.0, -2.2, 0.0, 1.6, 0.7]
    plan = engine.planner.plan_joint_path(engine.kinematics.get_joint_positions(), target)
    assert plan.ok, plan.reasons
    for point in plan.path:
        assert point == pytest.approx(target) or all(
            spec.lower - 1e-6 <= value <= spec.upper + 1e-6
            for spec, value in zip(
                (engine.robot.joints[i] for i in engine.robot.arm_joint_indices), point
            )
        )


def test_trajectory_respects_velocity_limit(engine):
    start = engine.kinematics.get_joint_positions()
    goal = [0.2, -0.7, 0.1, -2.1, 0.0, 1.5, 0.8]
    trajectory = engine.cartesian.trajectories.joint_trajectory([start, goal])
    assert trajectory.duration_s > 0
    assert trajectory.max_velocity_rad_s <= engine.config.max_joint_speed_rad_s
    for point in trajectory.points:
        for velocity in point.velocities:
            assert abs(velocity) <= trajectory.max_velocity_rad_s + 1e-6
    assert trajectory.sample(0.0) == pytest.approx(start)
    assert trajectory.sample(trajectory.duration_s) == pytest.approx(goal)
    assert trajectory.sample(trajectory.duration_s / 2)[2] != pytest.approx(start[2])


def test_workspace_rejects_outside_point(engine):
    reasons = engine.workspace.validate_point((0.0, 0.0, 0.0))
    assert reasons
    reasons = engine.workspace.validate_point((0.45, 0.0, 0.5))
    assert not reasons


def test_cartesian_move_outside_workspace_rejected(engine):
    result = engine.cartesian.move_to_pose((1.5, 0.0, 0.6))
    assert result.status in {"WORKSPACE", "SAFETY"}
    assert result.message


def test_joint_limit_command_rejected(engine):
    with pytest.raises(SafetyViolation):
        engine.move_joints([0.0, 0.0, 0.0, -5.0, 0.0, 0.0, 0.0])


def test_emergency_stop_blocks_motion_and_resume(engine):
    engine.emergency_stop("test stop")
    assert engine.safety.estop.latched
    assert engine.manager.paused
    with pytest.raises(SafetyViolation):
        engine.move_cartesian((0.45, 0.0, 0.6))
    with pytest.raises(PandaSimError):
        engine.resume()
    engine.clear_emergency_stop()
    assert not engine.safety.estop.latched
    assert not engine.manager.paused
    result = engine.move_cartesian((0.45, 0.0, 0.6))
    assert result.ok, result.message


def test_estop_cancels_a_running_task(scene):
    engine = scene
    record = engine.run_pick("Pick the red cube.")
    engine.emergency_stop("operator stop during task")
    final = engine.wait_for_task(record.task_id, timeout=10)
    assert final["state"] == "EMERGENCY_STOP"
    assert not final["success"]
    engine.clear_emergency_stop()

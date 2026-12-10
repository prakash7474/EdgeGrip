"""Inverse kinematics convergence and rejection."""

from __future__ import annotations

import math

import pybullet as p


def test_ik_converges_for_reachable_position(engine):
    target = (0.45, -0.05, 0.60)
    solution = engine.ik.solve(target)
    assert solution.converged, solution.reasons
    assert solution.position_error_m < 0.01
    assert len(solution.joints) == 7
    # Independent confirmation through forward kinematics.
    pose = engine.kinematics.forward_kinematics(solution.joints)
    assert math.dist(pose.position, target) < 0.01


def test_ik_with_orientation(engine):
    target = (0.45, 0.05, 0.55)
    orientation = p.getQuaternionFromEuler([math.pi, 0.0, 0.3])
    solution = engine.ik.solve(target, orientation)
    assert solution.converged, solution.reasons
    assert solution.orientation_error_rad < 0.15


def test_ik_returns_unreachable_for_far_target(engine):
    solution = engine.ik.solve((1.8, 0.0, 0.6))
    assert not solution.converged
    assert solution.reasons


def test_ik_respects_joint_limits(engine):
    solution = engine.ik.solve((0.40, 0.0, 0.48))
    if solution.joints and len(solution.joints) == 7 and all(
        math.isfinite(value) for value in solution.joints
    ):
        for index, value in zip(engine.robot.arm_joint_indices, solution.joints):
            spec = engine.robot.joints[index]
            assert spec.lower - 1e-6 <= value <= spec.upper + 1e-6


def test_ik_solve_checked_raises_for_unreachable(engine):
    import pytest

    from edgegrip.panda_sim.errors import IKFailure

    with pytest.raises(IKFailure):
        engine.ik.solve_checked((2.0, 0.0, 0.6))

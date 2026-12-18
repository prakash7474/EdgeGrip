"""Joint and workspace limit checks."""

from __future__ import annotations

import math

from ..robot.joints import JointLimits
from ..robot.kinematics import RobotKinematics


def limits_from_kinematics(kinematics: RobotKinematics) -> JointLimits:
    return JointLimits(
        lower=kinematics.lower_limits,
        upper=kinematics.upper_limits,
        velocity=kinematics.velocity_limits,
        effort=kinematics.effort_limits,
    )


def enforce_joint_limits(joints, limits: JointLimits) -> tuple[float, ...]:
    if len(joints) != len(limits.lower):
        raise ValueError(f"expected {len(limits.lower)} joint values, got {len(joints)}")
    problems: list[str] = []
    for index, value in enumerate(joints):
        if not math.isfinite(value):
            problems.append(f"joint {index + 1} is not finite")
        elif not limits.allows(index, value):
            problems.append(
                f"joint {index + 1}={math.degrees(value):.1f} deg outside "
                f"[{math.degrees(limits.lower[index]):.1f}, {math.degrees(limits.upper[index]):.1f}]"
            )
    if problems:
        raise ValueError("; ".join(problems))
    return tuple(float(value) for value in joints)


def check_velocity_step(previous, target, limits: JointLimits, dt: float) -> list[str]:
    problems: list[str] = []
    for index, (a, b) in enumerate(zip(previous, target)):
        if dt <= 0:
            continue
        velocity = abs(b - a) / dt
        if velocity > limits.velocity[index] + 1e-6:
            problems.append(
                f"joint {index + 1} velocity {velocity:.2f} rad/s exceeds limit "
                f"{limits.velocity[index]:.2f}"
            )
    return problems

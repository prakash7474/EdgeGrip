"""Input and plan validation for simulation actions."""

from __future__ import annotations

from ..robot.joints import JointLimits
from ..robot.kinematics import RobotKinematics
from .limits import enforce_joint_limits, limits_from_kinematics


def validate_joint_command(
    kinematics: RobotKinematics, joints
) -> tuple[float, ...]:
    limits = limits_from_kinematics(kinematics)
    return enforce_joint_limits(joints, limits)


def validate_payload_mass(mass_kg: float, target_kg: float = 2.0) -> tuple[bool, list[str]]:
    problems: list[str] = []
    if mass_kg <= 0:
        problems.append("payload mass must be positive")
    if mass_kg > target_kg + 1e-9:
        problems.append(
            f"payload {mass_kg:.2f} kg exceeds the {target_kg:.2f} kg design target"
        )
    return not problems, problems


def validate_gripper_opening(
    opening_m: float, minimum_m: float, maximum_m: float
) -> tuple[bool, list[str]]:
    problems: list[str] = []
    if opening_m < minimum_m - 1e-9 or opening_m > maximum_m + 1e-9:
        problems.append(
            f"opening {opening_m:.4f} m outside [{minimum_m:.4f}, {maximum_m:.4f}] m"
        )
    return not problems, problems


def validate_joint_limits(joints, limits: JointLimits) -> tuple[bool, list[str]]:
    try:
        enforce_joint_limits(joints, limits)
    except ValueError as exc:
        return False, [part.strip() for part in str(exc).split(";")]
    return True, []

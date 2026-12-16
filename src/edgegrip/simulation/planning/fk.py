"""Forward kinematics entry point."""

from __future__ import annotations

from ..robot.kinematics import (
    ForwardResult,
    RobotKinematics,
    downward_orientation,
    matrix_to_quaternion,
    quaternion_to_matrix,
    rotation_error,
    rotation_rpy,
)


class ForwardKinematics:
    """Thin wrapper around the URDF-derived serial-chain kinematics."""

    def __init__(self, kinematics: RobotKinematics | None = None) -> None:
        self.kinematics = kinematics or RobotKinematics()

    def solve(self, joints) -> ForwardResult:
        return self.kinematics.forward(joints)

    def pose(self, joints) -> dict:
        return self.solve(joints).to_dict()

    def tip(self, joints) -> tuple[float, float, float]:
        return self.solve(joints).tip_position

    def jacobian(self, joints, *, at_tip: bool = False):
        return self.kinematics.jacobian(joints, at_tip=at_tip)


__all__ = [
    "ForwardKinematics",
    "ForwardResult",
    "RobotKinematics",
    "downward_orientation",
    "matrix_to_quaternion",
    "quaternion_to_matrix",
    "rotation_error",
    "rotation_rpy",
]

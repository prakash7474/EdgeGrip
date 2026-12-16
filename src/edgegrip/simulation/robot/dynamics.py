"""Link dynamics summary and payload validation for the V2 arm.

The 2 kg payload target is evaluated with a static gravity-torque estimate
against the URDF effort limits. Passing this check is a simulation sanity
check, not a physical payload certification.
"""

from __future__ import annotations

from dataclasses import dataclass

from .loader import RobotModel, load_arm_model
from .kinematics import RobotKinematics


@dataclass(frozen=True)
class PayloadCheck:
    payload_kg: float
    joint: str
    estimated_torque_nm: float
    effort_limit_nm: float
    within_limit: bool

    @property
    def margin(self) -> float:
        if self.effort_limit_nm <= 0:
            return 0.0
        return 1.0 - self.estimated_torque_nm / self.effort_limit_nm

    def to_dict(self) -> dict:
        return {
            "payload_kg": self.payload_kg,
            "joint": self.joint,
            "estimated_torque_nm": round(self.estimated_torque_nm, 3),
            "effort_limit_nm": self.effort_limit_nm,
            "within_limit": self.within_limit,
            "margin_fraction": round(self.margin, 3),
            "note": "static simulation estimate only; not a physical payload rating",
        }


def validate_payload(
    payload_kg: float,
    *,
    model: RobotModel | None = None,
    joints: tuple[float, ...] = (0.0, -0.4, 1.0, 0.0, 0.9, 0.0),
    base_position: tuple[float, float, float] = (0.0, 0.0, 0.0),
    gravity: float = 9.81,
    tool_length: float = 0.085,
) -> list[PayloadCheck]:
    """Estimate static gravity torque at the flange for a payload."""

    import numpy as np

    model = model or load_arm_model()
    kinematics = RobotKinematics(model, base_position=base_position, tool_length=tool_length)
    result = kinematics.forward(joints)
    flange = result.flange[:3, 3]
    tip = result.tip[:3, 3]
    force = np.array([0.0, 0.0, -gravity * payload_kg])
    checks: list[PayloadCheck] = []
    revolute = [j for j in model.chain if j.joint_type == "revolute"]
    for index, (joint, (axis, origin)) in enumerate(zip(revolute, kinematics._last_axes)):
        # Applied load is at the tool tip; torque about each joint axis.
        torque = abs(float(np.dot(axis, np.cross(tip - origin, force))))
        limit = float(joint.effort or 0.0)
        checks.append(
            PayloadCheck(
                payload_kg=float(payload_kg),
                joint=joint.name,
                estimated_torque_nm=torque,
                effort_limit_nm=limit,
                within_limit=torque <= limit,
            )
        )
    return checks


def payload_supported(payload_kg: float, **kwargs) -> bool:
    checks = validate_payload(payload_kg, **kwargs)
    return all(check.within_limit for check in checks)


def max_supported_payload(**kwargs) -> float:
    low, high = 0.0, 20.0
    for _ in range(30):
        mid = (low + high) / 2.0
        if payload_supported(mid, **kwargs):
            low = mid
        else:
            high = mid
    return round(low, 3)


__all__ = [
    "PayloadCheck",
    "validate_payload",
    "payload_supported",
    "max_supported_payload",
    "load_arm_model",
]

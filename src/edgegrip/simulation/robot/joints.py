"""Joint state and limit helpers for the six-axis arm."""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class JointLimits:
    lower: tuple[float, ...]
    upper: tuple[float, ...]
    velocity: tuple[float, ...]
    effort: tuple[float, ...]

    def allows(self, index: int, value: float) -> bool:
        return math.isfinite(value) and self.lower[index] - 1e-9 <= value <= self.upper[index] + 1e-9

    def clamp(self, joints) -> tuple[float, ...]:
        return tuple(
            min(high, max(low, float(value)))
            for value, low, high in zip(joints, self.lower, self.upper)
        )

    def to_dict(self) -> dict:
        return {
            "lower": list(self.lower),
            "upper": list(self.upper),
            "velocity": list(self.velocity),
            "effort": list(self.effort),
        }


@dataclass
class JointState:
    name: str
    index: int
    position: float
    velocity: float = 0.0
    applied_torque: float = 0.0

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "index": self.index,
            "position": round(self.position, 5),
            "position_deg": round(math.degrees(self.position), 2),
            "velocity": round(self.velocity, 5),
            "applied_torque": round(self.applied_torque, 5),
        }


def make_joint_states(names, positions, velocities=None, torques=None) -> list[JointState]:
    states: list[JointState] = []
    for index, name in enumerate(names):
        states.append(
            JointState(
                name=name,
                index=index,
                position=float(positions[index]) if index < len(positions) else 0.0,
                velocity=float(velocities[index]) if velocities and index < len(velocities) else 0.0,
                applied_torque=float(torques[index]) if torques and index < len(torques) else 0.0,
            )
        )
    return states

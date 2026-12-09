"""Workspace envelope and target validation.

The rectangular bounds are a safety envelope. They are deliberately *not*
treated as proof that the arm can reach a point; callers pass an IK-based
reachability check for that decision.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable

from ..config import WorkspaceBounds


@dataclass
class Workspace:
    bounds: WorkspaceBounds
    table_top_z: float

    def validate_point(
        self,
        position: Iterable[float],
        *,
        require_above_table: bool = True,
        clearance_m: float = 0.0,
    ) -> list[str]:
        x, y, z = (float(value) for value in position)
        reasons: list[str] = []
        if not self.bounds.contains(x, y, z):
            reasons.append(
                f"target ({x:.3f}, {y:.3f}, {z:.3f}) outside workspace "
                f"[{self.bounds.x_min}, {self.bounds.x_max}] x "
                f"[{self.bounds.y_min}, {self.bounds.y_max}] x "
                f"[{self.bounds.z_min}, {self.bounds.z_max}]"
            )
        if require_above_table and z < self.table_top_z + clearance_m - 1e-6:
            reasons.append(
                f"target z={z:.3f} is below the table clearance "
                f"{self.table_top_z + clearance_m:.3f}"
            )
        return reasons

    def validate_reachable(
        self,
        position: Iterable[float],
        reachable: Callable[[tuple[float, float, float]], bool] | None,
        *,
        require_above_table: bool = True,
        clearance_m: float = 0.0,
    ) -> list[str]:
        reasons = self.validate_point(
            position,
            require_above_table=require_above_table,
            clearance_m=clearance_m,
        )
        if reachable is not None and not reachable(tuple(float(v) for v in position)):
            reasons.append("target is not reachable by inverse kinematics")
        return reasons

    def sample_grid(self, step: float = 0.05) -> list[tuple[float, float, float]]:
        """Grid samples used only to visualise the envelope."""

        points: list[tuple[float, float, float]] = []
        x = self.bounds.x_min
        while x <= self.bounds.x_max + 1e-9:
            y = self.bounds.y_min
            while y <= self.bounds.y_max + 1e-9:
                points.append((x, y, self.table_top_z + 0.01))
                y += step
            x += step
        return points

    def state(self) -> dict[str, object]:
        return {
            "bounds": self.bounds.to_dict(),
            "table_top_z": self.table_top_z,
            "note": "rectangular envelope only; IK validation decides reachability",
        }

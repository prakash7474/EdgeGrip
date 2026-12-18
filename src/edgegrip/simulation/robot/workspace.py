"""Workspace bounds and reachability checks."""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class WorkspaceBounds:
    x_min: float = -0.20
    x_max: float = 0.38
    y_min: float = -0.28
    y_max: float = 0.28
    z_min: float = 0.755
    z_max: float = 1.20

    def contains_xy(self, x: float, y: float) -> bool:
        return self.x_min <= x <= self.x_max and self.y_min <= y <= self.y_max

    def contains(self, x: float, y: float, z: float) -> bool:
        return self.contains_xy(x, y) and self.z_min <= z <= self.z_max

    def to_dict(self) -> dict[str, float]:
        return {
            "x_min": self.x_min,
            "x_max": self.x_max,
            "y_min": self.y_min,
            "y_max": self.y_max,
            "z_min": self.z_min,
            "z_max": self.z_max,
        }


def reachable(
    point: tuple[float, float, float],
    base_position: tuple[float, float, float],
    max_reach_m: float,
    workspace: WorkspaceBounds | None = None,
) -> tuple[bool, str]:
    x, y, z = point
    if workspace is not None and not workspace.contains(x, y, z):
        return False, "outside_workspace"
    radial = math.dist((x, y, z), (base_position[0], base_position[1], base_position[2]))
    if radial > max_reach_m:
        return False, f"beyond reach ({radial:.3f} m > {max_reach_m:.3f} m)"
    return True, ""

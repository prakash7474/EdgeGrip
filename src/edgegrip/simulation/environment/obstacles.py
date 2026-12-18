"""Workcell obstacle definitions and spawning."""

from __future__ import annotations

from dataclasses import dataclass

from ..planning.collision_checker import ObstacleBox


@dataclass(frozen=True)
class ObstacleSpec:
    name: str
    x: float
    y: float
    z_center: float
    half_x: float
    half_y: float
    half_z: float
    color: tuple[float, float, float, float] = (0.30, 0.34, 0.38, 1.0)

    def to_box(self) -> ObstacleBox:
        return ObstacleBox(
            self.name, self.x, self.y, self.z_center,
            self.half_x, self.half_y, self.half_z,
        )

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "position": {"x": self.x, "y": self.y, "z": self.z_center},
            "half_extents": {"x": self.half_x, "y": self.half_y, "z": self.half_z},
        }


def spawn_obstacle(world, obstacle: ObstacleSpec) -> int:
    return world.add_box(
        (obstacle.half_x, obstacle.half_y, obstacle.half_z),
        (obstacle.x, obstacle.y, obstacle.z_center),
        mass=0.0,
        color=obstacle.color,
    )


DEFAULT_OBSTACLES: tuple[ObstacleSpec, ...] = (
    ObstacleSpec("back_rail", 0.02, 0.265, 0.79, 0.30, 0.015, 0.04),
    ObstacleSpec("divider", 0.235, 0.175, 0.81, 0.035, 0.035, 0.06),
)

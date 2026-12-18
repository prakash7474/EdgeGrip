"""Industrial workbench workcell and object layout."""

from __future__ import annotations

from dataclasses import dataclass, field

from .obstacles import DEFAULT_OBSTACLES, ObstacleSpec, spawn_obstacle
from .objects import ObjectRegistry, ObjectSpec, SimObject


@dataclass
class Workcell:
    table_top_z: float = 0.75
    table_half_extents: tuple[float, float] = (0.45, 0.28)
    table_thickness_m: float = 0.03
    obstacles: tuple[ObstacleSpec, ...] = DEFAULT_OBSTACLES
    objects: ObjectRegistry = field(default_factory=ObjectRegistry)
    table_body_id: int = -1
    obstacle_bodies: dict[str, int] = field(default_factory=dict)

    def build(self, world) -> dict:
        half_x, half_y = self.table_half_extents
        thickness = self.table_thickness_m
        top = self.table_top_z
        self.table_body_id = world.add_box(
            (half_x, half_y, thickness / 2.0),
            (0.0, 0.0, top - thickness / 2.0),
            mass=0.0,
            color=(0.42, 0.31, 0.21, 1.0),
            friction=1.0,
        )
        for obstacle in self.obstacles:
            self.obstacle_bodies[obstacle.name] = spawn_obstacle(world, obstacle)
        return {
            "table": self.table_body_id,
            "obstacles": dict(self.obstacle_bodies),
        }

    def add_object(self, world, spec: ObjectSpec) -> SimObject:
        return self.objects.spawn(world, spec)

    def add_default_objects(self, world) -> list[SimObject]:
        specs = (
            ObjectSpec(
                "test_block", 0.05, 0.0, self.table_top_z + 0.04,
                half_x=0.04, half_y=0.04, half_z=0.04, mass_kg=0.35,
            ),
            ObjectSpec(
                "payload_2kg", 0.14, -0.10, self.table_top_z + 0.03,
                half_x=0.03, half_y=0.03, half_z=0.03, mass_kg=2.0,
                color=(0.15, 0.45, 0.85, 1.0),
            ),
        )
        return [self.objects.spawn(world, spec) for spec in specs]

    def environment_bodies(self) -> list[int]:
        return [body for body in (self.table_body_id, *self.obstacle_bodies.values()) if body >= 0]

    def summary(self) -> dict:
        return {
            "table_top_z": self.table_top_z,
            "table_half_extents": list(self.table_half_extents),
            "table_body_id": self.table_body_id,
            "obstacles": [obstacle.to_dict() for obstacle in self.obstacles],
            "objects": self.objects.to_list(),
        }

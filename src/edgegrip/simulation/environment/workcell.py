"""Industrial workbench workcell and object layout."""

from __future__ import annotations

from dataclasses import dataclass, field

from .obstacles import DEFAULT_OBSTACLES, ObstacleSpec, spawn_obstacle
from .objects import ObjectRegistry, ObjectSpec, SimObject


@dataclass
class Workcell:
    table_top_z: float = 0.75
    table_half_extents: tuple[float, float] = (0.45, 0.30)
    table_thickness_m: float = 0.03
    pedestal_center: tuple[float, float] = (0.0, 0.40)
    pedestal_half_extents: tuple[float, float] = (0.09, 0.12)
    tray_center: tuple[float, float] = (0.0, 0.11)
    tray_half_extents: tuple[float, float] = (0.32, 0.19)
    obstacles: tuple[ObstacleSpec, ...] = DEFAULT_OBSTACLES
    objects: ObjectRegistry = field(default_factory=ObjectRegistry)
    table_body_id: int = -1
    tray_body_id: int = -1
    pedestal_body_ids: list[int] = field(default_factory=list)
    obstacle_bodies: dict[str, int] = field(default_factory=dict)

    def build(self, world) -> dict:
        half_x, half_y = self.table_half_extents
        thickness = self.table_thickness_m
        top = self.table_top_z
        self.table_body_id = world.add_box(
            (half_x, half_y, thickness / 2.0),
            (0.0, 0.0, top - thickness / 2.0),
            mass=0.0,
            color=(0.66, 0.68, 0.72, 1.0),
            friction=1.0,
        )
        # Tray sits 3 mm above the table top (avoids z-fighting with the table
        # face) and gives tools a visible light neutral surface.
        tray_x, tray_y = self.tray_center
        tray_hx, tray_hy = self.tray_half_extents
        tray_hz = 0.004
        self.tray_body_id = world.add_box(
            (tray_hx, tray_hy, tray_hz),
            (tray_x, tray_y, top + 0.003 - tray_hz),
            mass=0.0,
            color=(0.76, 0.78, 0.81, 1.0),
            friction=1.0,
        )
        # Pedestal at the back edge of the table, floor to table height.
        ped_x, ped_y = self.pedestal_center
        ped_hx, ped_hy = self.pedestal_half_extents
        column_height = top - 0.03
        column_id = world.add_box(
            (max(0.04, ped_hx - 0.03), max(0.04, ped_hy - 0.03), column_height / 2.0),
            (ped_x, ped_y, column_height / 2.0),
            mass=0.0,
            color=(0.30, 0.33, 0.37, 1.0),
            friction=0.8,
        )
        plate_id = world.add_box(
            (ped_hx, ped_hy, 0.015),
            (ped_x, ped_y, top - 0.015),
            mass=0.0,
            color=(0.36, 0.39, 0.43, 1.0),
            friction=0.8,
        )
        self.pedestal_body_ids = [column_id, plate_id]
        for obstacle in self.obstacles:
            self.obstacle_bodies[obstacle.name] = spawn_obstacle(world, obstacle)
        return {
            "table": self.table_body_id,
            "tray": self.tray_body_id,
            "pedestal": list(self.pedestal_body_ids),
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
        bodies = [self.table_body_id, self.tray_body_id, *self.pedestal_body_ids, *self.obstacle_bodies.values()]
        return [body for body in bodies if body >= 0]

    def summary(self) -> dict:
        return {
            "table_top_z": self.table_top_z,
            "table_half_extents": list(self.table_half_extents),
            "table_body_id": self.table_body_id,
            "tray": {
                "center": list(self.tray_center),
                "half_extents": list(self.tray_half_extents),
                "body_id": self.tray_body_id,
            },
            "pedestal": {
                "center": list(self.pedestal_center),
                "half_extents": list(self.pedestal_half_extents),
                "body_ids": list(self.pedestal_body_ids),
            },
            "obstacles": [obstacle.to_dict() for obstacle in self.obstacles],
            "objects": self.objects.to_list(),
        }

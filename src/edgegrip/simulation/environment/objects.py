"""Configurable test objects for the simulation workcell."""

from __future__ import annotations

import math
from dataclasses import dataclass, field


@dataclass
class ObjectSpec:
    name: str
    x: float
    y: float
    z: float
    half_x: float = 0.04
    half_y: float = 0.04
    half_z: float = 0.04
    mass_kg: float = 0.35
    friction: float = 0.8
    yaw_rad: float = 0.0
    color: tuple[float, float, float, float] = (0.95, 0.35, 0.08, 1.0)
    kind: str = "box"  # "box" or "cylinder"
    radius: float = 0.04
    height: float = 0.08

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "kind": self.kind,
            "position": {"x": self.x, "y": self.y, "z": self.z},
            "mass_kg": self.mass_kg,
            "friction": self.friction,
            "half_extents": {"x": self.half_x, "y": self.half_y, "z": self.half_z},
            "yaw_deg": round(math.degrees(self.yaw_rad), 2),
        }


@dataclass
class SimObject:
    spec: ObjectSpec
    body_id: int = -1
    attached: bool = False
    moved_to: tuple[float, float, float] | None = None

    def to_dict(self, *, position=None, attached: bool | None = None) -> dict:
        payload = self.spec.to_dict()
        if position is not None:
            payload["position"] = {"x": position[0], "y": position[1], "z": position[2]}
        payload["attached"] = self.attached if attached is None else attached
        payload["body_id"] = self.body_id
        return payload


class ObjectRegistry:
    def __init__(self) -> None:
        self.objects: dict[str, SimObject] = {}

    def spawn(self, world, spec: ObjectSpec, *, spawn_physics: bool = True) -> SimObject:
        obj = SimObject(spec=spec)
        if spawn_physics and world is not None and getattr(world, "connected", False):
            orientation = world.p.getQuaternionFromEuler([0.0, 0.0, spec.yaw_rad])
            if spec.kind == "cylinder":
                obj.body_id = world.add_cylinder(
                    spec.radius,
                    spec.height,
                    (spec.x, spec.y, spec.z),
                    mass=spec.mass_kg,
                    color=spec.color,
                    friction=spec.friction,
                )
            else:
                obj.body_id = world.add_box(
                    (spec.half_x, spec.half_y, spec.half_z),
                    (spec.x, spec.y, spec.z),
                    mass=spec.mass_kg,
                    color=spec.color,
                    friction=spec.friction,
                    orientation=orientation,
                )
            if spec.kind == "cylinder":
                world.change_dynamics(
                    obj.body_id,
                    -1,
                    lateralFriction=spec.friction,
                    spinningFriction=0.02,
                    rollingFriction=0.001,
                    restitution=0.05,
                )
        self.objects[spec.name] = obj
        return obj

    def get(self, name: str) -> SimObject | None:
        return self.objects.get(name)

    def by_body(self, body_id: int) -> SimObject | None:
        for obj in self.objects.values():
            if obj.body_id == body_id:
                return obj
        return None

    def body_ids(self) -> list[int]:
        return [obj.body_id for obj in self.objects.values() if obj.body_id >= 0]

    def current_pose(self, world, obj: SimObject) -> tuple[float, float, float]:
        if world is not None and getattr(world, "connected", False) and obj.body_id >= 0:
            position, _ = world.body_pose(obj.body_id)
            return tuple(float(v) for v in position)
        return obj.spec.x, obj.spec.y, obj.spec.z

    def to_list(self, world=None) -> list[dict]:
        result = []
        for obj in self.objects.values():
            position = self.current_pose(world, obj) if world is not None else None
            result.append(obj.to_dict(position=position))
        return result

    def clear(self) -> None:
        self.objects.clear()

"""Spawn, track, move and remove graspable objects.

Every object is a real rigid body with mass, collision shape, friction and
restitution. Nothing here attaches an object to the robot: grasps are resolved
by the physics solver.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Iterable

from ..errors import PandaSimError

PRIMITIVE_KINDS = ("cube", "cuboid", "sphere", "cylinder", "small_box")


@dataclass
class SimObject:
    name: str
    body_id: int
    kind: str
    size: tuple[float, ...]
    mass: float
    color: tuple[float, float, float, float]
    position: tuple[float, float, float]
    orientation: tuple[float, float, float, float]
    friction: float
    restitution: float
    spawn_position: tuple[float, float, float]
    spawn_orientation: tuple[float, float, float, float]

    @property
    def half_height(self) -> float:
        if self.kind == "cube":
            return self.size[0]
        if self.kind == "small_box":
            return self.size[2] / 2.0
        if self.kind == "cuboid":
            return self.size[2] / 2.0
        if self.kind == "sphere":
            return self.size[0]
        if self.kind == "cylinder":
            return self.size[1] / 2.0
        return 0.02

    @property
    def grasp_width(self) -> float:
        if self.kind in {"cube", "cuboid", "small_box"}:
            return 2.0 * min(self.size[0], self.size[1])
        if self.kind == "cylinder":
            return 2.0 * self.size[0]
        if self.kind == "sphere":
            return 2.0 * self.size[0]
        return 0.04

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "body_id": self.body_id,
            "kind": self.kind,
            "position": {"x": round(self.position[0], 4), "y": round(self.position[1], 4), "z": round(self.position[2], 4)},
            "orientation": {
                "x": round(self.orientation[0], 5),
                "y": round(self.orientation[1], 5),
                "z": round(self.orientation[2], 5),
                "w": round(self.orientation[3], 5),
            },
            "mass_kg": self.mass,
            "size_m": list(self.size),
            "friction": self.friction,
            "restitution": self.restitution,
            "half_height_m": round(self.half_height, 4),
            "grasp_width_m": round(self.grasp_width, 4),
            "attached": False,
        }


class ObjectManager:
    """Deterministic object registry bound to one physics client."""

    def __init__(self, manager, table_top_z: float) -> None:
        self.manager = manager
        self.table_top_z = table_top_z
        self._objects: dict[str, SimObject] = {}
        self._counter = 0

    # --------------------------------------------------------------- helpers
    @property
    def p(self):
        return self.manager.p

    @property
    def cid(self) -> int:
        return self.manager.client_id

    def _unique_name(self, kind: str) -> str:
        self._counter += 1
        return f"{kind}_{self._counter:02d}"

    def _geometry(self, kind: str, dims: tuple[float, ...], color):
        p, cid = self.p, self.cid
        if kind == "cube":
            half = float(dims[0])
            size = (half, half, half)
            collision = p.createCollisionShape(p.GEOM_BOX, halfExtents=list(size), physicsClientId=cid)
            visual = p.createVisualShape(
                p.GEOM_BOX, halfExtents=list(size), rgbaColor=color, physicsClientId=cid
            )
            return size, collision, visual
        if kind in {"cuboid", "small_box"}:
            if len(dims) != 3:
                raise PandaSimError(f"{kind} expects (half_x, half_y, half_z)")
            size = tuple(float(value) for value in dims)
            collision = p.createCollisionShape(p.GEOM_BOX, halfExtents=list(size), physicsClientId=cid)
            visual = p.createVisualShape(
                p.GEOM_BOX, halfExtents=list(size), rgbaColor=color, physicsClientId=cid
            )
            return size, collision, visual
        if kind == "sphere":
            radius = float(dims[0])
            size = (radius,)
            collision = p.createCollisionShape(p.GEOM_SPHERE, radius=radius, physicsClientId=cid)
            visual = p.createVisualShape(
                p.GEOM_SPHERE, radius=radius, rgbaColor=color, physicsClientId=cid
            )
            return size, collision, visual
        if kind == "cylinder":
            if len(dims) != 2:
                raise PandaSimError("cylinder expects (radius, height)")
            radius, height = (float(dims[0]), float(dims[1]))
            size = (radius, height)
            collision = p.createCollisionShape(
                p.GEOM_CYLINDER, radius=radius, height=height, physicsClientId=cid
            )
            visual = p.createVisualShape(
                p.GEOM_CYLINDER,
                radius=radius,
                length=height,
                rgbaColor=color,
                physicsClientId=cid,
            )
            return size, collision, visual
        raise PandaSimError(
            f"Unsupported object kind {kind!r}; choose {', '.join(PRIMITIVE_KINDS)}"
        )

    # ---------------------------------------------------------------- spawn
    def spawn(
        self,
        kind: str,
        *,
        position: tuple[float, float, float] | None = None,
        yaw_deg: float = 0.0,
        dims: Iterable[float] | None = None,
        mass: float = 0.10,
        color: tuple[float, float, float, float] = (0.85, 0.22, 0.18, 1.0),
        friction: float = 1.8,
        restitution: float = 0.0,
        name: str | None = None,
        urdf_path: str | None = None,
    ) -> SimObject:
        """Spawn a primitive or a custom URDF object.

        ``position`` is the body origin in world metres. For primitives it is
        the geometric centre, so a cube resting on the table needs
        ``z = table_top_z + half_extent``.
        """

        if position is None:
            raise PandaSimError("position is required")
        p, cid = self.p, self.cid
        if not p.isConnected(physicsClientId=cid):
            raise PandaSimError("Simulation is not connected")
        orientation = p.getQuaternionFromEuler([0.0, 0.0, math.radians(yaw_deg)])
        object_name = name or self._unique_name(kind)

        if urdf_path:
            body = p.loadURDF(
                urdf_path,
                basePosition=list(position),
                baseOrientation=orientation,
                useFixedBase=False,
                flags=p.URDF_USE_INERTIA_FROM_FILE,
                physicsClientId=cid,
            )
            size = tuple(float(v) for v in (dims or (0.0,)))
            kind_used = "urdf"
        else:
            if kind not in PRIMITIVE_KINDS:
                raise PandaSimError(
                    f"Unsupported object kind {kind!r}; choose {', '.join(PRIMITIVE_KINDS)}"
                )
            if dims is None:
                defaults = {
                    "cube": (0.02,),
                    "cuboid": (0.03, 0.02, 0.02),
                    "sphere": (0.02,),
                    "cylinder": (0.02, 0.06),
                    "small_box": (0.015, 0.015, 0.015),
                }
                dims = defaults[kind]
            size = tuple(float(v) for v in dims)
            size, collision, visual = self._geometry(kind, size, color)
            body = p.createMultiBody(
                baseMass=float(mass),
                baseCollisionShapeIndex=collision,
                baseVisualShapeIndex=visual,
                basePosition=list(position),
                baseOrientation=orientation,
                physicsClientId=cid,
            )
            kind_used = kind

        p.changeDynamics(
            body,
            -1,
            mass=float(mass),
            lateralFriction=float(friction),
            spinningFriction=0.02,
            rollingFriction=0.02,
            restitution=float(restitution),
            physicsClientId=cid,
        )
        record = SimObject(
            name=object_name,
            body_id=body,
            kind=kind_used,
            size=size,
            mass=float(mass),
            color=color,
            position=tuple(float(v) for v in position),
            orientation=tuple(float(v) for v in orientation),
            friction=float(friction),
            restitution=float(restitution),
            spawn_position=tuple(float(v) for v in position),
            spawn_orientation=tuple(float(v) for v in orientation),
        )
        self._objects[object_name] = record
        return record

    # ---------------------------------------------------------------- query
    def get(self, name: str) -> SimObject | None:
        return self._objects.get(name)

    def by_body(self, body_id: int) -> SimObject | None:
        for item in self._objects.values():
            if item.body_id == body_id:
                return item
        return None

    def names(self) -> list[str]:
        return list(self._objects)

    def all(self) -> list[SimObject]:
        return list(self._objects.values())

    def refresh(self) -> None:
        """Read the current body poses from the physics server."""

        p, cid = self.p, self.cid
        for item in self._objects.values():
            if not p.isConnected(physicsClientId=cid):
                break
            position, orientation = p.getBasePositionAndOrientation(
                item.body_id, physicsClientId=cid
            )
            item.position = tuple(float(v) for v in position)
            item.orientation = tuple(float(v) for v in orientation)

    def body_ids(self) -> list[int]:
        return [item.body_id for item in self._objects.values()]

    # -------------------------------------------------------------- mutation
    def remove(self, name: str) -> bool:
        item = self._objects.pop(name, None)
        if item is None:
            return False
        if self.p is not None and self.manager.connected:
            self.p.removeBody(item.body_id, physicsClientId=self.cid)
        return True

    def move(self, name: str, position: tuple[float, float, float], yaw_deg: float = 0.0) -> SimObject:
        item = self._objects.get(name)
        if item is None:
            raise KeyError(name)
        orientation = self.p.getQuaternionFromEuler(
            [0.0, 0.0, math.radians(yaw_deg)]
        )
        self.p.resetBasePositionAndOrientation(
            item.body_id, list(position), orientation, physicsClientId=self.cid
        )
        item.position = tuple(float(v) for v in position)
        item.orientation = tuple(float(v) for v in orientation)
        return item

    def reset_all(self) -> None:
        """Restore every object to its spawn pose and zero velocity."""

        for item in self._objects.values():
            self.p.resetBasePositionAndOrientation(
                item.body_id,
                list(item.spawn_position),
                list(item.spawn_orientation),
                physicsClientId=self.cid,
            )
            self.p.resetBaseVelocity(
                item.body_id, [0, 0, 0], [0, 0, 0], physicsClientId=self.cid
            )

    def clear(self) -> None:
        for name in list(self._objects):
            self.remove(name)
        self._counter = 0

    def state(self) -> list[dict[str, Any]]:
        self.refresh()
        return [item.to_dict() for item in self._objects.values()]

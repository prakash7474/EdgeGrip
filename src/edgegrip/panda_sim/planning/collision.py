"""Collision queries for the arm, gripper and workcell.

Configuration checks temporarily reset the arm joints to test a candidate and
restore them immediately. Nothing is stepped and no motor is commanded, so this
cannot move the robot.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from contextlib import contextmanager

from ..config import PandaSimConfig
from ..robot.loader import PandaRobotConfig


@dataclass
class CollisionResult:
    collided: bool
    pairs: list[dict[str, object]] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {"collided": self.collided, "pairs": list(self.pairs)}


class CollisionChecker:
    """Robot-versus-world and robot self-collision queries."""

    # Fixed hand/finger cluster: these links are designed to touch.
    # Wrist links 5-7 are connected to the hand/finger cluster and are
    # expected to overlap slightly in the Panda's folded home pose.
    _CLUSTER = {5, 6, 7, 8, 9, 10, 11}

    def __init__(self, manager, robot: PandaRobotConfig, config: PandaSimConfig) -> None:
        self.manager = manager
        self.robot = robot
        self.config = config
        self.world_bodies: dict[str, int] = {}
        self.checks = 0

    @property
    def p(self):
        return self.manager.p

    @property
    def cid(self) -> int:
        return self.manager.client_id

    def register_world(self, bodies: dict[str, int]) -> None:
        self.world_bodies = {name: body for name, body in bodies.items() if body >= 0}

    @contextmanager
    def temporary_configuration(self, joints):
        saved = []
        for index in self.robot.arm_joint_indices:
            position, velocity, _, _ = self.p.getJointState(
                self.robot.body_id, index, physicsClientId=self.cid
            )
            saved.append((index, float(position), float(velocity)))
        try:
            for index, value in zip(self.robot.arm_joint_indices, joints):
                self.p.resetJointState(
                    self.robot.body_id, index, float(value), 0.0, physicsClientId=self.cid
                )
            yield
        finally:
            for index, position, velocity in saved:
                self.p.resetJointState(
                    self.robot.body_id, index, position, velocity, physicsClientId=self.cid
                )

    def _self_collision(self, clearance_m: float = 0.005) -> list[dict[str, object]]:
        pairs: list[dict[str, object]] = []
        points = self.p.getClosestPoints(
            self.robot.body_id,
            self.robot.body_id,
            distance=clearance_m,
            physicsClientId=self.cid,
        )
        for point in points:
            link_a, link_b = int(point[3]), int(point[4])
            distance = float(point[8])
            if distance > -clearance_m:
                continue
            if abs(link_a - link_b) <= 1:
                continue
            if link_a in self._CLUSTER and link_b in self._CLUSTER:
                continue
            pairs.append(
                {
                    "type": "self",
                    "link_a": link_a,
                    "link_b": link_b,
                    "distance_m": round(distance, 5),
                }
            )
        return pairs

    def _world_collision(
        self, ignore_bodies: set[int], clearance_m: float = 0.003
    ) -> list[dict[str, object]]:
        pairs: list[dict[str, object]] = []
        for name, body in self.world_bodies.items():
            if body in ignore_bodies:
                continue
            points = self.p.getClosestPoints(
                self.robot.body_id,
                body,
                distance=clearance_m,
                physicsClientId=self.cid,
            )
            for point in points:
                link = int(point[3])
                distance = float(point[8])
                if distance > -clearance_m:
                    continue
                # Link 0 is the bolted base; link 1 sits just above it.
                if link <= 1:
                    continue
                pairs.append(
                    {
                        "type": "world",
                        "body": name,
                        "link": link,
                        "distance_m": round(distance, 5),
                    }
                )
        return pairs

    def check_configuration(
        self,
        joints,
        *,
        ignore_bodies: set[int] | None = None,
        include_self: bool = True,
    ) -> CollisionResult:
        """Check one configuration. The current arm pose is restored."""

        ignore = set(ignore_bodies or ())
        self.checks += 1
        with self.temporary_configuration(joints):
            pairs = self._world_collision(ignore)
            if include_self:
                pairs.extend(self._self_collision())
            return CollisionResult(collided=bool(pairs), pairs=pairs)

    def check_path(
        self,
        path,
        *,
        ignore_bodies: set[int] | None = None,
        max_joint_step: float = 0.12,
        include_self: bool = True,
    ) -> CollisionResult:
        """Check interpolated segments so collisions between samples are not missed."""

        if not path:
            return CollisionResult(False)
        previous = list(path[0])
        result = self.check_configuration(
            previous, ignore_bodies=ignore_bodies, include_self=include_self
        )
        if result.collided:
            return result
        for point in list(path)[1:]:
            point = list(point)
            delta = max(abs(a - b) for a, b in zip(point, previous))
            subdivisions = max(1, int(delta / max_joint_step) + 1)
            for step in range(1, subdivisions + 1):
                fraction = step / subdivisions
                sample = [
                    a + (b - a) * fraction for a, b in zip(previous, point)
                ]
                result = self.check_configuration(
                    sample, ignore_bodies=ignore_bodies, include_self=include_self
                )
                if result.collided:
                    return result
            previous = point
        return CollisionResult(False)

    def body_pair_contact(self, body_a: int, body_b: int) -> int:
        points = self.p.getContactPoints(
            bodyA=body_a, bodyB=body_b, physicsClientId=self.cid
        )
        return len(points)

    def state(self) -> dict[str, object]:
        return {
            "registered_bodies": dict(self.world_bodies),
            "checks_run": self.checks,
            "method": "getClosestPoints + segment sampling",
        }

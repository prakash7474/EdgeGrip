"""Geometric collision checking for the V2 arm."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from ..robot.kinematics import RobotKinematics


@dataclass(frozen=True)
class ObstacleBox:
    name: str
    x: float
    y: float
    z_center: float
    half_x: float
    half_y: float
    half_z: float

    def contains(self, point, margin: float = 0.0) -> bool:
        return (
            abs(point[0] - self.x) <= self.half_x + margin
            and abs(point[1] - self.y) <= self.half_y + margin
            and abs(point[2] - self.z_center) <= self.half_z + margin
        )

    def distance(self, point) -> float:
        dx = max(abs(point[0] - self.x) - self.half_x, 0.0)
        dy = max(abs(point[1] - self.y) - self.half_y, 0.0)
        dz = max(abs(point[2] - self.z_center) - self.half_z, 0.0)
        return math.sqrt(dx * dx + dy * dy + dz * dz)


@dataclass
class CollisionReport:
    collides: bool
    reasons: list[str] = field(default_factory=list)
    checks: int = 0

    def to_dict(self) -> dict:
        return {
            "collides": self.collides,
            "reasons": list(self.reasons),
            "checks": self.checks,
        }


LINK_RADII = {
    "upper_arm": 0.045,
    "forearm": 0.040,
    "wrist": 0.030,
    "hand": 0.016,
}


class CollisionChecker:
    def __init__(
        self,
        kinematics: RobotKinematics,
        *,
        table_top_z: float = 0.75,
        obstacles: tuple[ObstacleBox, ...] = (),
        ignore_obstacles: tuple[str, ...] = (),
        base_on_table: bool = True,
    ) -> None:
        self.kinematics = kinematics
        self.table_top_z = table_top_z
        self.obstacles = tuple(obstacles)
        self.ignore_obstacles = set(ignore_obstacles)
        self.base_on_table = base_on_table

    def link_segments(self, joints) -> list[tuple[str, tuple[float, ...], tuple[float, ...]]]:
        result = self.kinematics.forward(joints)
        frames = result.frames
        points = {
            "shoulder": frames["J2_shoulder_origin"][:3, 3],
            "elbow": frames["J3_elbow_origin"][:3, 3],
            "wrist": frames["J4_wrist_roll_origin"][:3, 3],
            "flange": result.flange[:3, 3],
            "tip": result.tip[:3, 3],
        }
        return [
            ("upper_arm", tuple(points["shoulder"]), tuple(points["elbow"])),
            ("forearm", tuple(points["elbow"]), tuple(points["wrist"])),
            ("wrist", tuple(points["wrist"]), tuple(points["flange"])),
            ("hand", tuple(points["flange"]), tuple(points["tip"])),
        ]

    def check_pose(self, joints, *, ignore_table: bool = False) -> CollisionReport:
        valid, limit_problems = self.kinematics.validate_joints(joints)
        reasons: list[str] = []
        if not valid:
            reasons.extend(limit_problems)
            return CollisionReport(True, reasons, 1)
        checks = 0
        for name, start, end in self.link_segments(joints):
            radius = LINK_RADII.get(name, 0.03)
            length = math.dist(start, end)
            samples = max(2, int(length / 0.025) + 2)
            for index in range(samples + 1):
                alpha = index / samples
                point = (
                    start[0] + (end[0] - start[0]) * alpha,
                    start[1] + (end[1] - start[1]) * alpha,
                    start[2] + (end[2] - start[2]) * alpha,
                )
                checks += 1
                if not ignore_table and not self.base_on_table:
                    if point[2] - radius < self.table_top_z:
                        reason = f"{name} collides with the table at z={point[2]:.3f}"
                        if reason not in reasons:
                            reasons.append(reason)
                elif not ignore_table:
                    if point[2] - radius < self.table_top_z and name != "upper_arm":
                        reason = f"{name} collides with the table at z={point[2]:.3f}"
                        if reason not in reasons:
                            reasons.append(reason)
                for obstacle in self.obstacles:
                    if obstacle.name in self.ignore_obstacles:
                        continue
                    if obstacle.distance(point) < radius:
                        reason = f"{name} collides with {obstacle.name}"
                        if reason not in reasons:
                            reasons.append(reason)
                if len(reasons) >= 4:
                    return CollisionReport(True, reasons, checks)
        return CollisionReport(bool(reasons), reasons, checks)

    def check_path(self, path, *, max_reports: int = 4) -> CollisionReport:
        reasons: list[str] = []
        checks = 0
        for joints in path:
            report = self.check_pose(joints)
            checks += report.checks
            for reason in report.reasons:
                if reason not in reasons:
                    reasons.append(reason)
            if len(reasons) >= max_reports:
                break
        return CollisionReport(bool(reasons), reasons, checks)

    def edge_free(self, start, end, *, step_rad: float = 0.05) -> bool:
        distance = max(abs(a - b) for a, b in zip(start, end))
        steps = max(2, int(math.ceil(distance / step_rad)))
        for index in range(1, steps + 1):
            alpha = index / steps
            joints = tuple(a + (b - a) * alpha for a, b in zip(start, end))
            if self.check_pose(joints).collides:
                return False
        return True

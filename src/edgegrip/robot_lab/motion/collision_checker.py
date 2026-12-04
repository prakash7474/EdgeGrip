"""Collision checks for the simulated arm and workspace.

No physics engine is required: links are sampled as capsules against axis
aligned obstacle boxes and the table plane. This is a conservative planning
check, not a substitute for PyBullet's contact solver, which additionally runs
inside the simulator backend.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from ..config import LabConfig, ObstacleBox
from .kinematics import ArmKinematics

ARM_RADIUS_M = 0.032
# Conservative cap around the finger-pad line; the pads themselves are thin.
HAND_RADIUS_M = 0.016


@dataclass
class CollisionReport:
    collides: bool
    reasons: list[str] = field(default_factory=list)
    checks: int = 0


def _distance_point_to_box(
    point: tuple[float, float, float], obstacle: ObstacleBox,
) -> float:
    dx = max(abs(point[0] - obstacle.x) - obstacle.half_x, 0.0)
    dy = max(abs(point[1] - obstacle.y) - obstacle.half_y, 0.0)
    dz = max(abs(point[2] - obstacle.z_center) - obstacle.half_z, 0.0)
    return math.sqrt(dx * dx + dy * dy + dz * dz)


@dataclass
class CollisionChecker:
    config: LabConfig
    kinematics: ArmKinematics
    obstacles: tuple[ObstacleBox, ...] | None = None
    ignore: tuple[str, ...] = ()

    @property
    def obstacle_boxes(self) -> tuple[ObstacleBox, ...]:
        return self.obstacles if self.obstacles is not None else self.config.obstacles

    def check_joint_pose(self, joints: tuple[float, ...]) -> CollisionReport:
        cfg = self.config
        reasons: list[str] = []
        checks = 0
        for name, start, end in self.kinematics.link_segments(joints):
            radius = HAND_RADIUS_M if name == "hand" else ARM_RADIUS_M
            samples = max(2, int(math.dist(start, end) / 0.02) + 2)
            for index in range(samples + 1):
                alpha = index / samples
                point = (
                    start[0] + (end[0] - start[0]) * alpha,
                    start[1] + (end[1] - start[1]) * alpha,
                    start[2] + (end[2] - start[2]) * alpha,
                )
                checks += 1
                if point[2] - radius < cfg.table_top_z:
                    reason = f"{name} would collide with the table at z={point[2]:.3f}"
                    if reason not in reasons:
                        reasons.append(reason)
                for obstacle in self.obstacle_boxes:
                    if obstacle.name in self.ignore:
                        continue
                    if _distance_point_to_box(point, obstacle) < radius:
                        reason = f"{name} would collide with {obstacle.name}"
                        if reason not in reasons:
                            reasons.append(reason)
                if len(reasons) >= 4:
                    return CollisionReport(True, reasons, checks)
        return CollisionReport(bool(reasons), reasons, checks)

    def check_path(
        self, path: list[tuple[float, ...]], *, max_reports: int = 4,
    ) -> CollisionReport:
        reasons: list[str] = []
        checks = 0
        for joints in path:
            report = self.check_joint_pose(joints)
            checks += report.checks
            for reason in report.reasons:
                if reason not in reasons:
                    reasons.append(reason)
            if len(reasons) >= max_reports:
                break
        return CollisionReport(bool(reasons), reasons, checks)

"""Validate grasp candidates against hand limits, arm reach and collisions.

A detected object is never treated as a valid grasp. Every rejection carries a
machine-readable reason that the API and dashboard surface unchanged.
"""

from __future__ import annotations

import math

from ..config import LabConfig
from ..motion.collision_checker import CollisionChecker
from ..motion.kinematics import ArmKinematics
from ..types import GraspCandidate, ObjectGeometry
from .candidate_generator import candidate_offset


class GraspValidator:
    def __init__(
        self,
        config: LabConfig,
        kinematics: ArmKinematics,
        collision_checker: CollisionChecker,
    ) -> None:
        self.config = config
        self.kinematics = kinematics
        self.collision_checker = collision_checker

    def validate(
        self,
        candidate: GraspCandidate,
        geometry: ObjectGeometry,
        *,
        confidence: float,
    ) -> GraspCandidate:
        cfg = self.config
        reasons: list[str] = []
        candidate.joint_solution = None

        if candidate.opening_m > cfg.hand.max_opening_m + 1e-9:
            reasons.append(
                f"finger_opening_exceeds_limit: needs {candidate.opening_m * 1000:.0f} mm, "
                f"hand opens to {cfg.hand.max_opening_m * 1000:.0f} mm"
            )
        if candidate.opening_m < cfg.hand.min_opening_m - 1e-9:
            reasons.append(
                f"finger_opening_below_minimum: needs {candidate.opening_m * 1000:.1f} mm, "
                f"hand closes to {cfg.hand.min_opening_m * 1000:.0f} mm"
            )

        for name, x, y, z in (
            ("grasp", candidate.grasp_x, candidate.grasp_y, candidate.grasp_z),
            ("approach", candidate.grasp_x, candidate.grasp_y, candidate.approach_z),
            ("lift", candidate.grasp_x, candidate.grasp_y, candidate.lift_z),
        ):
            if not cfg.workspace.contains(x, y, z):
                reasons.append(f"outside_workspace: {name} pose is outside the workspace")

        # A 4-DOF arm cannot yaw the hand independently: the base aims at the
        # target and the hand inherits that yaw. The requested tool-axis yaw is
        # therefore a preference, not an achievable independent rotation, and a
        # three-finger hand tolerates the residual offset.
        grasp_ik = self.kinematics.inverse(
            candidate.grasp_x, candidate.grasp_y, candidate.grasp_z,
        )
        approach_ik = self.kinematics.inverse(
            candidate.grasp_x, candidate.grasp_y, candidate.approach_z,
        )
        lift_ik = self.kinematics.inverse(
            candidate.grasp_x, candidate.grasp_y, candidate.lift_z,
        )
        if not grasp_ik.ok:
            reasons.append(f"unreachable_grasp: {grasp_ik.reason}")
        if not approach_ik.ok:
            reasons.append(f"unreachable_approach: {approach_ik.reason}")
        if not lift_ik.ok:
            reasons.append(f"unreachable_lift: {lift_ik.reason}")
        if grasp_ik.ok:
            candidate.joint_solution = grasp_ik.joints

        if grasp_ik.ok:
            report = self.collision_checker.check_joint_pose(grasp_ik.joints)
            reasons.extend(f"collision: {reason}" for reason in report.reasons)
        if approach_ik.ok:
            report = self.collision_checker.check_joint_pose(approach_ik.joints)
            reasons.extend(f"approach_collision: {reason}" for reason in report.reasons)

        candidate.rejection_reasons = reasons
        candidate.valid = not reasons
        candidate.quality = 0.0 if reasons else self._quality(
            candidate, geometry, confidence=confidence
        )
        return candidate

    def _quality(
        self,
        candidate: GraspCandidate,
        geometry: ObjectGeometry,
        *,
        confidence: float,
    ) -> float:
        offset = abs(candidate_offset(geometry, candidate))
        half_length = max(geometry.length_m / 2.0, 1e-6)
        centrality = max(0.0, 1.0 - offset / half_length)
        alignment = abs(math.cos(candidate.yaw_rad - geometry.yaw_rad))
        ideal_opening = (geometry.grasp_width_m or geometry.width_m) + 0.012
        opening_fit = 1.0 - min(1.0, abs(candidate.opening_m - ideal_opening) / 0.03)
        return round(
            0.45 * max(0.0, min(1.0, confidence))
            + 0.30 * centrality
            + 0.15 * alignment
            + 0.10 * opening_fit,
            4,
        )

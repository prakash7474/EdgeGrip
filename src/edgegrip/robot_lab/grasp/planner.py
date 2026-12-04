"""Grasp planning entry point: geometry -> candidates -> validation -> best."""

from __future__ import annotations

import time

from ..config import LabConfig
from ..motion.collision_checker import CollisionChecker
from ..motion.kinematics import ArmKinematics
from ..types import BoundingBox, GraspPlan, ObjectGeometry
from .candidate_generator import generate_candidates
from .geometry import estimate_geometry
from .validator import GraspValidator


class GraspPlanner:
    def __init__(
        self,
        config: LabConfig,
        kinematics: ArmKinematics,
        collision_checker: CollisionChecker,
    ) -> None:
        self.config = config
        self.kinematics = kinematics
        self.collision_checker = collision_checker
        self.validator = GraspValidator(config, kinematics, collision_checker)

    def geometry_for(
        self,
        box: BoundingBox,
        calibration,
        *,
        label: str = "",
        orientation_hint_rad: float | None = None,
    ) -> ObjectGeometry:
        return estimate_geometry(
            box,
            calibration,
            config=self.config,
            label=label,
            orientation_hint_rad=orientation_hint_rad,
        )

    def plan(
        self,
        *,
        track_id: str,
        label: str,
        geometry: ObjectGeometry,
        confidence: float,
    ) -> GraspPlan:
        started = time.perf_counter()
        plan = GraspPlan(track_id=track_id, label=label, geometry=geometry)
        try:
            candidates = generate_candidates(geometry, self.config)
        except Exception as exc:  # defensive: geometry must never crash a task
            plan.status = "NO_VALID_GRASP"
            plan.reasons = [f"geometry_error: {exc}"]
            plan.planning_ms = (time.perf_counter() - started) * 1000.0
            return plan

        for candidate in candidates:
            self.validator.validate(candidate, geometry, confidence=confidence)
        plan.candidates = candidates

        valid = [candidate for candidate in candidates if candidate.valid]
        if valid:
            plan.selected = max(valid, key=lambda item: (item.quality, -item.opening_m))
            plan.status = "VALID"
        else:
            plan.status = "NO_VALID_GRASP"
            reasons: list[str] = []
            for candidate in candidates:
                for reason in candidate.rejection_reasons:
                    if reason not in reasons:
                        reasons.append(reason)
            plan.reasons = reasons or ["no grasp candidate was generated"]

        plan.planning_ms = (time.perf_counter() - started) * 1000.0
        return plan

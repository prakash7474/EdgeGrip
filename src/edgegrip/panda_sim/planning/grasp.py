"""Grasp planning for simple rigid objects.

Candidates are generated from the object's dimensions and estimated pose, then
filtered by gripper clearance, joint limits, IK reachability and collision
checks. A detected object is never assumed to be graspable.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Any

import pybullet as p

from ..config import PandaSimConfig
from ..robot.kinematics import Kinematics
from ..robot.workspace import Workspace
from ..simulation.object_manager import SimObject
from .collision import CollisionChecker
from .ik import IKSolver


@dataclass
class GraspCandidate:
    candidate_id: str
    strategy: str
    position: tuple[float, float, float]
    orientation: tuple[float, float, float, float]
    pregrasp_position: tuple[float, float, float]
    retreat_position: tuple[float, float, float]
    opening_m: float
    closing_direction: tuple[float, float, float]
    quality: float = 0.0
    valid: bool = False
    reasons: list[str] = field(default_factory=list)
    joint_solution: list[float] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "strategy": self.strategy,
            "grasp_position": [round(value, 5) for value in self.position],
            "orientation": [round(value, 6) for value in self.orientation],
            "pregrasp_position": [round(value, 5) for value in self.pregrasp_position],
            "retreat_position": [round(value, 5) for value in self.retreat_position],
            "opening_m": round(self.opening_m, 5),
            "closing_direction": [round(value, 4) for value in self.closing_direction],
            "quality": round(self.quality, 4),
            "valid": self.valid,
            "reasons": list(self.reasons),
            "joint_solution": None if self.joint_solution is None else [round(value, 5) for value in self.joint_solution],
        }


@dataclass
class GraspPlan:
    object_name: str
    status: str
    candidates: list[GraspCandidate] = field(default_factory=list)
    selected: GraspCandidate | None = None
    reasons: list[str] = field(default_factory=list)
    planning_ms: float = 0.0
    object_position: tuple[float, float, float] | None = None
    object_width_m: float | None = None

    @property
    def ok(self) -> bool:
        return self.status == "PLANNED" and self.selected is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "object": self.object_name,
            "status": self.status,
            "reasons": list(self.reasons),
            "planning_ms": round(self.planning_ms, 3),
            "object_position": None if self.object_position is None else [round(value, 5) for value in self.object_position],
            "object_width_m": None if self.object_width_m is None else round(self.object_width_m, 5),
            "selected": self.selected.to_dict() if self.selected else None,
            "candidates": [candidate.to_dict() for candidate in self.candidates],
        }


class GraspPlanner:
    def __init__(
        self,
        manager,
        kinematics: Kinematics,
        ik: IKSolver,
        checker: CollisionChecker,
        workspace: Workspace,
        config: PandaSimConfig,
    ) -> None:
        self.manager = manager
        self.kinematics = kinematics
        self.ik = ik
        self.checker = checker
        self.workspace = workspace
        self.config = config

    def plan(self, item: SimObject, *, yaw_deg: float | None = None) -> GraspPlan:
        started = time.perf_counter()
        if yaw_deg is None:
            euler = p.getEulerFromQuaternion(list(item.orientation))
            yaw_deg = math.degrees(euler[2])
        yaw = math.radians(yaw_deg)
        width = item.grasp_width
        opening = min(
            self.config.max_grasp_width_m,
            max(width + 0.02, self.config.min_grasp_width_m),
        )
        plan = GraspPlan(
            object_name=item.name,
            status="NO_VALID_GRASP",
            object_position=item.position,
            object_width_m=width,
        )
        if width + 0.008 > self.config.max_grasp_width_m:
            plan.reasons.append(
                f"object width {width * 1000:.1f} mm exceeds gripper capacity"
            )
        candidates = [
            self._top_down(item, yaw, opening),
            self._side(item, yaw, opening),
        ]
        for candidate in candidates:
            self._validate(item, candidate)
            plan.candidates.append(candidate)
        valid = [candidate for candidate in candidates if candidate.valid]
        if valid:
            plan.selected = max(valid, key=lambda candidate: candidate.quality)
            plan.status = "PLANNED"
        else:
            plan.reasons.append("no candidate passed clearance, IK and collision checks")
        plan.planning_ms = (time.perf_counter() - started) * 1000.0
        return plan

    # ----------------------------------------------------------- candidates
    def _top_down(self, item: SimObject, yaw: float, opening: float) -> GraspCandidate:
        x, y, z = item.position
        orientation = p.getQuaternionFromEuler([math.pi, 0.0, yaw])
        grasp_z = z + 0.005
        return GraspCandidate(
            candidate_id="top_down",
            strategy="top_down",
            position=(x, y, grasp_z),
            orientation=orientation,
            pregrasp_position=(x, y, grasp_z + self.config.approach_height_m),
            retreat_position=(x, y, grasp_z + self.config.retreat_height_m),
            opening_m=opening,
            # Tool Y axis is the finger travel axis for a tool-down pose.
            closing_direction=(-math.sin(yaw), math.cos(yaw), 0.0),
        )

    def _side(self, item: SimObject, yaw: float, opening: float) -> GraspCandidate:
        x, y, z = item.position
        # Tool approaches along -X with the closing axis horizontal.
        orientation = p.getQuaternionFromEuler([math.pi, -math.pi / 2.0, yaw])
        approach = self.config.approach_height_m
        return GraspCandidate(
            candidate_id="side",
            strategy="side",
            position=(x - approach * 0.5, y, z),
            orientation=orientation,
            pregrasp_position=(x - approach, y, z),
            retreat_position=(x - approach * 1.4, y, z),
            opening_m=opening,
            closing_direction=(math.cos(yaw), math.sin(yaw), 0.0),
        )

    # ------------------------------------------------------------ validation
    def _validate(self, item: SimObject, candidate: GraspCandidate) -> None:
        reasons: list[str] = []
        if candidate.opening_m < item.grasp_width + 0.004:
            reasons.append("gripper opening leaves no clearance")
        if not self.config.min_grasp_width_m <= candidate.opening_m <= self.config.max_grasp_width_m:
            reasons.append(
                f"opening {candidate.opening_m * 1000:.1f} mm outside gripper range"
            )
        for label, point in (
            ("grasp", candidate.position),
            ("pregrasp", candidate.pregrasp_position),
            ("retreat", candidate.retreat_position),
        ):
            reasons.extend(self.workspace.validate_point(point))
            if len(reasons) > 6:
                break
        if not reasons:
            solution = self.ik.solve(
                candidate.position, candidate.orientation, max_iterations=50
            )
            if not solution.converged:
                reasons.append("grasp pose not reachable: " + "; ".join(solution.reasons))
            else:
                candidate.joint_solution = solution.joints
            pregrasp = self.ik.solve(
                candidate.pregrasp_position, candidate.orientation, max_iterations=50
            )
            if not pregrasp.converged:
                reasons.append("pregrasp pose not reachable")
            else:
                # Ignore the target object: the fingers are meant to surround it.
                collision = self.checker.check_configuration(
                    pregrasp.joints, ignore_bodies={item.body_id}
                )
                if collision.collided:
                    reasons.append("pregrasp configuration is in collision")
        candidate.reasons = reasons
        candidate.valid = not reasons
        if candidate.valid:
            clearance = max(
                0.0,
                min(candidate.opening_m, self.config.max_grasp_width_m)
                - item.grasp_width,
            )
            candidate.quality = round(
                min(1.0, 0.55 + clearance * 10.0 + (0.15 if candidate.strategy == "top_down" else 0.0)),
                4,
            )

"""Execute a validated motion plan on the simulation backend.

Commands are interpolated joint targets, never pose teleports. The loop polls
the safety controller between steps, closes the fingers only at the planned
pose, and reports contact/lift verification separately from planning.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from ..config import LabConfig
from ..safety import SafetyController, SafetyViolation
from ..types import MotionPlan
from .planner import PHASE_CLOSE, PHASE_LIFT


@dataclass
class ExecutionResult:
    status: str
    phases: list[str] = field(default_factory=list)
    steps: int = 0
    contacts: int = 0
    object_above_m: float = 0.0
    lift_verified: bool = False
    detail: str = ""
    duration_s: float = 0.0
    verification_source: str = "simulator_ground_truth"

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "phases": list(self.phases),
            "steps": self.steps,
            "contacts": self.contacts,
            "object_lift_m": round(self.object_above_m, 5),
            "lift_verified": self.lift_verified,
            "detail": self.detail,
            "duration_s": round(self.duration_s, 3),
            "verification_source": self.verification_source,
        }


class MotionExecutor:
    def __init__(
        self,
        backend,
        config: LabConfig,
        safety: SafetyController,
    ) -> None:
        self.backend = backend
        self.config = config
        self.safety = safety

    def _height(self, point: tuple[float, float] | None) -> float | None:
        if point is None:
            return None
        return self.backend.object_height_near(point[0], point[1])

    def execute(
        self,
        motion_plan: MotionPlan,
        *,
        track_id: str | None = None,
        approved: bool = False,
        verification_point: tuple[float, float] | None = None,
    ) -> ExecutionResult:
        allowed, reason = self.safety.execution_allowed(approved=approved)
        if not allowed:
            raise SafetyViolation(reason, status="SAFETY_STOP")
        if motion_plan.status != "VALID":
            raise ValueError(
                f"refusing to execute a motion plan in state {motion_plan.status}"
            )
        if self.backend is None:
            raise RuntimeError("no simulation backend is available")

        started = time.perf_counter()
        self.backend.connect()
        result = ExecutionResult(status="EXECUTING")
        object_before_lift: float | None = None
        current = tuple(self.backend.get_joint_positions())
        steps_executed = 0

        for waypoint in motion_plan.waypoints:
            result.phases.append(waypoint.label)
            if waypoint.label == PHASE_CLOSE and track_id is not None and object_before_lift is None:
                object_before_lift = self._height(verification_point)
            steps = max(1, waypoint.steps)
            previous = current
            for index in range(1, steps + 1):
                self.safety.check_motion()
                alpha = index / steps
                target = tuple(
                    a + (b - a) * alpha for a, b in zip(previous, waypoint.joints)
                )
                self.backend.command_joints(target)
                self.backend.step(1)
                steps_executed += 1
            current = tuple(waypoint.joints)
            if waypoint.fingers is not None:
                self.safety.check_motion()
                self.backend.command_fingers(waypoint.fingers)
                self.backend.step(90 if waypoint.label == PHASE_CLOSE else 30)

        result.steps = steps_executed
        result.contacts = int(self.backend.finger_contacts())
        result.duration_s = time.perf_counter() - started

        if track_id is not None:
            after = self._height(verification_point)
            if after is None:
                result.status = "GRASP_FAILED"
                result.detail = "no simulated object was found near the planned grasp point"
                return result
            before = object_before_lift if object_before_lift is not None else after
            result.object_above_m = after - before
            required = self.config.lift_height_m * 0.45
            result.lift_verified = result.object_above_m >= required
            if result.contacts <= 0:
                result.status = "GRASP_FAILED"
                result.detail = "no finger-object contact was detected; lift was not verified"
                return result
            if not result.lift_verified:
                result.status = "GRASP_FAILED"
                result.detail = (
                    f"object rose {result.object_above_m * 1000:.1f} mm, "
                    f"below the {required * 1000:.1f} mm verification threshold"
                )
                return result

        result.status = "COMPLETED"
        if result.detail == "":
            result.detail = (
                "grasp contacts and object displacement were confirmed in simulation"
                if track_id else "motion plan executed"
            )
        return result

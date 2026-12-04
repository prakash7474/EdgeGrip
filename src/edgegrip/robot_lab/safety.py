"""Safety controller for simulation-only Robot Lab motion."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

from .config import LabConfig
from .types import AutonomyMode, utc_now


class SafetyViolation(RuntimeError):
    """Raised when an action is not permitted in the current safety state."""

    def __init__(self, reason: str, status: str = "SAFETY_STOP") -> None:
        super().__init__(reason)
        self.reason = reason
        self.status = status


class ExecutionInterrupted(SafetyViolation):
    """Raised when an execution loop is interrupted after it started."""


@dataclass
class SafetyController:
    config: LabConfig
    mode: AutonomyMode = AutonomyMode.OBSERVE_ONLY
    estop: bool = False
    paused: bool = False
    estop_reason: str = ""
    estop_at: str | None = None
    pause_reason: str = ""
    events: list[dict] = field(default_factory=list)

    def _log(self, kind: str, detail: str = "") -> None:
        self.events.append({"kind": kind, "detail": detail, "timestamp": utc_now()})
        self.events = self.events[-100:]

    def set_mode(self, mode: AutonomyMode | str) -> AutonomyMode:
        resolved = AutonomyMode(mode)
        self.mode = resolved
        self._log("mode_changed", resolved.value)
        return resolved

    # ------------------------------------------------------------- permissions
    def plan_allowed(self) -> tuple[bool, str]:
        if not self.config.enabled:
            return False, "Robot Lab is disabled"
        if self.estop:
            return False, f"emergency stop is latched: {self.estop_reason}"
        if self.mode == AutonomyMode.OBSERVE_ONLY:
            return False, "OBSERVE_ONLY mode does not plan motion; switch to PLAN_ONLY or higher"
        return True, ""

    def execution_allowed(self, *, approved: bool = False) -> tuple[bool, str]:
        if not self.config.enabled:
            return False, "Robot Lab is disabled"
        if self.estop:
            return False, f"emergency stop is latched: {self.estop_reason}"
        if self.paused:
            return False, f"simulation is paused: {self.pause_reason or 'operator pause'}"
        if self.mode in {AutonomyMode.OBSERVE_ONLY, AutonomyMode.PLAN_ONLY}:
            return False, (
                f"{self.mode.value} mode never starts motion; use ASSISTED with an "
                "approval or AUTO_SIMULATION"
            )
        if self.mode == AutonomyMode.ASSISTED and not approved:
            return False, "ASSISTED mode requires an explicit operator approval"
        return True, ""

    def check_motion(self) -> None:
        if self.estop:
            raise ExecutionInterrupted(
                f"emergency stop latched: {self.estop_reason}", status="SAFETY_STOP",
            )
        if self.paused:
            raise ExecutionInterrupted(
                f"simulation paused: {self.pause_reason or 'operator pause'}", status="PAUSED",
            )

    # ------------------------------------------------------------------ events
    def trigger_estop(self, reason: str = "operator emergency stop") -> None:
        self.estop = True
        self.estop_reason = reason
        self.estop_at = utc_now()
        self._log("emergency_stop", reason)

    def clear_estop(self) -> None:
        self.estop = False
        self.estop_reason = ""
        self.estop_at = None
        self._log("emergency_stop_cleared")

    def pause(self, reason: str = "operator pause") -> None:
        self.paused = True
        self.pause_reason = reason
        self._log("paused", reason)

    def resume(self) -> None:
        self.paused = False
        self.pause_reason = ""
        self._log("resumed")

    def reset(self) -> None:
        self.estop = False
        self.paused = False
        self.estop_reason = ""
        self.estop_at = None
        self.pause_reason = ""
        self._log("reset")

    def task_is_fresh(self, created_at: str, *, timeout_s: float | None = None) -> tuple[bool, str]:
        limit = self.config.stale_task_s if timeout_s is None else timeout_s
        try:
            created = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
        except ValueError:
            return False, "task timestamp is invalid"
        age = (datetime.now(timezone.utc) - created).total_seconds()
        if age > limit:
            return False, f"task is stale ({age:.0f} s > {limit:.0f} s)"
        return True, ""

    def status(self) -> dict:
        return {
            "mode": self.mode.value,
            "modes": [mode.value for mode in AutonomyMode],
            "default_mode": AutonomyMode.OBSERVE_ONLY.value,
            "estop": self.estop,
            "estopped": self.estop,
            "estop_reason": self.estop_reason,
            "estop_at": self.estop_at,
            "paused": self.paused,
            "pause_reason": self.pause_reason,
            "physical_actuation": "disabled",
            "simulation_only": True,
            "events": list(self.events[-10:]),
        }

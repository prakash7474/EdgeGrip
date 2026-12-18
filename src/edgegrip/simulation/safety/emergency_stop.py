"""Simulation emergency stop latch."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone


class EmergencyStopActive(RuntimeError):
    """Raised when motion is requested while the e-stop is latched."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


@dataclass
class EmergencyStop:
    latched: bool = False
    reason: str = ""
    triggered_at: str | None = None
    events: list[dict] = field(default_factory=list)

    def trigger(self, reason: str = "emergency stop") -> None:
        self.latched = True
        self.reason = reason
        self.triggered_at = _now()
        self.events.append({"kind": "triggered", "reason": reason, "timestamp": self.triggered_at})

    def clear(self) -> None:
        self.latched = False
        self.reason = ""
        self.triggered_at = None
        self.events.append({"kind": "cleared", "timestamp": _now()})

    def check(self) -> None:
        if self.latched:
            raise EmergencyStopActive(f"emergency stop latched: {self.reason}")

    def status(self) -> dict:
        return {
            "latched": self.latched,
            "reason": self.reason,
            "triggered_at": self.triggered_at,
            "events": list(self.events[-10:]),
        }

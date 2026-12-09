"""Emergency-stop latch shared by the safety controller and tasks.

This is a software stop for a simulation. It is not a hardware e-stop and it
cannot cut servo power on a real robot.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


@dataclass
class EmergencyStop:
    latched: bool = False
    reason: str = ""
    triggered_at: str = ""
    _cancel: threading.Event = field(default_factory=threading.Event, repr=False)

    def trigger(self, reason: str) -> None:
        self.latched = True
        self.reason = str(reason)
        self.triggered_at = _now()
        self._cancel.set()

    def clear(self) -> None:
        self.latched = False
        self.reason = ""
        self.triggered_at = ""
        self._cancel.clear()

    @property
    def cancel_event(self) -> threading.Event:
        return self._cancel

    def to_dict(self) -> dict[str, object]:
        return {
            "latched": self.latched,
            "reason": self.reason,
            "triggered_at": self.triggered_at,
            "scope": "simulation software stop",
        }

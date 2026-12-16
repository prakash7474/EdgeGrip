"""Simulation event log."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


@dataclass
class SimulationEvent:
    kind: str
    detail: str = ""
    timestamp: str = field(default_factory=utc_now)

    def to_dict(self) -> dict:
        return {"kind": self.kind, "detail": self.detail, "timestamp": self.timestamp}


@dataclass
class EventLog:
    max_events: int = 200
    events: list[SimulationEvent] = field(default_factory=list)

    def record(self, kind: str, detail: str = "") -> SimulationEvent:
        event = SimulationEvent(kind=kind, detail=detail)
        self.events.append(event)
        if len(self.events) > self.max_events:
            self.events = self.events[-self.max_events :]
        return event

    def recent(self, limit: int = 20) -> list[dict]:
        return [event.to_dict() for event in self.events[-limit:]]

    def clear(self) -> None:
        self.events.clear()

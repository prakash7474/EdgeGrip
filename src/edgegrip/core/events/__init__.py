"""Domain event contracts and an in-process event bus.

The event types are transport-agnostic. Package code may publish domain events
through :class:`EventPublisher`; the initial implementation is an in-memory bus
used by tests and single-process flows.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol, runtime_checkable

WILDCARD = "*"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class DomainEvent:
    """Immutable event with a name, payload, source and UTC timestamp."""

    name: str
    payload: Mapping[str, Any] = field(default_factory=dict)
    source: str = ""
    timestamp: str = field(default_factory=_utc_now)

    def __post_init__(self) -> None:
        if not str(self.name).strip():
            raise ValueError("event name must not be empty")
        object.__setattr__(self, "payload", dict(self.payload))

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "payload": dict(self.payload),
            "source": self.source,
            "timestamp": self.timestamp,
        }


EventHandler = Callable[[DomainEvent], None]
Unsubscribe = Callable[[], None]


@runtime_checkable
class EventPublisher(Protocol):
    """Contract for anything that can publish a domain event."""

    def publish(self, event: DomainEvent) -> None: ...


@runtime_checkable
class EventBus(EventPublisher, Protocol):
    """Publisher plus subscription contract."""

    def subscribe(self, name: str, handler: EventHandler) -> Unsubscribe: ...


class InMemoryEventBus:
    """Thread-safe in-process event bus with optional history."""

    def __init__(self, *, keep_history: bool = False, max_history: int = 1000) -> None:
        self._lock = threading.Lock()
        self._handlers: dict[str, list[EventHandler]] = {}
        self._history: list[DomainEvent] = []
        self._keep_history = bool(keep_history)
        self._max_history = max(1, int(max_history))

    def subscribe(self, name: str, handler: EventHandler) -> Unsubscribe:
        if not callable(handler):
            raise TypeError("event handler must be callable")
        with self._lock:
            self._handlers.setdefault(str(name or WILDCARD), []).append(handler)

        def unsubscribe() -> None:
            with self._lock:
                handlers = self._handlers.get(str(name or WILDCARD))
                if handlers and handler in handlers:
                    handlers.remove(handler)
                    if not handlers:
                        self._handlers.pop(str(name or WILDCARD), None)

        return unsubscribe

    def publish(self, event: DomainEvent) -> None:
        with self._lock:
            handlers = list(self._handlers.get(event.name, ()))
            handlers.extend(self._handlers.get(WILDCARD, ()))
            if self._keep_history:
                self._history.append(event)
                if len(self._history) > self._max_history:
                    del self._history[: len(self._history) - self._max_history]
        for handler in handlers:
            handler(event)

    def history(self, name: str | None = None) -> tuple[DomainEvent, ...]:
        with self._lock:
            events = tuple(self._history)
        if name is None:
            return events
        return tuple(event for event in events if event.name == name)

    def handler_count(self, name: str | None = None) -> int:
        with self._lock:
            if name is None:
                return sum(len(handlers) for handlers in self._handlers.values())
            return len(self._handlers.get(name, ()))


__all__ = [
    "DomainEvent",
    "EventBus",
    "EventHandler",
    "EventPublisher",
    "InMemoryEventBus",
    "Unsubscribe",
    "WILDCARD",
]

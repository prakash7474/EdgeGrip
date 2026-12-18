"""Lifecycle result types and errors for the application container."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from edgegrip.core.exceptions import EdgeGripError


class ApplicationStartupError(EdgeGripError):
    """Application startup failed; cleanup was attempted."""


class ApplicationShutdownError(EdgeGripError):
    """One or more application components failed during shutdown."""


@dataclass(frozen=True)
class LifecycleReport:
    """Outcome of one startup or shutdown operation."""

    started: bool
    phase: str
    cleaned: tuple[str, ...] = ()
    errors: tuple[tuple[str, str], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "started": self.started,
            "phase": self.phase,
            "cleaned": list(self.cleaned),
            "errors": [
                {"component": name, "error": error} for name, error in self.errors
            ],
        }


__all__ = [
    "ApplicationShutdownError",
    "ApplicationStartupError",
    "LifecycleReport",
]

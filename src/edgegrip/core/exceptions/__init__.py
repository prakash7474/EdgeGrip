"""Typed exception hierarchy shared across EdgeGrip packages.

The classes carry an optional ``details`` mapping for callers that log or map
errors at an API boundary. Domain packages may keep their existing exception
classes during migration; new code should use these base types or subclass
them.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


class EdgeGripError(Exception):
    """Base class for all EdgeGrip-specific errors."""

    def __init__(self, message: str, *, details: Mapping[str, Any] | None = None) -> None:
        text = str(message)
        super().__init__(text)
        self.message = text
        self.details: dict[str, Any] = dict(details or {})

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-safe error description (never includes secrets)."""

        payload: dict[str, Any] = {"error": type(self).__name__, "message": self.message}
        if self.details:
            payload["details"] = dict(self.details)
        return payload


class ConfigurationError(EdgeGripError):
    """Configuration is missing, invalid, or inconsistent."""


class ValidationError(EdgeGripError):
    """Input or domain data failed validation."""


class NotFoundError(EdgeGripError):
    """A requested resource does not exist."""


class ConflictError(EdgeGripError):
    """An operation conflicts with existing state or a duplicate claim."""


class PermissionDeniedError(EdgeGripError):
    """The caller is not allowed to perform the operation."""


class UnavailableError(EdgeGripError):
    """A required dependency or backend is unavailable."""


class ExternalServiceError(EdgeGripError):
    """An external provider or service failed."""

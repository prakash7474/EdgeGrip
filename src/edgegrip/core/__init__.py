"""Shared EdgeGrip core contracts.

This package holds dependency-free foundations used by the other packages:
configuration readers, logging and redaction, exception types, domain events
and structural interface protocols.
"""

from __future__ import annotations

from .exceptions import (
    ConfigurationError,
    ConflictError,
    EdgeGripError,
    ExternalServiceError,
    NotFoundError,
    PermissionDeniedError,
    UnavailableError,
    ValidationError,
)

__all__ = [
    "ConfigurationError",
    "ConflictError",
    "EdgeGripError",
    "ExternalServiceError",
    "NotFoundError",
    "PermissionDeniedError",
    "UnavailableError",
    "ValidationError",
]

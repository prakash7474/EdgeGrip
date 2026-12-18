"""Application composition root, settings and lifecycle management."""

from __future__ import annotations

from .composition import PROJECT_ROOT, create_application
from .context import Application
from .lifecycle import (
    ApplicationShutdownError,
    ApplicationStartupError,
    LifecycleReport,
)
from .settings import ApplicationSettings

__all__ = [
    "Application",
    "ApplicationSettings",
    "ApplicationShutdownError",
    "ApplicationStartupError",
    "LifecycleReport",
    "PROJECT_ROOT",
    "create_application",
]

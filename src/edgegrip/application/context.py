"""Explicit application context and centralized lifecycle management.

The context holds already-constructed shared services. Optional services
(Robot Lab, vision, fleet) are constructed lazily through injected factories and
closed in reverse order during shutdown. There is no global mutable registry.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from edgegrip.core.events import DomainEvent, EventBus
from edgegrip.core.logging import get_logger, redact_text

from .lifecycle import (
    ApplicationShutdownError,
    ApplicationStartupError,
    LifecycleReport,
)
from .settings import ApplicationSettings

_LOG = get_logger("application")


def _close_callable(component: Any) -> Callable[[], None] | None:
    for attribute in ("close", "shutdown", "stop_monitor"):
        candidate = getattr(component, attribute, None)
        if callable(candidate):
            return candidate
    return None


class Application:
    """Application context with explicit construction and lifecycle hooks."""

    def __init__(
        self,
        *,
        settings: ApplicationSettings,
        source: Any,
        run_manager: Any,
        provider_manager: Any,
        console: Any,
        security: Any,
        event_bus: EventBus,
        demo: bool,
        token: str = "",
        robot_lab: Any = None,
        vision: Any = None,
        fleet: Any = None,
        robot_lab_factory: Callable[[], Any] | None = None,
        vision_factory: Callable[[], Any] | None = None,
        fleet_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.settings = settings
        self.event_bus = event_bus
        self.source = source
        self.run_manager = run_manager
        self.provider_manager = provider_manager
        self.console = console
        self.security = security
        self.demo = bool(demo)
        self._token = str(token or "").strip()
        self.robot_lab = robot_lab
        self.vision = vision
        self.fleet = fleet
        self._robot_lab_factory = robot_lab_factory
        self._vision_factory = vision_factory
        self._fleet_factory = fleet_factory
        self._lock = threading.RLock()
        self._startup_hooks: list[tuple[str, Callable[[], None]]] = []
        self._cleanup_hooks: list[tuple[str, Callable[[], None]]] = []
        self._started = False
        self._closed = False
        self.startup_report: LifecycleReport | None = None
        self.shutdown_report: LifecycleReport | None = None

        self.register_startup_hook("settings", self.settings.validate)
        self._register_cleanup_locked("source", source)
        self._register_cleanup_locked("run_manager", run_manager)
        if robot_lab is not None:
            self._register_cleanup_locked("robot_lab", robot_lab)
        if vision is not None:
            self._register_cleanup_locked("vision", vision)
        if fleet is not None:
            self._register_cleanup_locked("fleet", fleet)

    # ------------------------------------------------------------- properties
    @property
    def token(self) -> str:
        """Resolved API token (never include in logs or API bodies)."""

        return self._token

    @property
    def token_configured(self) -> bool:
        return bool(self._token)

    @property
    def is_started(self) -> bool:
        return self._started

    @property
    def is_closed(self) -> bool:
        return self._closed

    # ---------------------------------------------------------- hook registry
    def register_startup_hook(self, name: str, callback: Callable[[], None]) -> None:
        if not callable(callback):
            raise TypeError("startup hook must be callable")
        with self._lock:
            self._startup_hooks.append((str(name), callback))

    def register_cleanup_hook(self, name: str, callback: Callable[[], None]) -> None:
        if not callable(callback):
            raise TypeError("cleanup hook must be callable")
        with self._lock:
            self._cleanup_hooks.append((str(name), callback))

    def _register_cleanup_locked(self, name: str, component: Any) -> None:
        callback = _close_callable(component)
        if callback is not None:
            self._cleanup_hooks.append((name, callback))

    # ----------------------------------------------------- optional providers
    def get_robot_lab(self) -> Any:
        with self._lock:
            if self.robot_lab is None:
                if self._robot_lab_factory is None:
                    raise RuntimeError("no Robot Lab factory configured")
                self.robot_lab = self._robot_lab_factory()
                self._register_cleanup_locked("robot_lab", self.robot_lab)
            return self.robot_lab

    def get_vision(self) -> Any:
        with self._lock:
            if self.vision is None:
                if self._vision_factory is None:
                    raise RuntimeError("no vision factory configured")
                self.vision = self._vision_factory()
                self._register_cleanup_locked("vision", self.vision)
            return self.vision

    def get_fleet(self) -> Any:
        with self._lock:
            if self.fleet is None:
                if self._fleet_factory is None:
                    raise RuntimeError("no fleet factory configured")
                self.fleet = self._fleet_factory()
                self._register_cleanup_locked("fleet", self.fleet)
            return self.fleet

    # --------------------------------------------------------------- lifecycle
    def _publish(self, name: str, payload: dict[str, Any]) -> None:
        self.event_bus.publish(
            DomainEvent(name, payload, source="edgegrip.application")
        )

    def _secret_values(self) -> tuple[str, ...]:
        values = list(self.settings.secrets)
        if self._token:
            values.append(self._token)
        return tuple(values)

    def _run_cleanup_locked(self) -> LifecycleReport:
        cleaned: list[str] = []
        errors: list[tuple[str, str]] = []
        hooks = list(self._cleanup_hooks)
        self._cleanup_hooks.clear()
        for name, callback in reversed(hooks):
            try:
                callback()
                cleaned.append(name)
            except Exception as exc:  # recorded and re-raised by the caller
                errors.append(
                    (name, f"{type(exc).__name__}: {redact_text(str(exc), self._secret_values())}")
                )
        return LifecycleReport(
            started=False,
            phase="cleanup",
            cleaned=tuple(cleaned),
            errors=tuple(errors),
        )

    def _safe_error_text(self, exc: Exception) -> str:
        return redact_text(str(exc), self._secret_values())

    def startup(self) -> LifecycleReport:
        """Validate settings and run startup hooks. Rolls back on failure."""

        with self._lock:
            if self._started and not self._closed:
                return self.startup_report or LifecycleReport(True, "startup")
            if self._closed:
                raise ApplicationStartupError("application is closed")
            current = "startup"
            try:
                for name, hook in list(self._startup_hooks):
                    current = name
                    hook()
            except Exception as exc:
                cleanup = self._run_cleanup_locked()
                self._started = False
                self._closed = True
                message = self._safe_error_text(exc)
                self._publish(
                    "application.startup_failed",
                    {
                        "hook": current,
                        "error": type(exc).__name__,
                        "cleanup_errors": len(cleanup.errors),
                    },
                )
                self.shutdown_report = LifecycleReport(
                    started=False,
                    phase="startup_rollback",
                    cleaned=cleanup.cleaned,
                    errors=cleanup.errors,
                )
                _LOG.error(
                    "Application startup failed at %s (%s)",
                    current,
                    type(exc).__name__,
                )
                raise ApplicationStartupError(
                    f"application startup failed at {current}: {message}",
                    details={
                        "hook": current,
                        "cause": type(exc).__name__,
                        "message": message,
                        "cleanup": cleanup.to_dict(),
                    },
                ) from exc

            self._started = True
            self._closed = False
            report = LifecycleReport(started=True, phase="startup")
            self.startup_report = report
            self._publish(
                "application.started",
                {"demo": self.demo, "cleanup_components": len(self._cleanup_hooks)},
            )
            return report

    def shutdown(self) -> LifecycleReport:
        """Stop/close resources in reverse order and report every error."""

        with self._lock:
            if self._closed and not self._cleanup_hooks:
                return self.shutdown_report or LifecycleReport(False, "shutdown")

            self._publish("application.stopping", {"demo": self.demo})
            cleanup = self._run_cleanup_locked()
            self._started = False
            self._closed = True
            report = LifecycleReport(
                started=False,
                phase="shutdown",
                cleaned=cleanup.cleaned,
                errors=cleanup.errors,
            )
            self.shutdown_report = report
            self._publish(
                "application.stopped",
                {"cleaned": len(cleanup.cleaned), "errors": len(cleanup.errors)},
            )
            for name, error in cleanup.errors:
                _LOG.error(
                    "Application cleanup failed for %s: %s",
                    name,
                    redact_text(error, self._secret_values()),
                )
            if cleanup.errors:
                raise ApplicationShutdownError(
                    "application shutdown completed with errors",
                    details=report.to_dict(),
                )
            return report


__all__ = ["Application"]

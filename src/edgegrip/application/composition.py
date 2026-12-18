"""Composition root for the EdgeGrip console application.

All concrete construction for the UI application happens here. Tests may inject
any service through explicit arguments; defaults are created lazily and
explicitly, never at import time.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from edgegrip.core.events import EventBus, InMemoryEventBus
from edgegrip.fleet.manager import FleetManager
from edgegrip.providers.manager import ProviderManager
from edgegrip.robot_lab.engine import RobotLabEngine
from edgegrip.vision.service import build_analyzer
from ui.console import DemoConsole, DemoProviderManager, LiveConsole
from ui.data import DemoSource, LiveSource, parse_mock_providers
from ui.run_control import PROJECT_ROOT, RunManager
from ui.security import SecurityPolicy

from .context import Application
from .settings import ApplicationSettings


def _build_source(
    *,
    demo: bool,
    mock_providers: list[str] | None,
    project_root: Path,
    settings: ApplicationSettings,
) -> Any:
    if demo:
        return DemoSource()
    cli_mocks = parse_mock_providers(mock_providers or [])
    env_mocks = cli_mocks or parse_mock_providers(settings.ui_mock_providers)
    return LiveSource(
        project_root=project_root,
        mock_providers=env_mocks or None,
        telemetry_path=settings.router_telemetry_path or None,
    )


def _build_provider_manager(
    *,
    demo: bool,
    settings: ApplicationSettings,
) -> Any:
    if demo:
        return DemoProviderManager()
    return ProviderManager(config_path=settings.providers_config or None)


def _build_console(
    *,
    demo: bool,
    source: Any,
    provider_manager: Any,
    project_root: Path,
    manifest_path: str | Path | None,
    decision_log_path: str | Path | None,
    settings: ApplicationSettings,
) -> Any:
    if demo:
        return DemoConsole(source, provider_manager)
    return LiveConsole(
        source,
        provider_manager,
        project_root=project_root,
        manifest_path=manifest_path or settings.model_registry_path or None,
        decision_log_path=decision_log_path or settings.decision_log_path or None,
    )


def create_application(
    *,
    demo: bool = False,
    token: str | None = None,
    mock_providers: list[str] | None = None,
    source: Any = None,
    run_manager: Any = None,
    provider_manager: Any = None,
    project_root: Path | None = None,
    console: Any = None,
    read_only: bool = False,
    csrf_mode: str = "browser",
    allowed_hosts: list[str] | None = None,
    audit_path: str | Path | None = None,
    manifest_path: str | Path | None = None,
    decision_log_path: str | Path | None = None,
    robot_lab: Any = None,
    fleet: Any = None,
    vision: Any = None,
    settings: ApplicationSettings | None = None,
    event_bus: EventBus | None = None,
) -> Application:
    """Construct the application context and all shared dependencies."""

    resolved_settings = settings or ApplicationSettings.from_env(project_root=project_root)
    root = Path(project_root) if project_root is not None else resolved_settings.project_root
    resolved_token = (
        token if token is not None else resolved_settings.api_token
    ).strip()

    resolved_source = source if source is not None else _build_source(
        demo=demo,
        mock_providers=mock_providers,
        project_root=root,
        settings=resolved_settings,
    )
    resolved_run_manager = run_manager if run_manager is not None else RunManager(
        demo=demo,
        project_root=root,
        source=resolved_source,
    )
    resolved_provider_manager = (
        provider_manager
        if provider_manager is not None
        else _build_provider_manager(demo=demo, settings=resolved_settings)
    )
    resolved_console = console if console is not None else _build_console(
        demo=demo,
        source=resolved_source,
        provider_manager=resolved_provider_manager,
        project_root=root,
        manifest_path=manifest_path,
        decision_log_path=decision_log_path,
        settings=resolved_settings,
    )
    policy = SecurityPolicy(
        allowed_hosts=allowed_hosts or [],
        csrf_mode=csrf_mode,
        read_only=read_only,
        audit_path=audit_path,
    )
    bus = event_bus if event_bus is not None else InMemoryEventBus(keep_history=True)
    return Application(
        settings=resolved_settings,
        source=resolved_source,
        run_manager=resolved_run_manager,
        provider_manager=resolved_provider_manager,
        console=resolved_console,
        security=policy,
        event_bus=bus,
        demo=demo,
        token=resolved_token,
        robot_lab=robot_lab,
        vision=vision,
        fleet=fleet,
        robot_lab_factory=lambda: RobotLabEngine(),
        vision_factory=lambda: build_analyzer(),
        fleet_factory=lambda: FleetManager(
            provider_manager=resolved_provider_manager,
            audit=policy.audit,
        ),
    )


__all__ = ["PROJECT_ROOT", "create_application"]

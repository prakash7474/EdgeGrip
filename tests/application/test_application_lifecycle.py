"""M2 tests: composition root, lifecycle, settings, DI and FastAPI wiring."""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from edgegrip.application import (
    Application,
    ApplicationSettings,
    ApplicationShutdownError,
    ApplicationStartupError,
    create_application,
)
from edgegrip.core.events import InMemoryEventBus
from edgegrip.core.exceptions import ConfigurationError
from edgegrip.vision.service import UnavailableVision
from ui.run_control import RunManager
from ui.server import create_app


class _FakeSource:
    def __init__(self) -> None:
        self.closed = 0
        self.environment = "fake"

    def close(self) -> None:
        self.closed += 1


class _FakeRunManager:
    def __init__(self) -> None:
        self.closed = 0

    def status(self) -> dict:
        return {"status": "idle", "pid": None}

    def close(self) -> None:
        self.closed += 1


class _FakeProviderManager:
    def __init__(self) -> None:
        self.rows = {"version": 1, "providers": [{"id": "fake"}]}

    def list(self) -> dict:
        return self.rows


class _FakeConsole:
    def environment(self) -> dict:
        return {"label": "fake", "source": "test", "synthetic": True}


def _console_for_test() -> _FakeConsole:
    return _FakeConsole()


def _event_names(application: Application) -> list[str]:
    return [event.name for event in application.event_bus.history()]


# ------------------------------------------------------------ composition
def test_application_composition_root_constructs_services():
    source = _FakeSource()
    run_manager = _FakeRunManager()
    provider_manager = _FakeProviderManager()
    console = _console_for_test()
    app = create_application(
        demo=True,
        source=source,
        run_manager=run_manager,
        provider_manager=provider_manager,
        console=console,
    )

    assert isinstance(app, Application)
    assert app.source is source
    assert app.run_manager is run_manager
    assert app.provider_manager is provider_manager
    assert app.console is console
    assert app.security is not None
    assert isinstance(app.event_bus, InMemoryEventBus)
    assert app.demo is True
    assert app.is_started is False
    assert app.is_closed is False
    assert app.robot_lab is None and app.vision is None and app.fleet is None


def test_application_dependency_injection_uses_mocks():
    source = _FakeSource()
    run_manager = _FakeRunManager()
    provider_manager = _FakeProviderManager()
    console = _console_for_test()
    fake_robot = object()
    fake_vision = UnavailableVision("injected-vision")
    fake_fleet = object()

    app = create_application(
        demo=True,
        source=source,
        run_manager=run_manager,
        provider_manager=provider_manager,
        console=console,
        robot_lab=fake_robot,
        vision=fake_vision,
        fleet=fake_fleet,
    )

    assert app.get_robot_lab() is fake_robot
    assert app.get_vision() is fake_vision
    assert app.get_fleet() is fake_fleet
    assert app.source is source
    assert app.console is console


# -------------------------------------------------------------- settings
def test_application_settings_load_and_validate(tmp_path):
    env = {
        "API_TOKEN": "  secret-token-value  ",
        "ENVIRONMENT_LABEL": "factory",
        "UI_MOCK_PROVIDERS": "a=http://127.0.0.1:1, b=http://127.0.0.1:2",
        "ROUTER_TELEMETRY_PATH": "logs/telemetry.jsonl",
        "PROVIDERS_CONFIG": "providers.yaml",
        "MODEL_REGISTRY_PATH": "models/manifest.json",
        "DECISION_LOG_PATH": "logs/decisions.db",
        "DECISION_DB_PATH": "other.db",
        "MQTT_BROKER_HOST": "127.0.0.2",
        "MQTT_BROKER_PORT": "1884",
        "ACTUATION_SERIAL_PORT": "/dev/ttyUSB0",
        "ACTUATION_TRANSPORT": "serial",
    }
    settings = ApplicationSettings.from_env(project_root=tmp_path, environ=env)
    settings.validate()
    assert settings.project_root == tmp_path
    assert settings.api_token == "secret-token-value"
    assert settings.token_configured is True
    assert settings.environment_label == "factory"
    assert settings.ui_mock_providers == (
        "a=http://127.0.0.1:1",
        "b=http://127.0.0.1:2",
    )
    assert settings.mqtt_broker_host == "127.0.0.2"
    assert settings.mqtt_broker_port == 1884
    assert settings.actuation_serial_port == "/dev/ttyUSB0"

    assert "secret-token-value" not in repr(settings)
    visible = settings.redacted()
    assert "secret-token-value" not in str(visible)
    assert visible["token_configured"] is True

    bad_port_env = ApplicationSettings.from_env(
        project_root=tmp_path, environ={"MQTT_BROKER_PORT": "not-a-number"}
    )
    assert bad_port_env.mqtt_broker_port == 1883

    with pytest.raises(ConfigurationError):
        ApplicationSettings(project_root=tmp_path, mqtt_broker_port=0).validate()
    with pytest.raises(ConfigurationError):
        ApplicationSettings(project_root=tmp_path, api_token="a\nb").validate()


# -------------------------------------------------------------- lifecycle
def test_application_startup_runs_hooks_and_is_idempotent():
    app = create_application(
        demo=True,
        source=_FakeSource(),
        run_manager=_FakeRunManager(),
        provider_manager=_FakeProviderManager(),
        console=_console_for_test(),
    )
    calls: list[str] = []
    app.register_startup_hook("probe", lambda: calls.append("probe"))

    report = app.startup()
    assert report.started is True
    assert app.is_started is True
    assert calls == ["probe"]
    assert "application.started" in _event_names(app)

    again = app.startup()
    assert again is report
    assert calls == ["probe"]


def test_application_shutdown_closes_components_in_reverse_and_is_idempotent():
    source = _FakeSource()
    run_manager = _FakeRunManager()
    app = create_application(
        demo=True,
        source=source,
        run_manager=run_manager,
        provider_manager=_FakeProviderManager(),
        console=_console_for_test(),
    )
    order: list[str] = []
    app.register_cleanup_hook("first", lambda: order.append("first"))
    app.register_cleanup_hook("second", lambda: order.append("second"))
    app.startup()

    report = app.shutdown()
    assert app.is_started is False and app.is_closed is True
    assert source.closed == 1 and run_manager.closed == 1
    assert order == ["second", "first"]
    assert "second" in report.cleaned and "first" in report.cleaned
    assert "application.stopping" in _event_names(app)
    assert "application.stopped" in _event_names(app)

    again = app.shutdown()
    assert again is report
    assert source.closed == 1 and run_manager.closed == 1


def test_application_partial_startup_failure_cleans_up_and_redacts():
    source = _FakeSource()
    run_manager = _FakeRunManager()
    app = create_application(
        demo=True,
        token="startup-secret-token",
        source=source,
        run_manager=run_manager,
        provider_manager=_FakeProviderManager(),
        console=_console_for_test(),
    )
    app.register_startup_hook(
        "fail",
        lambda: (_ for _ in ()).throw(RuntimeError("boom startup-secret-token")),
    )

    with pytest.raises(ApplicationStartupError) as caught:
        app.startup()

    assert app.is_started is False and app.is_closed is True
    assert source.closed == 1 and run_manager.closed == 1
    assert caught.value.details["hook"] == "fail"
    assert "startup-secret-token" not in str(caught.value)
    assert "startup-secret-token" not in str(caught.value.details)
    assert "application.startup_failed" in _event_names(app)


def test_application_shutdown_reports_cleanup_errors_and_continues(caplog):
    app = create_application(
        demo=True,
        source=_FakeSource(),
        run_manager=_FakeRunManager(),
        provider_manager=_FakeProviderManager(),
        console=_console_for_test(),
    )
    called: list[str] = []
    app.register_cleanup_hook(
        "bad",
        lambda: (_ for _ in ()).throw(RuntimeError("cleanup-failed")),
    )
    app.register_cleanup_hook("good", lambda: called.append("good"))
    app.startup()

    with caplog.at_level(logging.ERROR, logger="edgegrip.application"):
        with pytest.raises(ApplicationShutdownError) as caught:
            app.shutdown()

    assert called == ["good"]
    assert caught.value.details["errors"][0]["component"] == "bad"
    assert "cleanup-failed" in caplog.text


# ---------------------------------------------------------- FastAPI wiring
def test_application_fastapi_initialization_and_lifespan():
    with tempfile.TemporaryDirectory() as directory:
        audit_path = Path(directory) / "audit.jsonl"
        app = create_app(demo=True, audit_path=audit_path)
        application = app.state.application
        assert isinstance(application, Application)
        assert app.state.source is application.source
        assert app.state.console is application.console
        assert app.state.security is application.security
        assert application.is_started is False

        with TestClient(app) as client:
            assert application.is_started is True
            response = client.get("/healthz")
            assert response.status_code == 200
            assert response.json()["demo"] is True
            session = client.get("/api/session")
            assert session.status_code == 200
            assert session.json()["demo"] is True

        assert application.is_started is False
        assert application.is_closed is True


def test_application_injected_dependencies_are_available_to_routes():
    vision = UnavailableVision("injected-vision")
    provider_manager = _FakeProviderManager()
    with tempfile.TemporaryDirectory() as directory:
        app = create_app(
            demo=True,
            audit_path=Path(directory) / "audit.jsonl",
            vision=vision,
            provider_manager=provider_manager,
        )
        client = TestClient(app)
        status = client.get("/api/vision/status")
        assert status.status_code == 200
        assert status.json()["error"] == "injected-vision"
        providers = client.get("/api/providers")
        assert providers.status_code == 200
        assert providers.json() == provider_manager.rows
        assert app.state.application.vision is vision
        assert app.state.application.provider_manager is provider_manager
        assert app.state.vision is vision
        assert app.state.providers is provider_manager


def test_application_offline_mock_startup_does_not_build_optional_services():
    with tempfile.TemporaryDirectory() as directory:
        app = create_app(demo=True, audit_path=Path(directory) / "audit.jsonl")
        application = app.state.application
        with TestClient(app) as client:
            assert client.get("/healthz").status_code == 200
            assert client.get("/api/session").status_code == 200
            assert application.robot_lab is None
            assert application.vision is None
            assert application.fleet is None
        assert application.is_closed is True


def test_application_existing_ui_entrypoint_still_builds_app(monkeypatch):
    from ui import __main__ as entry

    captured: dict = {}
    monkeypatch.delenv("API_TOKEN", raising=False)
    monkeypatch.setattr(
        entry.uvicorn,
        "run",
        lambda app, **kwargs: captured.update(app=app, kwargs=kwargs),
    )
    code = entry.main(["--demo", "--port", "8123"])
    assert code == 0
    app = captured["app"]
    assert app.state.application.demo is True
    assert app.state.application.token_configured is False
    assert captured["kwargs"]["port"] == 8123


def test_application_run_manager_close_is_safe_when_idle(tmp_path):
    manager = RunManager(demo=True, project_root=tmp_path)
    manager.close()
    assert manager.status()["status"] == "idle"

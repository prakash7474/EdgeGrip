"""Application-level configuration loaded through ``edgegrip.core.config``.

Existing environment variable names and defaults are preserved. Secrets such
as ``API_TOKEN`` are excluded from ``repr`` and from :meth:`redacted`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from edgegrip.core.config import env_int, env_text
from edgegrip.core.exceptions import ConfigurationError

PROJECT_ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class ApplicationSettings:
    """Typed settings for the EdgeGrip console application."""

    project_root: Path = PROJECT_ROOT
    api_token: str = field(default="", repr=False)
    environment_label: str = "live"
    ui_mock_providers: tuple[str, ...] = ()
    router_telemetry_path: str = ""
    providers_config: str = ""
    model_registry_path: str = ""
    decision_log_path: str = ""
    decision_db_path: str = ""
    mqtt_broker_host: str = "127.0.0.1"
    mqtt_broker_port: int = 1883
    actuation_serial_port: str = ""
    actuation_transport: str = ""

    @property
    def token_configured(self) -> bool:
        return bool(self.api_token)

    @property
    def secrets(self) -> tuple[str, ...]:
        return (self.api_token,) if self.api_token else ()

    def redacted(self) -> dict[str, object]:
        """Return settings safe to log; never includes secret values."""

        return {
            "project_root": str(self.project_root),
            "token_configured": self.token_configured,
            "environment_label": self.environment_label,
            "ui_mock_providers": list(self.ui_mock_providers),
            "router_telemetry_path": self.router_telemetry_path,
            "providers_config": self.providers_config,
            "model_registry_path": self.model_registry_path,
            "decision_log_path": self.decision_log_path,
            "decision_db_path": self.decision_db_path,
            "mqtt_broker_host": self.mqtt_broker_host,
            "mqtt_broker_port": self.mqtt_broker_port,
            "actuation_serial_port": self.actuation_serial_port,
            "actuation_transport": self.actuation_transport,
        }

    def validate(self) -> None:
        """Validate app-level values; called during application startup."""

        if not isinstance(self.project_root, Path):
            raise ConfigurationError("project_root must be a pathlib.Path")
        if not str(self.project_root).strip():
            raise ConfigurationError("project_root must not be empty")
        if not isinstance(self.mqtt_broker_port, int) or isinstance(self.mqtt_broker_port, bool):
            raise ConfigurationError("mqtt_broker_port must be an integer")
        if not 1 <= self.mqtt_broker_port <= 65535:
            raise ConfigurationError("mqtt_broker_port must be between 1 and 65535")
        if "\n" in self.api_token or "\r" in self.api_token:
            raise ConfigurationError("api_token must not contain line breaks")

    @classmethod
    def from_env(
        cls,
        *,
        project_root: Path | str | None = None,
        environ: Mapping[str, str] | None = None,
    ) -> "ApplicationSettings":
        """Load application settings from environment variables."""

        root = Path(project_root) if project_root is not None else PROJECT_ROOT
        raw_mocks = env_text("UI_MOCK_PROVIDERS", "", environ=environ)
        mock_providers = tuple(
            part.strip() for part in raw_mocks.split(",") if part.strip()
        )
        try:
            broker_port = env_int("MQTT_BROKER_PORT", 1883, environ=environ)
        except ConfigurationError:
            # Preserve the existing console behaviour: a malformed port falls
            # back to the default instead of blocking the dashboard.
            broker_port = 1883
        return cls(
            project_root=root,
            api_token=env_text("API_TOKEN", "", environ=environ),
            environment_label=env_text("ENVIRONMENT_LABEL", "", environ=environ) or "live",
            ui_mock_providers=mock_providers,
            router_telemetry_path=env_text("ROUTER_TELEMETRY_PATH", "", environ=environ),
            providers_config=env_text("PROVIDERS_CONFIG", "", environ=environ),
            model_registry_path=env_text("MODEL_REGISTRY_PATH", "", environ=environ),
            decision_log_path=env_text("DECISION_LOG_PATH", "", environ=environ),
            decision_db_path=env_text("DECISION_DB_PATH", "", environ=environ),
            mqtt_broker_host=(
                env_text("MQTT_BROKER_HOST", "127.0.0.1", environ=environ)
                or "127.0.0.1"
            ),
            mqtt_broker_port=broker_port,
            actuation_serial_port=env_text("ACTUATION_SERIAL_PORT", "", environ=environ),
            actuation_transport=env_text("ACTUATION_TRANSPORT", "", environ=environ),
        )


__all__ = ["ApplicationSettings", "PROJECT_ROOT"]

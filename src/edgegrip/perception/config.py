"""Configuration for the M1 perception (tool detection) module.

All environment access is centralised here so the rest of the code never reads
``os.environ`` directly. Secrets stay in the environment and are excluded from
logs, responses and error messages.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent

load_dotenv(PROJECT_ROOT / ".env")

SUPPORTED_OBJECTS: tuple[str, ...] = (
    "screwdriver",
    "wrench",
    "hammer",
    "pliers",
    "spanner",
    "drill",
    "scissors",
    "adjustable wrench",
)

DEFAULT_MODEL_ID = "IDEA-Research/grounding-dino-base"
DEFAULT_DETECTION_THRESHOLD = 0.30
DEFAULT_TEXT_THRESHOLD = 0.25


class ConfigurationError(RuntimeError):
    """Raised when required configuration is missing or invalid."""


@dataclass(frozen=True)
class PerceptionConfig:
    """Resolved settings for the perception service."""

    model_id: str
    detection_threshold: float
    text_threshold: float
    device: str
    camera_index: int
    camera_enabled: bool
    max_upload_bytes: int
    min_image_dimension: int
    max_image_dimension: int
    max_prompts: int
    max_prompt_length: int
    annotated_output_dir: Path
    allowed_prompts: tuple[str, ...]
    default_prompts: tuple[str, ...]

    @property
    def redacted(self) -> dict[str, object]:
        return {
            "model_id": self.model_id,
            "detection_threshold": self.detection_threshold,
            "text_threshold": self.text_threshold,
            "device": self.device,
            "camera_index": self.camera_index,
            "camera_enabled": self.camera_enabled,
            "max_upload_bytes": self.max_upload_bytes,
            "min_image_dimension": self.min_image_dimension,
            "max_image_dimension": self.max_image_dimension,
            "allowed_prompts": list(self.allowed_prompts),
        }


def _text(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _float(name: str, default: float, *, minimum: float = 0.0, maximum: float = 1.0) -> float:
    raw = _text(name)
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be a number, got {raw!r}") from exc
    if value < minimum or value > maximum:
        raise ConfigurationError(
            f"{name} must be between {minimum} and {maximum}, got {value}"
        )
    return value


def _int(name: str, default: int, *, minimum: int = 0) -> int:
    raw = _text(name)
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be an integer, got {raw!r}") from exc
    if value < minimum:
        raise ConfigurationError(f"{name} must be at least {minimum}, got {value}")
    return value


def _boolean(name: str, default: bool) -> bool:
    raw = _text(name).lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise ConfigurationError(f"{name} must be a boolean, got {raw!r}")


def _path(name: str, default: Path) -> Path:
    raw = _text(name)
    if not raw:
        return default
    candidate = Path(raw).expanduser()
    return candidate if candidate.is_absolute() else PROJECT_ROOT / candidate


def _csv_tuple(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = _text(name)
    if not raw:
        return default
    items = tuple(item.strip().lower() for item in raw.split(",") if item.strip())
    return items if items else default


def load_config() -> PerceptionConfig:
    """Read, validate and return the perception configuration."""

    model_id = _text("MODEL_ID") or DEFAULT_MODEL_ID
    device = (_text("DEVICE") or "auto").lower()
    if device not in {"auto", "cpu", "cuda"}:
        raise ConfigurationError(f"DEVICE must be auto, cpu or cuda, got {device!r}")

    allowed = _csv_tuple("ALLOWED_PROMPTS", SUPPORTED_OBJECTS)
    default_prompts = _csv_tuple("DEFAULT_PROMPTS", ("screwdriver",))

    # Ensure defaults are a subset of the allowed list when an explicit list is
    # configured. An empty allowed list falls back to the built-in objects.
    if not allowed:
        allowed = SUPPORTED_OBJECTS
    default_prompts = tuple(p for p in default_prompts if p in allowed) or (allowed[0],)

    max_upload_mb = _float("MAX_UPLOAD_MB", 10.0, minimum=0.1, maximum=100.0)

    return PerceptionConfig(
        model_id=model_id,
        detection_threshold=_float(
            "DETECTION_THRESHOLD", DEFAULT_DETECTION_THRESHOLD, minimum=0.0, maximum=1.0
        ),
        text_threshold=_float(
            "TEXT_THRESHOLD", DEFAULT_TEXT_THRESHOLD, minimum=0.0, maximum=1.0
        ),
        device=device,
        camera_index=_int("CAMERA_INDEX", 0, minimum=0),
        camera_enabled=_boolean("CAMERA_ENABLED", False),
        max_upload_bytes=int(max_upload_mb * 1024 * 1024),
        min_image_dimension=_int("MIN_IMAGE_DIMENSION", 16, minimum=1),
        max_image_dimension=_int("MAX_IMAGE_DIMENSION", 4096, minimum=64),
        max_prompts=_int("MAX_PROMPTS", 16, minimum=1),
        max_prompt_length=_int("MAX_PROMPT_LENGTH", 64, minimum=4),
        annotated_output_dir=_path("ANNOTATED_OUTPUT_DIR", PROJECT_ROOT / "outputs" / "annotated"),
        allowed_prompts=allowed,
        default_prompts=default_prompts,
    )

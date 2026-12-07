"""Configuration for the Mirage vision-intelligence integration.

All environment access for this feature is centralised here, following the
M1 perception module. Mirage is opt-in: ``MIRAGE_ENABLED=false`` (the default)
leaves the rest of EdgeGrip unchanged.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent

load_dotenv(PROJECT_ROOT / ".env")

DEFAULT_MODEL = "mirage"
DEFAULT_CONFIDENCE_THRESHOLD = 0.50
DEFAULT_MAX_OBJECTS = 32
DEFAULT_MAX_TEXT_LINES = 32
SUPPORTED_BACKENDS = ("mirage", "grounding_dino")
SUPPORTED_MASK_FORMATS = ("polygons", "bitmap", "outline", "components")
SUPPORTED_LANGUAGES = ("en", "de", "fr", "es", "it", "nl", "pl")


class ConfigurationError(RuntimeError):
    """Raised when a Mirage setting is present but invalid."""


@dataclass(frozen=True)
class VisionConfig:
    """Resolved settings for the vision-intelligence service."""

    enabled: bool
    backend: str
    model: str
    weights_path: Path | None
    confidence_threshold: float
    max_objects: int
    max_text_lines: int
    mask_format: str
    language: str | None
    include_segmentation: bool
    max_upload_bytes: int
    min_image_dimension: int
    max_image_dimension: int

    @property
    def redacted(self) -> dict[str, object]:
        return {
            "enabled": self.enabled,
            "backend": self.backend,
            "model": self.model,
            "weights_configured": self.weights_path is not None,
            "confidence_threshold": self.confidence_threshold,
            "max_objects": self.max_objects,
            "max_text_lines": self.max_text_lines,
            "mask_format": self.mask_format,
            "language": self.language,
            "include_segmentation": self.include_segmentation,
            "max_upload_bytes": self.max_upload_bytes,
            "min_image_dimension": self.min_image_dimension,
            "max_image_dimension": self.max_image_dimension,
        }


def _text(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _float(name: str, default: float, *, minimum: float, maximum: float) -> float:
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


def _int(name: str, default: int, *, minimum: int, maximum: int) -> int:
    raw = _text(name)
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be an integer, got {raw!r}") from exc
    if value < minimum or value > maximum:
        raise ConfigurationError(
            f"{name} must be between {minimum} and {maximum}, got {value}"
        )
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


def _path(name: str) -> Path | None:
    raw = _text(name)
    if not raw:
        return None
    candidate = Path(raw).expanduser()
    return candidate if candidate.is_absolute() else PROJECT_ROOT / candidate


def _choice(name: str, default: str, allowed: tuple[str, ...]) -> str:
    raw = _text(name).lower() or default
    if raw not in allowed:
        raise ConfigurationError(
            f"{name} must be one of {', '.join(allowed)}; got {raw!r}"
        )
    return raw


def load_config() -> VisionConfig:
    """Read, validate and return the vision configuration."""

    backend = _choice("PERCEPTION_BACKEND", "mirage", SUPPORTED_BACKENDS)
    mask_format = _choice("MIRAGE_MASK_FORMAT", "polygons", SUPPORTED_MASK_FORMATS)
    language = _text("MIRAGE_LANGUAGE").lower() or None
    if language is not None and language not in SUPPORTED_LANGUAGES:
        raise ConfigurationError(
            "MIRAGE_LANGUAGE must be one of " + ", ".join(SUPPORTED_LANGUAGES)
        )

    weights = _path("MIRAGE_WEIGHTS_PATH")
    if weights is not None and not weights.is_file():
        # Do not fail at import/startup: the status endpoint reports the reason
        # and a request returns a clear error instead of crashing the console.
        pass

    max_upload_mb = _float(
        "MIRAGE_MAX_UPLOAD_MB", 10.0, minimum=0.1, maximum=100.0
    )

    return VisionConfig(
        enabled=_boolean("MIRAGE_ENABLED", False),
        backend=backend,
        model=_text("MIRAGE_MODEL") or DEFAULT_MODEL,
        weights_path=weights,
        confidence_threshold=_float(
            "MIRAGE_CONFIDENCE_THRESHOLD",
            DEFAULT_CONFIDENCE_THRESHOLD,
            minimum=0.0,
            maximum=1.0,
        ),
        max_objects=_int(
            "MIRAGE_MAX_OBJECTS", DEFAULT_MAX_OBJECTS, minimum=1, maximum=200
        ),
        max_text_lines=_int(
            "MIRAGE_MAX_TEXT_LINES", DEFAULT_MAX_TEXT_LINES, minimum=1, maximum=200
        ),
        mask_format=mask_format,
        language=language,
        include_segmentation=_boolean("MIRAGE_SEGMENTATION", True),
        max_upload_bytes=int(max_upload_mb * 1024 * 1024),
        min_image_dimension=_int("MIRAGE_MIN_IMAGE_DIMENSION", 16, minimum=1, maximum=4096),
        max_image_dimension=_int(
            "MIRAGE_MAX_IMAGE_DIMENSION", 4096, minimum=64, maximum=16384
        ),
    )


BackendName = Literal["mirage", "grounding_dino"]

"""Shared vision service construction for the console and CLI."""

from __future__ import annotations

from typing import Any, Optional

from .analyzer import VisionAnalyzer
from .backends import ModelUnavailableError
from .config import ConfigurationError, load_config


class UnavailableVision:
    """Stand-in used when the environment contains an invalid MIRAGE setting."""

    def __init__(self, message: str) -> None:
        self.error = message
        self.config = None

    def status(self) -> dict[str, Any]:
        return {
            "enabled": False,
            "backend": "unavailable",
            "model": "mirage",
            "device": "none",
            "loaded": False,
            "load_time_ms": None,
            "error": self.error,
            "confidence_threshold": 0.0,
            "backends": ["mirage", "grounding_dino"],
            "note": "Fix the MIRAGE_* settings and reload the console.",
        }

    def analyze(self, *args: Any, **kwargs: Any) -> Any:
        raise ModelUnavailableError(self.error)


def build_analyzer() -> VisionAnalyzer | UnavailableVision:
    """Build an analyzer without loading the model.

    A bad configuration must not stop the console from serving its existing
    screens, so the error is reported through ``/api/vision/status`` instead.
    """

    try:
        return VisionAnalyzer(load_config())
    except ConfigurationError as exc:
        return UnavailableVision(f"Vision configuration is invalid: {exc}")


def status_payload(analyzer: Optional[Any] = None) -> dict[str, Any]:
    return (analyzer or build_analyzer()).status()

"""M1 perception: real-time-capable industrial tool detection.

This package adds Hugging Face Grounding DINO based tool detection to EdgeGrip.
It is intentionally modular and does not modify the Phase 1-4 pipeline.
"""

from __future__ import annotations

from .config import PerceptionConfig, load_config
from .detector import (
    Detection,
    DetectionResult,
    GroundingDinoDetector,
    normalize_prompts,
)
from .schemas import Box, DetectionResponse, HealthResponse

__all__ = [
    "PerceptionConfig",
    "load_config",
    "Detection",
    "DetectionResult",
    "GroundingDinoDetector",
    "normalize_prompts",
    "Box",
    "DetectionResponse",
    "HealthResponse",
]

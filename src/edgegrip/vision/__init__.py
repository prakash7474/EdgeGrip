"""Mirage on-device vision intelligence for EdgeGrip.

The package is additive: it never changes the Phase 1-10 pipeline, and its
output is perception data only. Any robot action still goes through the
existing decision gate and actuation safety mechanisms.
"""

from __future__ import annotations

from .analyzer import VisionAnalyzer, process_memory_mb
from .backends import (
    BackendResult,
    GroundingDinoBackend,
    InferenceError,
    MirageBackend,
    ModelUnavailableError,
    build_backend,
)
from .config import ConfigurationError, VisionConfig, load_config
from .schemas import (
    VisionImage,
    VisionModelInfo,
    VisionObject,
    VisionRelationship,
    VisionResponse,
    VisionSegmentation,
    VisionStatusResponse,
    VisionText,
)
from .service import UnavailableVision, build_analyzer

__all__ = [
    "VisionAnalyzer",
    "process_memory_mb",
    "BackendResult",
    "MirageBackend",
    "GroundingDinoBackend",
    "ModelUnavailableError",
    "InferenceError",
    "build_backend",
    "VisionConfig",
    "ConfigurationError",
    "load_config",
    "VisionResponse",
    "VisionStatusResponse",
    "VisionObject",
    "VisionText",
    "VisionRelationship",
    "VisionSegmentation",
    "VisionImage",
    "VisionModelInfo",
    "UnavailableVision",
    "build_analyzer",
]

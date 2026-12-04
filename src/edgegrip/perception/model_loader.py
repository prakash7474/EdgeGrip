"""Lazy, singleton loader for the Grounding DINO model."""

from __future__ import annotations

import threading
import time
from typing import Any, Optional

from .config import PerceptionConfig


class ModelLoadError(RuntimeError):
    """Raised when the model cannot be loaded."""


class GroundingDinoModelLoader:
    """Load the Transformers model once and reuse it for every request."""

    def __init__(self, config: PerceptionConfig) -> None:
        self.config = config
        self._lock = threading.Lock()
        self._model: Any = None
        self._processor: Any = None
        self._device: Optional[str] = None
        self._load_time_ms: Optional[float] = None
        self._loaded = False

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    @property
    def device(self) -> str:
        if self._device is None:
            return self._resolve_device()
        return self._device

    @property
    def load_time_ms(self) -> Optional[float]:
        return self._load_time_ms

    def _resolve_device(self) -> str:
        requested = self.config.device
        if requested != "auto":
            return requested
        try:
            import torch

            return "cuda" if torch.cuda.is_available() else "cpu"
        except Exception:
            return "cpu"

    def load(self) -> None:
        """Load the model and processor if they are not already loaded."""

        with self._lock:
            if self._loaded:
                return
            device = self._resolve_device()
            start = time.perf_counter()
            try:
                import torch
                from transformers import AutoModelForZeroShotObjectDetection, AutoProcessor
            except Exception as exc:  # pragma: no cover - environment dependent
                raise ModelLoadError(
                    "torch/transformers are not available in this environment"
                ) from exc

            try:
                processor = AutoProcessor.from_pretrained(self.config.model_id)
                model = AutoModelForZeroShotObjectDetection.from_pretrained(self.config.model_id)
                model = model.to(device)
                model.eval()
            except Exception as exc:
                raise ModelLoadError(f"failed to load model {self.config.model_id!r}: {exc}") from exc

            self._processor = processor
            self._model = model
            self._device = device
            self._load_time_ms = round((time.perf_counter() - start) * 1000.0, 3)
            self._loaded = True

    def ensure_loaded(self) -> None:
        if not self._loaded:
            self.load()

    @property
    def model(self) -> Any:
        self.ensure_loaded()
        return self._model

    @property
    def processor(self) -> Any:
        self.ensure_loaded()
        return self._processor

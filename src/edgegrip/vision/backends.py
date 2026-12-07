"""Local inference backends for vision intelligence.

Mirage is the primary provider. The existing Grounding DINO detector remains
available as a second, selectable provider so the original detection capability
is preserved and never replaced.

Both backends return Mirage's record shape. Mirage already uses the 0-1000
coordinate scale; the Grounding DINO adapter converts its pixel boxes to the
same scale so one normaliser can handle both.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from PIL import Image

from .config import VisionConfig


class ModelUnavailableError(RuntimeError):
    """The backend package or its weights could not be loaded."""


class InferenceError(RuntimeError):
    """The model loaded but a request failed."""


@dataclass
class BackendResult:
    record: dict[str, Any]
    model_id: str
    device: str
    inference_ms: float
    detail: dict[str, Any] = field(default_factory=dict)


class MirageBackend:
    """Load Mirage once and reuse it for every request.

    ``cactus.Mirage`` downloads the engine and ``mirage.cact`` on first use and
    caches them under ``~/.cache/cactus``; the instance is reused so subsequent
    requests only run inference. No cloud API key is involved.
    """

    name = "mirage"

    def __init__(self, config: VisionConfig, model: Any = None) -> None:
        self.config = config
        self._model = model
        self._lock = threading.Lock()
        self._inference_lock = threading.Lock()
        self._loaded = model is not None
        self._load_time_ms: Optional[float] = None
        self._last_error: Optional[str] = None

    @property
    def model_id(self) -> str:
        return self.config.model

    @property
    def device(self) -> str:
        # Mirage runs through the Cactus CPU engine. CUDA is not used.
        return "cpu"

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    @property
    def load_time_ms(self) -> Optional[float]:
        return self._load_time_ms

    @property
    def last_error(self) -> Optional[str]:
        return self._last_error

    def load(self) -> Any:
        """Import the SDK and construct the model if it is not loaded yet."""

        with self._lock:
            if self._loaded:
                return self._model
            start = time.perf_counter()
            try:
                import cactus  # noqa: PLC0415 - lazy, optional dependency
            except Exception as exc:  # pragma: no cover - environment dependent
                self._last_error = (
                    "cactus-compute is not importable. Install it with "
                    f"`pip install -U cactus-compute`. ({type(exc).__name__}: {exc})"
                )
                raise ModelUnavailableError(self._last_error) from exc

            try:
                if self.config.weights_path is not None:
                    if not self.config.weights_path.is_file():
                        raise FileNotFoundError(
                            f"MIRAGE_WEIGHTS_PATH does not exist: {self.config.weights_path}"
                        )
                    self._model = cactus.Mirage(weights=str(self.config.weights_path))
                else:
                    self._model = cactus.Mirage()
            except Exception as exc:  # pragma: no cover - environment dependent
                self._last_error = (
                    "Mirage model initialization failed. The Cactus engine or "
                    "mirage.cact could not be loaded; check network access to the "
                    "Hugging Face cache and any application-control policy blocking "
                    f"the engine binary. ({type(exc).__name__}: {exc})"
                )
                raise ModelUnavailableError(self._last_error) from exc
            self._load_time_ms = round((time.perf_counter() - start) * 1000.0, 3)
            self._loaded = True
            self._last_error = None
            return self._model

    def _settings(self) -> dict[str, Any]:
        fields = ["bbox", "score", "description", "position"]
        if self.config.include_segmentation:
            fields.append("mask")
        settings: dict[str, Any] = {
            "sections": ["scene", "objects", "text", "relations", "reasoning"],
            "fields": fields,
            "conf": self.config.confidence_threshold,
            "max_objects": self.config.max_objects,
            "max_text_lines": self.config.max_text_lines,
        }
        if self.config.include_segmentation:
            settings["mask_format"] = self.config.mask_format
        if self.config.language:
            settings["language"] = self.config.language
        return settings

    def describe(self, image: Image.Image) -> BackendResult:
        if not isinstance(image, Image.Image):
            raise InferenceError("image must be a PIL.Image.Image")
        model = self.load()
        start = time.perf_counter()
        try:
            prepared = image if image.mode == "RGB" else image.convert("RGB")
            with self._inference_lock:
                record = model.describe(prepared, **self._settings())
        except Exception as exc:
            raise InferenceError(f"Mirage inference failed: {exc}") from exc
        inference_ms = round((time.perf_counter() - start) * 1000.0, 3)
        if not isinstance(record, dict):
            raise InferenceError("Mirage returned a non-object result")
        return BackendResult(
            record=record,
            model_id=self.model_id,
            device=self.device,
            inference_ms=inference_ms,
            detail={
                "model_loaded": self.is_loaded,
                "load_time_ms": self._load_time_ms,
                "backend": "mirage",
            },
        )

    def status(self) -> dict[str, Any]:
        return {
            "backend": "mirage",
            "model": self.model_id,
            "device": self.device,
            "loaded": self.is_loaded,
            "load_time_ms": self._load_time_ms,
            "error": self._last_error,
        }


class GroundingDinoBackend:
    """Existing M1 detector exposed as an alternative perception provider."""

    name = "grounding_dino"

    def __init__(self, config: VisionConfig, detector: Any = None) -> None:
        self.config = config
        self._detector = detector
        self._lock = threading.Lock()

    @property
    def model_id(self) -> str:
        return "grounding_dino"

    @property
    def device(self) -> str:
        if self._detector is not None:
            loader = getattr(self._detector, "loader", None)
            return str(getattr(loader, "device", "unknown"))
        return "unknown"

    @property
    def is_loaded(self) -> bool:
        loader = getattr(self._detector, "loader", None)
        return bool(getattr(loader, "is_loaded", self._detector is not None))

    @property
    def load_time_ms(self) -> Optional[float]:
        loader = getattr(self._detector, "loader", None)
        return getattr(loader, "load_time_ms", None)

    @property
    def last_error(self) -> Optional[str]:
        return None

    def _build_detector(self) -> Any:
        with self._lock:
            if self._detector is None:
                from edgegrip.perception.config import load_config as load_perception_config
                from edgegrip.perception.detector import GroundingDinoDetector
                from edgegrip.perception.model_loader import GroundingDinoModelLoader

                perception_config = load_perception_config()
                self._detector = GroundingDinoDetector(
                    perception_config, GroundingDinoModelLoader(perception_config)
                )
            return self._detector

    def describe(self, image: Image.Image) -> BackendResult:
        detector = self._build_detector()
        start = time.perf_counter()
        try:
            result = detector.detect(image)
        except Exception as exc:
            raise InferenceError(f"Grounding DINO inference failed: {exc}") from exc
        inference_ms = round((time.perf_counter() - start) * 1000.0, 3)
        width, height = image.size
        objects = []
        for index, detection in enumerate(result.detections, start=1):
            box = detection.box
            objects.append(
                {
                    "id": index,
                    "name": detection.label,
                    "score": detection.score,
                    "bbox": [
                        box.x1 / width * 1000.0,
                        box.y1 / height * 1000.0,
                        box.x2 / width * 1000.0,
                        box.y2 / height * 1000.0,
                    ],
                }
            )
        return BackendResult(
            record={"objects": objects},
            model_id=getattr(result, "model_id", self.model_id),
            device=getattr(result, "device", self.device),
            inference_ms=inference_ms,
            detail={"backend": "grounding_dino", "device": getattr(result, "device", None)},
        )

    def status(self) -> dict[str, Any]:
        return {
            "backend": "grounding_dino",
            "model": self.model_id,
            "device": self.device,
            "loaded": self.is_loaded,
            "load_time_ms": self.load_time_ms,
            "error": None,
        }


def build_backend(config: VisionConfig, name: Optional[str] = None) -> Any:
    """Return the backend for a name, validating the choice."""

    resolved = (name or config.backend).strip().lower()
    if resolved == "mirage":
        return MirageBackend(config)
    if resolved == "grounding_dino":
        return GroundingDinoBackend(config)
    raise ValueError("backend must be mirage or grounding_dino")

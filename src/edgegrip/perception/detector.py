"""Grounding DINO based tool detector."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, List, Optional, Sequence

from PIL import Image

from .config import PerceptionConfig
from .model_loader import GroundingDinoModelLoader
from .prompts import normalize_prompts
from .schemas import Box, Detection


class DetectionError(RuntimeError):
    """Raised when detection cannot be completed."""


@dataclass
class DetectionResult:
    task_id: str
    status: str
    image_width: int
    image_height: int
    detections: List[Detection]
    model_id: str
    device: str
    inference_ms: float
    error: Optional[str] = None


class GroundingDinoDetector:
    """Run Grounding DINO over a PIL image and return structured detections."""

    def __init__(
        self,
        config: PerceptionConfig,
        loader: Optional[GroundingDinoModelLoader] = None,
    ) -> None:
        self.config = config
        self.loader = loader or GroundingDinoModelLoader(config)
        self._inference_lock = threading.Lock()

    def detect(
        self,
        image: Image.Image,
        *,
        prompts: Optional[Sequence[str]] = None,
        box_threshold: Optional[float] = None,
        text_threshold: Optional[float] = None,
        task_id: Optional[str] = None,
    ) -> DetectionResult:
        if not isinstance(image, Image.Image):
            raise DetectionError("image must be a PIL.Image.Image")
        image = image.convert("RGB")
        width, height = image.size
        if width < self.config.min_image_dimension or height < self.config.min_image_dimension:
            raise DetectionError("image is too small")
        if width > self.config.max_image_dimension or height > self.config.max_image_dimension:
            raise DetectionError("image is too large")

        resolved_prompts = normalize_prompts(
            prompts if prompts is not None else list(self.config.default_prompts),
            max_prompts=self.config.max_prompts,
            max_length=self.config.max_prompt_length,
        )
        if not resolved_prompts:
            resolved_prompts = list(self.config.default_prompts)
        # Validate against the configured allow-list when one is provided.
        allowed = {p.lower() for p in self.config.allowed_prompts}
        invalid = [p for p in resolved_prompts if p.lower() not in allowed]
        if invalid:
            raise DetectionError(f"prompts are not allowed: {invalid}")

        bt = self.config.detection_threshold if box_threshold is None else float(box_threshold)
        tt = self.config.text_threshold if text_threshold is None else float(text_threshold)
        if not (0.0 <= bt <= 1.0) or not (0.0 <= tt <= 1.0):
            raise DetectionError("thresholds must be between 0 and 1")

        resolved_task_id = task_id or f"task-{int(time.time() * 1000)}"

        self.loader.ensure_loaded()
        start = time.perf_counter()
        try:
            with self._inference_lock:
                import torch

                processor = self.loader.processor
                model = self.loader.model
                device = self.loader.device

                inputs = processor(images=image, text=[resolved_prompts], return_tensors="pt")
                if hasattr(inputs, "to"):
                    inputs = inputs.to(device)
                with torch.inference_mode():
                    outputs = model(**inputs)
                results = processor.post_process_grounded_object_detection(
                    outputs,
                    threshold=bt,
                    text_threshold=tt,
                    target_sizes=[(height, width)],
                )
        except Exception as exc:
            raise DetectionError(f"inference failed: {exc}") from exc

        inference_ms = round((time.perf_counter() - start) * 1000.0, 3)

        detections: List[Detection] = []
        result = results[0] if isinstance(results, (list, tuple)) and results else results
        boxes = result.get("boxes", []) if isinstance(result, dict) else []
        scores = result.get("scores", []) if isinstance(result, dict) else []
        labels = result.get("text_labels", []) if isinstance(result, dict) else []

        for box, score, label in zip(boxes, scores, labels):
            try:
                x1, y1, x2, y2 = [float(v) for v in box]
            except Exception:
                continue
            x1 = max(0.0, min(float(width - 1), x1))
            y1 = max(0.0, min(float(height - 1), y1))
            x2 = max(0.0, min(float(width), x2))
            y2 = max(0.0, min(float(height), y2))
            if x2 <= x1 or y2 <= y1:
                continue
            clean_label = str(label).strip().lower()
            # Map "a screwdriver" style labels back to the configured prompt.
            for article in ("a ", "an ", "the "):
                if clean_label.startswith(article):
                    clean_label = clean_label[len(article):].strip()
            try:
                score_value = float(score)
            except (TypeError, ValueError):
                score_value = 0.0
            detections.append(
                Detection(
                    label=clean_label,
                    score=round(score_value, 6),
                    box=Box(x1=int(round(x1)), y1=int(round(y1)), x2=int(round(x2)), y2=int(round(y2))),
                )
            )

        return DetectionResult(
            task_id=resolved_task_id,
            status="success",
            image_width=width,
            image_height=height,
            detections=detections,
            model_id=self.config.model_id,
            device=self.loader.device,
            inference_ms=inference_ms,
        )

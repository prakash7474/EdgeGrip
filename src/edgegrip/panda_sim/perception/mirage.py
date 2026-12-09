"""Mirage vision integration and RGB-D object localisation.

Mirage (EdgeGrip's existing vision service) understands the image and returns
labels and pixel boxes. Depth comes from the PyBullet depth sensor and is fused
with those boxes; this module never pretends that a 2-D box contains depth.

When Mirage is disabled or its model is not available, an explicitly labelled
colour-class detector can analyse the same RGB frame. It is calibrated for the
demo scene palette and is not a general object detector.
"""

from __future__ import annotations

import math
import os
import time
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from PIL import Image

from ..config import PandaSimConfig
from ..errors import PerceptionUnavailable
from ..simulation.camera import CameraFrame
from .depth import estimate_surface, segmentation_body_at


@dataclass
class Detection:
    label: str
    confidence: float
    box: tuple[int, int, int, int]
    source: str
    attributes: dict[str, Any] = field(default_factory=dict)

    @property
    def center(self) -> tuple[float, float]:
        x1, y1, x2, y2 = self.box
        return (x1 + x2) / 2.0, (y1 + y2) / 2.0

    @property
    def width(self) -> int:
        return self.box[2] - self.box[0]

    @property
    def height(self) -> int:
        return self.box[3] - self.box[1]


@dataclass
class Observation:
    object_id: str
    label: str
    confidence: float
    box: tuple[int, int, int, int]
    pixel_center: tuple[float, float]
    depth_m: float
    camera_position: tuple[float, float, float]
    world_position: tuple[float, float, float]
    uncertainty_m: float
    valid: bool
    reasons: list[str] = field(default_factory=list)
    body_id: int = -1
    estimated_width_m: float = 0.04
    extent_m: tuple[float, float, float] = (0.0, 0.0, 0.0)
    depth_detail: dict[str, Any] | None = None
    source: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "object_id": self.object_id,
            "label": self.label,
            "confidence": round(self.confidence, 4),
            "bounding_box": {"x1": self.box[0], "y1": self.box[1], "x2": self.box[2], "y2": self.box[3]},
            "pixel_center": {"x": round(self.pixel_center[0], 2), "y": round(self.pixel_center[1], 2)},
            "depth_m": round(self.depth_m, 5),
            "camera_position": [round(value, 5) for value in self.camera_position],
            "world_position": {
                "x": round(self.world_position[0], 5),
                "y": round(self.world_position[1], 5),
                "z": round(self.world_position[2], 5),
            },
            "uncertainty_m": round(self.uncertainty_m, 5),
            "estimated_width_m": round(self.estimated_width_m, 5),
            "extent_m": [round(value, 5) for value in self.extent_m],
            "valid": self.valid,
            "reasons": list(self.reasons),
            "segmentation_body_id": self.body_id,
            "depth": self.depth_detail,
            "source": self.source,
        }


@dataclass
class PerceptionResult:
    observations: list[Observation]
    backend: str
    frame: CameraFrame
    inference_ms: float
    total_ms: float
    warnings: list[str] = field(default_factory=list)
    scene_summary: str = ""
    selected: Observation | None = None
    selection_reason: str = ""

    @property
    def valid_observations(self) -> list[Observation]:
        return [item for item in self.observations if item.valid]

    def to_dict(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "frame": self.frame.to_dict(),
            "inference_ms": round(self.inference_ms, 3),
            "total_ms": round(self.total_ms, 3),
            "scene_summary": self.scene_summary,
            "warnings": list(self.warnings),
            "observations": [item.to_dict() for item in self.observations],
            "selected": self.selected.to_dict() if self.selected else None,
            "selection_reason": self.selection_reason,
        }


class MirageDetector:
    """Adapter over ``edgegrip.vision``; no model is loaded at import time."""

    name = "mirage"

    def __init__(self) -> None:
        self._analyzer = None
        self._error = ""

    @staticmethod
    def enabled() -> bool:
        return os.getenv("MIRAGE_ENABLED", "").strip().lower() in {"1", "true", "yes", "on"}

    def available(self) -> bool:
        if not self.enabled():
            return False
        try:
            from edgegrip.vision.service import build_analyzer

            self._analyzer = build_analyzer()
            return not isinstance(getattr(self._analyzer, "error", None), str)
        except Exception:
            return False

    def status(self) -> dict[str, Any]:
        return {
            "backend": "mirage",
            "enabled": self.enabled(),
            "loaded": self._analyzer is not None,
            "note": "Mirage supplies labels and 2-D boxes; depth comes from the RGB-D camera.",
        }

    def detect(self, rgb: np.ndarray) -> list[Detection]:
        if self._analyzer is None:
            if not self.available():
                raise PerceptionUnavailable(
                    "Mirage is not enabled or not installed (set MIRAGE_ENABLED=true)"
                )
        image = Image.fromarray(rgb.astype(np.uint8))
        response = self._analyzer.analyze(image)
        detections: list[Detection] = []
        for index, obj in enumerate(getattr(response, "objects", []) or []):
            bbox = getattr(obj, "bbox", None)
            if bbox is None:
                continue
            box = (
                int(bbox.x1),
                int(bbox.y1),
                int(bbox.x2),
                int(bbox.y2),
            )
            if box[2] <= box[0] or box[3] <= box[1]:
                continue
            detections.append(
                Detection(
                    label=str(getattr(obj, "label", "object")),
                    confidence=float(getattr(obj, "confidence", 0.0) or 0.0),
                    box=box,
                    source="mirage",
                    attributes={"object_id": f"mirage_{index}"},
                )
            )
        return detections


class ColorDetector:
    """Calibrated colour-class detector for the demo workcell palette."""

    name = "color_segmentation"

    # OpenCV HSV has hue in 0..179.
    _CLASSES = (
        ("red cube", ((0, 10), (170, 180)), (110, 255), (60, 255)),
        ("blue cylinder", ((100, 135),), (90, 255), (50, 255)),
        ("yellow box", ((20, 38),), (140, 255), (110, 255)),
    )

    def available(self) -> bool:
        try:
            import cv2  # noqa: F401

            return True
        except Exception:
            return False

    def status(self) -> dict[str, Any]:
        return {
            "backend": self.name,
            "enabled": self.available(),
            "note": (
                "Colour thresholding calibrated for the demo palette. "
                "It is not a general object detector and never supplies depth."
            ),
        }

    def detect(self, rgb: np.ndarray) -> list[Detection]:
        try:
            import cv2
        except Exception as exc:  # pragma: no cover
            raise PerceptionUnavailable(f"OpenCV is required: {exc}") from exc
        hsv = cv2.cvtColor(rgb.astype(np.uint8), cv2.COLOR_RGB2HSV)
        height, width = rgb.shape[:2]
        detections: list[Detection] = []
        for label, hue_ranges, (s_min, s_max), (v_min, v_max) in self._CLASSES:
            mask = np.zeros((height, width), dtype=np.uint8)
            for low, high in hue_ranges:
                mask |= cv2.inRange(
                    hsv,
                    np.array([low, s_min, v_min], dtype=np.uint8),
                    np.array([high, s_max, v_max], dtype=np.uint8),
                )
            kernel = np.ones((5, 5), np.uint8)
            mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
            mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
            count, _, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
            for index in range(1, count):
                x, y, w, h, area = (int(value) for value in stats[index])
                if area < 40 or area > width * height * 0.30:
                    continue
                if w < 6 or h < 6:
                    continue
                # Ignore blobs glued to the frame edge (background clutter).
                if x <= 1 or y <= 1 or x + w >= width - 1 or y + h >= height - 1:
                    continue
                confidence = min(0.98, 0.45 + area / 6000.0)
                detections.append(
                    Detection(
                        label=label,
                        confidence=round(confidence, 4),
                        box=(x, y, x + w, y + h),
                        source="color_segmentation",
                        attributes={"area_px": area, "class_palette": True},
                    )
                )
        detections.sort(key=lambda item: item.confidence, reverse=True)
        return detections


class HybridDetector:
    """Try Mirage, fall back to colour classes, and report the fallback."""

    def __init__(self, primary: MirageDetector, fallback: ColorDetector) -> None:
        self.primary = primary
        self.fallback = fallback
        self.last_warning = ""
        self.last_backend = ""

    def detect(self, rgb: np.ndarray) -> list[Detection]:
        self.last_warning = ""
        try:
            detections = self.primary.detect(rgb)
            if detections:
                self.last_backend = "mirage"
                return detections
            self.last_warning = "Mirage returned no boxes; used colour-class fallback."
        except Exception as exc:
            self.last_warning = f"Mirage unavailable ({exc}); used colour-class fallback."
        self.last_backend = "color_segmentation"
        return self.fallback.detect(rgb)


def build_detector(config: PandaSimConfig):
    mode = config.perception_backend
    mirage = MirageDetector()
    color = ColorDetector()
    if mode == "mirage":
        if not mirage.available():
            raise PerceptionUnavailable("Mirage backend requested but unavailable")
        return mirage
    if mode == "color":
        return color
    if mirage.available():
        return HybridDetector(mirage, color)
    return color


class PerceptionPipeline:
    def __init__(self, camera, config: PandaSimConfig, detector=None) -> None:
        self.camera = camera
        self.config = config
        self.detector = detector or build_detector(config)

    def observe(self, instruction: str | None = None) -> PerceptionResult:
        started = time.perf_counter()
        frame = self.camera.capture_rgbd()
        warnings: list[str] = []
        inference_started = time.perf_counter()
        try:
            detections = self.detector.detect(frame.rgb)
        except PerceptionUnavailable:
            raise
        inference_ms = (time.perf_counter() - inference_started) * 1000.0
        backend = getattr(self.detector, "last_backend", "") or getattr(
            self.detector, "name", "unknown"
        )
        warning = getattr(self.detector, "last_warning", "")
        if warning:
            warnings.append(warning)
        observations: list[Observation] = []
        for index, detection in enumerate(detections):
            if detection.confidence < self.config.perception_confidence_threshold:
                continue
            body_id = segmentation_body_at(frame, detection.box)
            mask = None
            if body_id >= 0:
                mask = frame.segmentation == body_id
            surface = estimate_surface(frame, detection.box, mask=mask)
            reasons: list[str] = []
            if surface is None:
                reasons.append("no valid depth inside the bounding box")
                depth_m = 0.0
                uncertainty = float("inf")
                world = (0.0, 0.0, 0.0)
                extent = (0.0, 0.0, 0.0)
                depth_detail = None
            else:
                depth_m = surface.depth.depth_m
                uncertainty = max(0.002, surface.depth.uncertainty_m)
                world = surface.position
                extent = surface.extent_m
                depth_detail = surface.depth.to_dict()
                depth_detail["surface_spread_m"] = round(surface.uncertainty_m, 5)
                if not surface.depth.reliable:
                    reasons.append(surface.depth.reason or "unreliable depth")
                if uncertainty > 0.02:
                    reasons.append(
                        f"depth uncertainty {uncertainty * 1000:.0f} mm is too large for grasping"
                    )
            camera_position = self._camera_point(frame, detection.center, depth_m)
            width_estimate = max(0.015, min(0.08, min(max(extent[0], 0.0), max(extent[1], 0.0)) or 0.04))
            observation = Observation(
                object_id=f"det_{index + 1}",
                label=detection.label,
                confidence=detection.confidence,
                box=detection.box,
                pixel_center=detection.center,
                depth_m=depth_m,
                camera_position=camera_position,
                world_position=world,
                uncertainty_m=uncertainty,
                valid=not reasons,
                reasons=reasons,
                body_id=body_id,
                estimated_width_m=width_estimate,
                extent_m=extent,
                depth_detail=depth_detail,
                source=detection.source,
            )
            observations.append(observation)
        result = PerceptionResult(
            observations=observations,
            backend=backend,
            frame=frame,
            inference_ms=inference_ms,
            total_ms=(time.perf_counter() - started) * 1000.0,
            warnings=warnings,
            scene_summary=(
                "Detected " + ", ".join(item.label for item in observations)
                if observations
                else "No objects detected in the current frame."
            ),
        )
        if instruction:
            selected, reason = self.select_target(result, instruction)
            result.selected = selected
            result.selection_reason = reason
        return result

    def _camera_point(self, frame: CameraFrame, pixel, depth_m: float):
        if depth_m <= 0:
            return (0.0, 0.0, 0.0)
        from ..simulation.camera import unproject

        point = unproject(
            np.array([[pixel[0], pixel[1]]]),
            np.array([depth_m]),
            frame.intrinsics,
            frame.world_from_camera,
        )[0]
        return tuple(float(value) for value in point)  # type: ignore[return-value]

    def select_target(
        self, result: PerceptionResult, instruction: str
    ) -> tuple[Observation | None, str]:
        text = instruction.lower()
        valid = result.valid_observations
        if not valid:
            return None, "no observation with a reliable 3-D position"
        keywords = ["red", "blue", "yellow", "cube", "cylinder", "box", "object"]
        matches = [
            item
            for item in valid
            if any(word in item.label.lower() for word in keywords if word in text)
        ]
        if not matches:
            matches = valid
            reason = "no label keyword matched; selected the highest-confidence valid object"
        else:
            reason = "selected the best label match"
        selected = max(matches, key=lambda item: item.confidence)
        return selected, f"{reason}: {selected.label} ({selected.confidence:.2f})"

    def status(self) -> dict[str, Any]:
        return {
            "backend": getattr(self.detector, "name", "unknown"),
            "detail": self.detector.status() if hasattr(self.detector, "status") else {},
            "depth_source": "pybullet RGB-D depth buffer",
            "uses_ground_truth_pose_for_grasp": False,
            "segmentation_refines_depth_mask": True,
        }

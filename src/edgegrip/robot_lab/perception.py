"""Perception adapters for the Robot Lab.

Three modes, always distinguishable in the API:

* ``mock``            deterministic fixture detections for offline tests/demo,
* ``grounding_dino``  the existing M1 detector (reused, not reloaded here),
* ``simulator_rgb``   the M1 detector applied to a rendered simulator frame.

Mock detections are derived from the *fixture layout* by projecting its
footprints through the camera calibration. They are labelled as mock and are
never mixed with a real model result. Real modes never read simulator ground
truth; they receive an RGB frame and the table calibration only.
"""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass, field

from .calibration import TableCalibration
from .config import LabConfig, ToolPlacement, default_scene
from .tools import TOOL_CATALOG
from .types import BoundingBox, Detection2D, PerceptionSource, utc_now


class PerceptionUnavailable(RuntimeError):
    """Raised when the selected perception mode cannot run."""


@dataclass
class PerceptionResult:
    detections: list[Detection2D]
    source: PerceptionSource
    inference_ms: float
    image_width: int
    image_height: int
    model_id: str
    device: str
    labels: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    timestamp: str = field(default_factory=utc_now)

    def to_dict(self) -> dict:
        return {
            "source": self.source.value,
            "inference_ms": round(self.inference_ms, 3),
            "image": {"width": self.image_width, "height": self.image_height},
            "model": {"model_id": self.model_id, "device": self.device},
            "labels": dict(self.labels),
            "notes": list(self.notes),
            "timestamp": self.timestamp,
            "detections": [detection.to_dict() for detection in self.detections],
        }


class MockPerceptionAdapter:
    """Fixture-projection detector. Deterministic, offline, clearly labelled."""

    source = PerceptionSource.MOCK
    model_id = "mock-fixture-detector"
    device = "none"

    def __init__(
        self,
        config: LabConfig,
        calibration: TableCalibration,
        *,
        placements: tuple[ToolPlacement, ...] | None = None,
        scripted: list[dict] | None = None,
    ) -> None:
        self.config = config
        self.calibration = calibration
        self.placements = placements or default_scene()
        self.scripted = scripted
        self._random = random.Random(config.mock_seed)
        self.image_width = config.camera.width
        self.image_height = config.camera.height

    def _project_box(self, x: float, y: float, length: float, width: float, yaw: float) -> BoundingBox:
        half_l, half_w = length / 2.0, width / 2.0
        cos, sin = math.cos(yaw), math.sin(yaw)
        local = [(-half_l, -half_w), (half_l, -half_w), (half_l, half_w), (-half_l, half_w)]
        pixels = []
        for dx, dy in local:
            u, v = self.calibration.table_point_to_image(
                x + dx * cos - dy * sin, y + dx * sin + dy * cos,
            )
            pixels.append((u, v))
        xs = [point[0] for point in pixels]
        ys = [point[1] for point in pixels]
        jitter = self.config.mock_perception_jitter_px
        x1 = max(0, int(round(min(xs) + self._random.uniform(-jitter, jitter))))
        y1 = max(0, int(round(min(ys) + self._random.uniform(-jitter, jitter))))
        x2 = min(self.image_width - 1, int(round(max(xs) + self._random.uniform(-jitter, jitter))))
        y2 = min(self.image_height - 1, int(round(max(ys) + self._random.uniform(-jitter, jitter))))
        if x2 <= x1:
            x2 = min(self.image_width - 1, x1 + 2)
        if y2 <= y1:
            y2 = min(self.image_height - 1, y1 + 2)
        return BoundingBox(x1, y1, x2, y2)

    def detect(self, image=None, prompts=None) -> PerceptionResult:
        started = time.perf_counter()
        detections: list[Detection2D] = []
        if self.scripted is not None:
            for index, item in enumerate(self.scripted, start=1):
                box = item["box"]
                if not isinstance(box, BoundingBox):
                    box = BoundingBox(int(box[0]), int(box[1]), int(box[2]), int(box[3]))
                detections.append(
                    Detection2D(
                        object_id=f"det-{index:03d}",
                        label=str(item["label"]).lower(),
                        confidence=float(item.get("confidence", 0.9)),
                        box=box,
                        source=PerceptionSource.MOCK,
                    )
                )
        else:
            for index, placement in enumerate(self.placements, start=1):
                spec = TOOL_CATALOG[placement.name]
                box = self._project_box(
                    placement.x, placement.y, spec.length_m, spec.width_m,
                    math.radians(placement.yaw_deg),
                )
                confidence = round(
                    min(0.96, 0.72 + 0.04 * (index % 6) + self._random.uniform(0.0, 0.05)), 4
                )
                detections.append(
                    Detection2D(
                        object_id=f"det-{index:03d}",
                        label=spec.label,
                        confidence=confidence,
                        box=box,
                        source=PerceptionSource.MOCK,
                    )
                )
        elapsed = (time.perf_counter() - started) * 1000.0
        return PerceptionResult(
            detections=detections,
            source=PerceptionSource.MOCK,
            inference_ms=elapsed,
            image_width=getattr(image, "width", self.image_width),
            image_height=getattr(image, "height", self.image_height),
            model_id=self.model_id,
            device=self.device,
            labels={
                "perception": "MOCK PERCEPTION (fixture projection)",
                "model": "not a real model",
                "ground_truth": "not used for detection",
            },
            notes=[
                "Mock detections come from the fixed fixture layout projected through the "
                "camera calibration; they are not a measurement of a real camera.",
            ],
        )


class GroundingDinoPerception:
    """Reuse the M1 Grounding DINO detector; no second model loader."""

    source = PerceptionSource.GROUNDING_DINO

    def __init__(
        self,
        config: LabConfig,
        *,
        detector=None,
        prompts: str | None = None,
    ) -> None:
        self.config = config
        self._detector = detector
        self.prompts = prompts or config.default_prompts
        self._device = "unknown"
        self._model_id = "IDEA-Research/grounding-dino-base"

    def _build_detector(self):
        if self._detector is not None:
            return self._detector
        try:
            from edgegrip.perception.config import load_config as load_perception_config
            from edgegrip.perception.detector import GroundingDinoDetector
            from edgegrip.perception.model_loader import GroundingDinoModelLoader
        except Exception as exc:  # pragma: no cover - imports require the M1 stack
            raise PerceptionUnavailable(f"the M1 perception package is unavailable: {exc}") from exc
        perception_config = load_perception_config()
        self._model_id = perception_config.model_id
        self._detector = GroundingDinoDetector(
            perception_config, GroundingDinoModelLoader(perception_config)
        )
        return self._detector

    def detect(self, image=None, prompts=None) -> PerceptionResult:
        if image is None:
            raise PerceptionUnavailable(
                "real perception needs an RGB frame; capture one from the simulator camera "
                "or upload an image"
            )
        detector = self._build_detector()
        started = time.perf_counter()
        try:
            result = detector.detect(image, prompts=[prompts or self.prompts])
        except PerceptionUnavailable:
            raise
        except Exception as exc:
            raise PerceptionUnavailable(
                f"Grounding DINO inference failed: {exc}"
            ) from exc
        elapsed = (time.perf_counter() - started) * 1000.0
        detections: list[Detection2D] = []
        for index, detection in enumerate(result.detections, start=1):
            box = BoundingBox(
                detection.box.x1, detection.box.y1, detection.box.x2, detection.box.y2,
            )
            detections.append(
                Detection2D(
                    object_id=f"det-{index:03d}",
                    label=detection.label,
                    confidence=float(detection.score),
                    box=box,
                    source=PerceptionSource.GROUNDING_DINO,
                )
            )
        return PerceptionResult(
            detections=detections,
            source=PerceptionSource.GROUNDING_DINO,
            inference_ms=elapsed,
            image_width=image.width,
            image_height=image.height,
            model_id=result.model_id,
            device=result.device,
            labels={
                "perception": "REAL MODEL (Grounding DINO)",
                "model": result.model_id,
                "ground_truth": "not used for detection",
            },
            notes=[
                "Grounding DINO scores are not calibrated probabilities.",
                "Simulator-rendered images differ visually from real camera images.",
            ],
        )


def build_perception(
    config: LabConfig,
    calibration: TableCalibration,
    *,
    mode: PerceptionSource | None = None,
    detector=None,
    scripted: list[dict] | None = None,
) -> MockPerceptionAdapter | GroundingDinoPerception:
    resolved = mode or config.perception_mode
    if resolved == PerceptionSource.MOCK:
        return MockPerceptionAdapter(config, calibration, scripted=scripted)
    if resolved in {PerceptionSource.GROUNDING_DINO, PerceptionSource.SIMULATOR}:
        return GroundingDinoPerception(config, detector=detector)
    raise PerceptionUnavailable(f"unsupported perception mode {resolved}")

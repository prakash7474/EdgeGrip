"""Optional SAM 2 second-stage segmentation.

Disabled by default. When enabled it is only run for the selected object, and
its failure never blocks the rest of the pipeline. The adapter is deliberately
thin: the M1 detector remains the primary perception source and the grasp
planner falls back to bounding-box geometry when no mask is available.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .config import LabConfig
from .types import BoundingBox


class SegmentationUnavailable(RuntimeError):
    """Raised when SAM 2 is requested but cannot run."""


@dataclass
class MaskGeometry:
    mask_area: int
    centroid: tuple[float, float]
    orientation_rad: float
    extent_px: tuple[float, float]
    quality: float | None = None

    def to_dict(self) -> dict:
        return {
            "mask_area_px": self.mask_area,
            "centroid": {"x": round(self.centroid[0], 2), "y": round(self.centroid[1], 2)},
            "orientation_deg": round(math.degrees(self.orientation_rad), 2),
            "extent_px": {"x": round(self.extent_px[0], 2), "y": round(self.extent_px[1], 2)},
            "quality": self.quality,
        }


def geometry_from_mask(mask) -> MaskGeometry:
    """Compute centroid, principal axis and extent from a binary mask."""

    import numpy as np

    array = np.asarray(mask)
    if array.ndim > 2:
        array = array.squeeze()
    ys, xs = np.nonzero(array > 0)
    if len(xs) == 0:
        raise ValueError("empty segmentation mask")
    centroid = (float(xs.mean()), float(ys.mean()))
    coordinates = np.stack([xs - centroid[0], ys - centroid[1]], axis=1)
    covariance = coordinates.T @ coordinates / max(1, len(xs))
    eigenvalues, eigenvectors = np.linalg.eigh(covariance)
    major = eigenvectors[:, int(np.argmax(eigenvalues))]
    orientation = math.atan2(float(major[1]), float(major[0]))
    extent = (
        float(xs.max() - xs.min() + 1),
        float(ys.max() - ys.min() + 1),
    )
    return MaskGeometry(
        mask_area=len(xs), centroid=centroid, orientation_rad=orientation, extent_px=extent,
    )


class Sam2Segmenter:
    def __init__(self, config: LabConfig, model_id: str = "facebook/sam2.1-hiera-small") -> None:
        self.config = config
        self.model_id = model_id
        self._processor = None
        self._model = None

    def _ensure_loaded(self) -> None:
        if self._model is not None:
            return
        try:
            from transformers import Sam2Model, Sam2Processor  # type: ignore
        except Exception as exc:
            raise SegmentationUnavailable(
                f"SAM 2 requires transformers with Sam2 support: {exc}"
            ) from exc
        try:
            self._processor = Sam2Processor.from_pretrained(self.model_id)
            self._model = Sam2Model.from_pretrained(self.model_id)
        except Exception as exc:
            raise SegmentationUnavailable(
                f"SAM 2 weights are not available locally: {exc}"
            ) from exc

    def segment(self, image, box: BoundingBox) -> MaskGeometry:
        if not self.config.segmentation_enabled:
            raise SegmentationUnavailable("segmentation is disabled (ROBOT_LAB_SEGMENTATION=false)")
        self._ensure_loaded()
        import numpy as np

        inputs = self._processor(
            images=image,
            input_boxes=[[[box.x1, box.y1, box.x2, box.y2]]],
            return_tensors="pt",
        )
        import torch

        with torch.inference_mode():
            outputs = self._model(**inputs, multimask_output=False)
        masks = self._processor.post_process_masks(
            outputs.pred_masks, inputs["original_sizes"], inputs["reshaped_input_sizes"],
        )
        mask = np.asarray(masks[0][0])
        return geometry_from_mask(mask)

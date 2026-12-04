"""Boundary adapter for future EdgeGrip perception → simulation integration.

This module does not run a vision model. It converts a precomputed image point
into planar table coordinates using a calibration homography supplied by the
caller. It intentionally refuses to infer Z from a plain RGB bounding box.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PlanarCalibration:
    """3x3 homography mapping image pixels to table-plane metres."""
    matrix: tuple[tuple[float, float, float], ...]

    def image_point_to_table(self, u: float, v: float) -> tuple[float, float]:
        h = self.matrix
        denominator = h[2][0] * u + h[2][1] * v + h[2][2]
        if abs(denominator) < 1e-10:
            raise ValueError("Calibration maps this image point to infinity")
        x = (h[0][0] * u + h[0][1] * v + h[0][2]) / denominator
        y = (h[1][0] * u + h[1][1] * v + h[1][2]) / denominator
        return float(x), float(y)


def detection_center_to_table(detection: dict, calibration: PlanarCalibration) -> tuple[float, float]:
    """Map a detection's pixel bounding-box centre to the calibrated table plane."""
    try:
        box = detection["box"]
        x1, y1, x2, y2 = (float(box[k]) for k in ("x1", "y1", "x2", "y2"))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Detection must contain box keys x1, y1, x2, y2") from exc
    if x2 <= x1 or y2 <= y1:
        raise ValueError("Detection bounding box must have positive area")
    return calibration.image_point_to_table((x1 + x2) / 2, (y1 + y2) / 2)

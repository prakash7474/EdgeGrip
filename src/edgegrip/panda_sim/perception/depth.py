"""Robust depth sampling and pixel-to-world estimation.

A bounding box alone cannot give a reliable 3-D position. This module filters
invalid depth pixels, samples a robust surface depth, rejects unreliable
estimates and back-projects the valid pixels into world coordinates.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from ..simulation.camera import CameraFrame, unproject


@dataclass
class DepthEstimate:
    depth_m: float
    median_depth_m: float
    std_m: float
    mad_m: float
    valid_ratio: float
    samples: int
    reliable: bool
    reason: str = ""
    uncertainty_m: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "depth_m": round(self.depth_m, 5),
            "median_depth_m": round(self.median_depth_m, 5),
            "std_m": round(self.std_m, 5),
            "mad_m": round(self.mad_m, 5),
            "valid_ratio": round(self.valid_ratio, 4),
            "samples": self.samples,
            "reliable": self.reliable,
            "reason": self.reason,
            "uncertainty_m": round(self.uncertainty_m, 5),
        }


def _box_slice(box, width: int, height: int) -> tuple[slice, slice]:
    x1, y1, x2, y2 = (int(round(float(value))) for value in box)
    x1 = max(0, min(width - 1, x1))
    x2 = max(x1 + 1, min(width, x2))
    y1 = max(0, min(height - 1, y1))
    y2 = max(y1 + 1, min(height, y2))
    return slice(y1, y2), slice(x1, x2)


def robust_depth_estimate(
    depth_m: np.ndarray,
    box,
    *,
    mask: np.ndarray | None = None,
    min_valid_ratio: float = 0.15,
    max_std_m: float = 0.06,
) -> DepthEstimate:
    """Percentile-based depth inside a box with validity gating."""

    height, width = depth_m.shape
    rows, cols = _box_slice(box, width, height)
    region = depth_m[rows, cols]
    if mask is not None:
        region_mask = mask[rows, cols].astype(bool)
    else:
        region_mask = np.ones(region.shape, dtype=bool)
    pixels = region.size
    valid = region[(region > 0.02) & (region < 50.0) & region_mask]
    ratio = float(valid.size / max(1, pixels))
    if valid.size < 12:
        return DepthEstimate(0.0, 0.0, 0.0, 0.0, ratio, int(valid.size), False,
                             "too few valid depth pixels")
    median = float(np.median(valid))
    # Prefer the nearer surface so a background rim inside the box does not
    # dominate; the 30th percentile follows the object's front surface.
    depth = float(np.percentile(valid, 30))
    std = float(np.std(valid))
    mad = float(np.median(np.abs(valid - median)) * 1.4826)
    reliable = True
    reason = ""
    if ratio < min_valid_ratio:
        reliable = False
        reason = f"valid depth ratio {ratio:.2f} below {min_valid_ratio:.2f}"
    elif std > max_std_m and abs(depth - median) > 0.02:
        reliable = False
        reason = f"depth spread {std * 1000:.0f} mm is too large"
    return DepthEstimate(
        depth_m=depth,
        median_depth_m=median,
        std_m=std,
        mad_m=mad,
        valid_ratio=ratio,
        samples=int(valid.size),
        reliable=reliable,
        reason=reason,
        uncertainty_m=max(mad, 0.002),
    )


@dataclass
class SurfaceEstimate:
    position: tuple[float, float, float]
    uncertainty_m: float
    points: int
    depth: DepthEstimate
    extent_m: tuple[float, float, float]

    def to_dict(self) -> dict[str, Any]:
        return {
            "position": [round(value, 5) for value in self.position],
            "uncertainty_m": round(self.uncertainty_m, 5),
            "points": self.points,
            "extent_m": [round(value, 5) for value in self.extent_m],
            "depth": self.depth.to_dict(),
        }


def estimate_surface(
    frame: CameraFrame,
    box,
    *,
    mask: np.ndarray | None = None,
    max_points: int = 4000,
) -> SurfaceEstimate | None:
    """Robust 3-D surface estimate from every valid pixel inside a box."""

    height, width = frame.depth_m.shape
    rows, cols = _box_slice(box, width, height)
    depth_region = frame.depth_m[rows, cols]
    valid_mask = (depth_region > 0.02) & (depth_region < 50.0)
    if mask is not None:
        valid_mask &= mask[rows, cols].astype(bool)
    ys, xs = np.nonzero(valid_mask)
    if ys.size < 12:
        return None
    depths = depth_region[ys, xs].astype(np.float64)
    pixels = np.stack([xs + cols.start, ys + rows.start], axis=1)
    if ys.size > max_points:
        step = max(1, ys.size // max_points)
        pixels = pixels[::step]
        depths = depths[::step]
    world_points = unproject(pixels, depths, frame.intrinsics, frame.world_from_camera)
    finite = np.all(np.isfinite(world_points), axis=1)
    world_points = world_points[finite]
    if world_points.shape[0] < 12:
        return None
    centroid = np.median(world_points, axis=0)
    distances = np.linalg.norm(world_points - centroid, axis=1)
    uncertainty = float(np.percentile(distances, 95))
    extent = np.percentile(world_points, 95, axis=0) - np.percentile(world_points, 5, axis=0)
    return SurfaceEstimate(
        position=tuple(float(value) for value in centroid),  # type: ignore[arg-type]
        uncertainty_m=uncertainty,
        points=int(world_points.shape[0]),
        depth=robust_depth_estimate(frame.depth_m, box, mask=mask),
        extent_m=tuple(float(value) for value in extent),  # type: ignore[arg-type]
    )


def segmentation_body_at(frame: CameraFrame, box) -> int:
    """Majority non-background body id inside a box (simulator-only aid)."""

    height, width = frame.segmentation.shape
    rows, cols = _box_slice(box, width, height)
    ids = frame.segmentation[rows, cols].reshape(-1)
    ids = ids[ids >= 0]
    if ids.size == 0:
        return -1
    values, counts = np.unique(ids, return_counts=True)
    return int(values[int(np.argmax(counts))])

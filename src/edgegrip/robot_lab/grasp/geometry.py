"""Planar object geometry for grasp planning.

Geometry comes from a pixel bounding box mapped through the table homography
(optionally refined by a mask orientation). It is an estimate: a single RGB
view cannot measure thickness, and the major axis of an axis-aligned box is a
coarse orientation estimate. The planner reports uncertainty instead of hiding
it.
"""

from __future__ import annotations

import math

from ..calibration import TableCalibration, project_box
from ..config import LabConfig
from ..tools import ToolSpec, tool_for_label
from ..types import BoundingBox, ObjectGeometry


def normalize_axis(yaw: float) -> float:
    """Fold a direction into [-pi/2, pi/2]; a tool axis has no arrow head."""

    while yaw > math.pi / 2:
        yaw -= math.pi
    while yaw < -math.pi / 2:
        yaw += math.pi
    return yaw


def estimate_geometry(
    box: BoundingBox,
    calibration: TableCalibration,
    *,
    config: LabConfig,
    label: str = "",
    spec: ToolSpec | None = None,
    orientation_hint_rad: float | None = None,
) -> ObjectGeometry:
    footprint = project_box(box, calibration)
    center_x, center_y = calibration.image_point_to_table(*box.center)
    edges = [
        (
            footprint.corners[index],
            footprint.corners[(index + 1) % 4],
        )
        for index in range(4)
    ]
    lengths = [math.dist(start, end) for start, end in edges]
    longest_index = max(range(4), key=lambda index: lengths[index])
    start, end = edges[longest_index]
    estimated_yaw = math.atan2(end[1] - start[1], end[0] - start[0])
    yaw = normalize_axis(
        estimated_yaw if orientation_hint_rad is None else orientation_hint_rad
    )
    resolved_spec = spec or tool_for_label(label)
    measured_length = max(lengths)
    measured_width = min(lengths)
    if resolved_spec is not None:
        # A rotated elongated tool has a much larger axis-aligned box than the
        # tool itself. When the category is known, use its catalog dimensions
        # and keep the detected direction/centroid. The inventory reports this
        # as a catalog prior, not a measurement.
        length = resolved_spec.length_m
        width = resolved_spec.width_m
        height = resolved_spec.height_m
        grasp_width = resolved_spec.grasp_width_m
        source = "catalog_prior"
    else:
        length = measured_length
        width = measured_width
        height = config.nominal_height_m
        grasp_width = measured_width
        source = "bounding_box"
    if orientation_hint_rad is not None:
        source = "mask_orientation+catalog_size" if resolved_spec else "mask"
    return ObjectGeometry(
        center_x=center_x,
        center_y=center_y,
        length_m=length,
        width_m=width,
        yaw_rad=yaw,
        height_m=height,
        grasp_width_m=grasp_width,
        source=source,
    )


def grasp_offsets(geometry: ObjectGeometry, fractions: tuple[float, ...]) -> list[float]:
    """Offsets along the major axis, in metres, with sign kept for scoring."""

    half_length = geometry.length_m / 2.0
    return [fraction * half_length * 2.0 for fraction in fractions]


def distance_from_center(geometry: ObjectGeometry, x: float, y: float) -> float:
    return math.hypot(x - geometry.center_x, y - geometry.center_y)

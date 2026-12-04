"""Generate deterministic top-down grasp candidates.

Candidates are simple, explainable geometry: points along the object's major
axis, with the hand closing across its minor axis. A binary mask (when SAM 2 is
enabled) can supply a better orientation; otherwise the table-projected box is
used and the resulting uncertainty is reported by the validator.
"""

from __future__ import annotations

import math

from ..config import LabConfig
from ..types import GraspCandidate, ObjectGeometry
from .geometry import distance_from_center, grasp_offsets


def generate_candidates(
    geometry: ObjectGeometry,
    config: LabConfig,
    *,
    max_candidates: int = 8,
) -> list[GraspCandidate]:
    candidates: list[GraspCandidate] = []
    # The fingertip needs a minimum clearance above the table; the nominal
    # object half-height alone is too thin for a top-down pad contact.
    grasp_z = config.table_top_z + max(geometry.height_m * 0.5, 0.018)
    required_opening = (geometry.grasp_width_m or geometry.width_m) + 0.012

    # Primary axis first: fingers spread along the tool axis and close across
    # its width. A perpendicular pose is added as a fallback for compact tools.
    yaws = [geometry.yaw_rad]
    if geometry.length_m / max(geometry.width_m, 1e-6) < 1.35:
        yaws.append(geometry.yaw_rad + math.pi / 2)

    index = 0
    for yaw in yaws:
        for offset in grasp_offsets(geometry, config.grasp_offsets_fraction):
            ax, ay = math.cos(geometry.yaw_rad), math.sin(geometry.yaw_rad)
            grasp_x = geometry.center_x + ax * offset
            grasp_y = geometry.center_y + ay * offset
            index += 1
            candidates.append(
                GraspCandidate(
                    candidate_id=f"grasp-{index:02d}",
                    grasp_x=grasp_x,
                    grasp_y=grasp_y,
                    grasp_z=grasp_z,
                    yaw_rad=yaw,
                    opening_m=required_opening,
                    preshape=config.hand.preshape_open,
                    approach_z=grasp_z + config.approach_height_m,
                    lift_z=grasp_z + config.lift_height_m,
                )
            )
            if len(candidates) >= max_candidates:
                return candidates
    return candidates


def candidate_offset(geometry: ObjectGeometry, candidate: GraspCandidate) -> float:
    """Signed distance from the object centre along the major axis."""

    ax, ay = geometry.major_axis
    return (candidate.grasp_x - geometry.center_x) * ax + (
        candidate.grasp_y - geometry.center_y
    ) * ay


def nearest_candidate_to_center(
    geometry: ObjectGeometry, candidates: list[GraspCandidate],
) -> GraspCandidate | None:
    valid = [candidate for candidate in candidates if candidate.valid]
    if not valid:
        return None
    return min(valid, key=lambda item: distance_from_center(
        geometry, item.grasp_x, item.grasp_y
    ))

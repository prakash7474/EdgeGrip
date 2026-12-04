"""Camera calibration for the planar tabletop.

The hardware camera is RGB-only, so a single frame cannot provide metric depth
for arbitrary points. Robot Lab therefore calibrates the **table plane** with a
homography (image pixels <-> table metres) and treats any non-planar estimate
as unavailable. Simulator ground-truth positions are never read here.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .config import CameraConfig


class CalibrationError(ValueError):
    """Raised when a calibration is degenerate or unusable."""


@dataclass(frozen=True)
class TableCalibration:
    """3x3 homography mapping image pixels to table metres (z = table plane)."""

    matrix: np.ndarray

    def __post_init__(self) -> None:
        matrix = np.asarray(self.matrix, dtype=float)
        if matrix.shape != (3, 3):
            raise CalibrationError("a homography must be a 3x3 matrix")
        if not np.all(np.isfinite(matrix)):
            raise CalibrationError("a homography must contain finite numbers")
        if abs(np.linalg.det(matrix)) < 1e-12:
            raise CalibrationError("a homography must be invertible")
        object.__setattr__(self, "matrix", matrix)

    def image_point_to_table(self, u: float, v: float) -> tuple[float, float]:
        h = self.matrix
        denominator = h[2, 0] * u + h[2, 1] * v + h[2, 2]
        if abs(denominator) < 1e-10:
            raise CalibrationError("calibration maps this image point to infinity")
        x = (h[0, 0] * u + h[0, 1] * v + h[0, 2]) / denominator
        y = (h[1, 0] * u + h[1, 1] * v + h[1, 2]) / denominator
        return float(x), float(y)

    def table_point_to_image(self, x: float, y: float) -> tuple[float, float]:
        inverse = np.linalg.inv(self.matrix)
        denominator = inverse[2, 0] * x + inverse[2, 1] * y + inverse[2, 2]
        if abs(denominator) < 1e-10:
            raise CalibrationError("this table point projects to infinity")
        u = (inverse[0, 0] * x + inverse[0, 1] * y + inverse[0, 2]) / denominator
        v = (inverse[1, 0] * x + inverse[1, 1] * y + inverse[1, 2]) / denominator
        return float(u), float(v)

    @classmethod
    def from_correspondences(
        cls,
        image_points: list[tuple[float, float]],
        table_points: list[tuple[float, float]],
    ) -> "TableCalibration":
        """Solve a homography from at least four non-collinear pairs."""

        if len(image_points) != len(table_points) or len(image_points) < 4:
            raise CalibrationError("at least four paired points are required")
        for name, points in (("image", image_points), ("table", table_points)):
            area = 0.0
            for index in range(len(points)):
                x1, y1 = points[index]
                x2, y2 = points[(index + 1) % len(points)]
                area += x1 * y2 - x2 * y1
            if abs(area) < 1e-9:
                raise CalibrationError(f"{name} calibration points are collinear")
        rows: list[list[float]] = []
        for (u, v), (x, y) in zip(image_points, table_points):
            rows.append([u, v, 1, 0, 0, 0, -x * u, -x * v, -x])
            rows.append([0, 0, 0, u, v, 1, -y * u, -y * v, -y])
        _, _, vt = np.linalg.svd(np.asarray(rows, dtype=float))
        solution = vt[-1]
        return cls(solution.reshape(3, 3) / solution[-1])

    def to_dict(self) -> dict[str, object]:
        return {
            "type": "planar_homography",
            "matrix": [[round(float(value), 8) for value in row] for row in self.matrix],
            "plane": "table_top",
        }


def pinhole_homography(camera: CameraConfig) -> TableCalibration:
    """Build the table homography from a calibrated pinhole camera pose.

    This uses the camera's own pose and intrinsics (a calibration fact), not the
    position of any object in the scene.
    """

    eye = np.asarray(camera.eye, dtype=float)
    target = np.asarray(camera.target, dtype=float)
    up = np.asarray(camera.up, dtype=float)
    forward = target - eye
    if np.linalg.norm(forward) < 1e-9:
        raise CalibrationError("camera eye and target must differ")
    forward = forward / np.linalg.norm(forward)
    right = np.cross(forward, up)
    if np.linalg.norm(right) < 1e-9:
        raise CalibrationError("camera up vector is parallel to the view direction")
    right = right / np.linalg.norm(right)
    down = np.cross(forward, right)

    # Rotation rows map a world vector into camera coordinates (x right, y down,
    # z forward), matching the OpenCV pinhole convention.
    rotation = np.vstack([right, down, forward])
    z0 = float(camera.table_plane_z)
    # Point on the table plane: P = (x, y, z0). Camera-space point:
    #   R @ (P - eye) = R[:, :2] @ [x, y] + R @ ([0, 0, z0] - eye)
    linear = rotation[:, :2]
    offset = rotation @ (np.asarray([0.0, 0.0, z0]) - eye)
    plane_matrix = np.column_stack([linear, offset])

    focal = (camera.width / 2.0) / math.tan(math.radians(camera.fov_deg) / 2.0)
    intrinsics = np.asarray([
        [focal, 0.0, camera.width / 2.0],
        [0.0, focal, camera.height / 2.0],
        [0.0, 0.0, 1.0],
    ])
    # TableCalibration.matrix always maps image pixels to table metres, so the
    # projection matrix (table -> image) is inverted once here.
    return TableCalibration(np.linalg.inv(intrinsics @ plane_matrix))


@dataclass(frozen=True)
class PixelFootprint:
    """The four image corners of a pixel box projected onto the table."""

    corners: tuple[tuple[float, float], ...]

    @property
    def long_side_m(self) -> float:
        sides = [
            math.dist(self.corners[index], self.corners[(index + 1) % 4])
            for index in range(4)
        ]
        return max(sides)

    @property
    def short_side_m(self) -> float:
        sides = [
            math.dist(self.corners[index], self.corners[(index + 1) % 4])
            for index in range(4)
        ]
        return min(sides)


def project_box(box, calibration: TableCalibration) -> PixelFootprint:
    """Map a pixel bounding box to a table-plane quadrilateral."""

    points = [
        calibration.image_point_to_table(box.x1, box.y1),
        calibration.image_point_to_table(box.x2, box.y1),
        calibration.image_point_to_table(box.x2, box.y2),
        calibration.image_point_to_table(box.x1, box.y2),
    ]
    return PixelFootprint(tuple(points))

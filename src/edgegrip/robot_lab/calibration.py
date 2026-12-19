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

from edgegrip.simulation.sensors.cameras import CameraPose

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
    """Build the table homography from the calibrated pinhole camera pose.

    The projection uses the same shared camera model (view matrix, projection
    matrix and vertical field of view) as the renderer, so a table point and
    its rendered pixel agree. This uses only the camera's own pose and
    intrinsics, not the position of any object in the scene.
    """

    try:
        pose = CameraPose(
            name="perception",
            eye=tuple(float(v) for v in camera.eye),
            target=tuple(float(v) for v in camera.target),
            up=tuple(float(v) for v in camera.up),
            fov_deg=float(camera.fov_deg),
            width=int(camera.width),
            height=int(camera.height),
            near=float(getattr(camera, "near_m", 0.05)),
            far=float(getattr(camera, "far_m", 4.0)),
        )
    except ValueError as exc:
        raise CalibrationError(str(exc)) from exc

    z0 = float(camera.table_plane_z)
    table_points = [(-0.6, -0.4), (0.6, -0.4), (0.6, 0.4), (-0.6, 0.4)]
    image_points: list[tuple[float, float]] = []
    for x, y in table_points:
        projected = pose.project((x, y, z0))
        if projected is None:
            raise CalibrationError("table calibration points are behind the camera")
        image_points.append((projected[0], projected[1]))
    try:
        # TableCalibration.matrix maps image pixels to table metres.
        return TableCalibration.from_correspondences(image_points, table_points)
    except CalibrationError:
        raise
    except (ValueError, FloatingPointError, np.linalg.LinAlgError) as exc:
        raise CalibrationError(f"cannot calibrate the table plane: {exc}") from exc


@dataclass(frozen=True)
class PixelFootprint:
    """The four image corners of a pixel box projected onto the table."""

    corners: tuple[tuple[float, float], ...]

    def _side_lengths(self) -> list[float]:
        return [
            math.dist(self.corners[index], self.corners[(index + 1) % 4])
            for index in range(len(self.corners))
        ]

    @property
    def long_side_m(self) -> float:
        return max(self._side_lengths())

    @property
    def short_side_m(self) -> float:
        return min(self._side_lengths())


def project_box(box, calibration: TableCalibration) -> PixelFootprint:
    """Map a pixel bounding box to a table-plane quadrilateral."""

    points = [
        calibration.image_point_to_table(box.x1, box.y1),
        calibration.image_point_to_table(box.x2, box.y1),
        calibration.image_point_to_table(box.x2, box.y2),
        calibration.image_point_to_table(box.x1, box.y2),
    ]
    return PixelFootprint(tuple(points))

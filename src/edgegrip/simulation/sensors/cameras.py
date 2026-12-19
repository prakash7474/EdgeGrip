"""Shared pinhole camera model and PyBullet camera matrices.

One camera pose produces the view matrix, projection matrix and pixel
projection used by both rendering and box projection, so a rendered object and
its projected footprint cannot drift apart.

Conventions match PyBullet/OpenGL:

* the view matrix is flat, column-major and looks down ``-Z`` in camera
  space; the image is right-handed with ``+Y`` up,
* the projection matrix is flat, column-major, with vertical field of view
  ``fov_deg`` (the same parameter as ``pybullet.computeProjectionMatrixFOV``),
* pixel coordinates have ``u`` right and ``v`` down, origin at the top-left.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import cast

import numpy as np

Point3 = tuple[float, float, float]


def _normalize(vector: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vector))
    if norm < 1e-12:
        raise ValueError("camera vector is degenerate")
    return vector / norm


def _vec3(values) -> Point3:
    items = tuple(float(value) for value in values)
    if len(items) != 3:
        raise ValueError("a camera vector must have three numbers")
    return cast(Point3, items)


def view_matrix_for(eye, target, up) -> list[float]:
    eye_v = np.asarray(_vec3(eye), dtype=float)
    target_v = np.asarray(_vec3(target), dtype=float)
    up_v = np.asarray(_vec3(up), dtype=float)
    forward = _normalize(target_v - eye_v)
    right = _normalize(np.cross(forward, up_v))
    camera_up = np.cross(right, forward)
    return [
        float(right[0]), float(camera_up[0]), float(-forward[0]), 0.0,
        float(right[1]), float(camera_up[1]), float(-forward[1]), 0.0,
        float(right[2]), float(camera_up[2]), float(-forward[2]), 0.0,
        -float(np.dot(right, eye_v)),
        -float(np.dot(camera_up, eye_v)),
        float(np.dot(forward, eye_v)),
        1.0,
    ]


def projection_matrix_for(
    fov_deg: float,
    width: int,
    height: int,
    near: float,
    far: float,
) -> list[float]:
    aspect = float(width) / float(height)
    f = 1.0 / math.tan(math.radians(fov_deg) / 2.0)
    return [
        f / aspect, 0.0, 0.0, 0.0,
        0.0, f, 0.0, 0.0,
        0.0, 0.0, (far + near) / (near - far), -1.0,
        0.0, 0.0, 2.0 * far * near / (near - far), 0.0,
    ]


def _to_matrix4(flat: list[float]) -> np.ndarray:
    """Convert a column-major flat 16-list to a row-major 4x4 math matrix."""

    return np.asarray(flat, dtype=float).reshape(4, 4).T


@dataclass(frozen=True)
class CameraPose:
    """A pinhole camera with one pose, intrinsics and output size."""

    name: str
    eye: tuple[float, float, float]
    target: tuple[float, float, float]
    up: tuple[float, float, float]
    fov_deg: float
    width: int
    height: int
    near: float = 0.05
    far: float = 4.0

    _eye: np.ndarray = field(init=False, repr=False, compare=False)
    _target: np.ndarray = field(init=False, repr=False, compare=False)
    _up: np.ndarray = field(init=False, repr=False, compare=False)
    _forward: np.ndarray = field(init=False, repr=False, compare=False)
    _right: np.ndarray = field(init=False, repr=False, compare=False)
    _camera_up: np.ndarray = field(init=False, repr=False, compare=False)
    _view_flat: tuple[float, ...] = field(init=False, repr=False, compare=False)
    _projection_flat: tuple[float, ...] = field(
        init=False, repr=False, compare=False
    )
    _view_np: np.ndarray = field(init=False, repr=False, compare=False)
    _projection_np: np.ndarray = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.width <= 0 or self.height <= 0:
            raise ValueError("camera width and height must be positive")
        if not 0.0 < self.fov_deg < 180.0:
            raise ValueError("camera field of view must be between 0 and 180 degrees")
        if self.near <= 0.0 or self.far <= self.near:
            raise ValueError("camera near/far planes are invalid")
        eye = np.asarray(_vec3(self.eye), dtype=float)
        target = np.asarray(_vec3(self.target), dtype=float)
        up = np.asarray(_vec3(self.up), dtype=float)
        forward = _normalize(target - eye)
        if np.linalg.norm(np.cross(forward, up)) < 1e-9:
            raise ValueError("camera up vector is parallel to the view direction")
        right = _normalize(np.cross(forward, up))
        camera_up = np.cross(right, forward)
        view_flat = tuple(view_matrix_for(self.eye, self.target, self.up))
        projection_flat = tuple(
            projection_matrix_for(
                self.fov_deg, self.width, self.height, self.near, self.far
            )
        )
        for name, value in (
            ("_eye", eye),
            ("_target", target),
            ("_up", up),
            ("_forward", forward),
            ("_right", right),
            ("_camera_up", camera_up),
            ("_view_flat", view_flat),
            ("_projection_flat", projection_flat),
            ("_view_np", _to_matrix4(list(view_flat))),
            ("_projection_np", _to_matrix4(list(projection_flat))),
        ):
            object.__setattr__(self, name, value)

    @property
    def eye_vec(self) -> np.ndarray:
        return self._eye

    @property
    def target_vec(self) -> np.ndarray:
        return self._target

    @property
    def up_vec(self) -> np.ndarray:
        return self._up

    @property
    def forward(self) -> np.ndarray:
        return self._forward

    @property
    def right(self) -> np.ndarray:
        return self._right

    @property
    def down(self) -> np.ndarray:
        return -self._camera_up

    @property
    def focal_px(self) -> float:
        return 0.5 * self.height / math.tan(math.radians(self.fov_deg) / 2.0)

    @property
    def cx(self) -> float:
        return self.width / 2.0

    @property
    def cy(self) -> float:
        return self.height / 2.0

    def view_matrix(self) -> list[float]:
        return list(self._view_flat)

    def projection_matrix(self) -> list[float]:
        return list(self._projection_flat)

    def world_to_camera(self, point) -> Point3:
        relative = np.asarray(_vec3(point), dtype=float) - self._eye
        return (
            float(np.dot(relative, self.right)),
            float(np.dot(relative, self.down)),
            float(np.dot(relative, self.forward)),
        )

    def camera_to_world(self, point) -> Point3:
        x, y, z = _vec3(point)
        world = (
            self._eye
            + self.right * x
            + self.down * y
            + self.forward * z
        )
        return _vec3(world)

    def project(self, point) -> Point3 | None:
        """Project a world point through the same matrices used to render.

        Returns ``(u, v, forward_depth)`` or ``None`` when the point is behind
        the camera or clipped by the near plane.
        """

        world = np.asarray([*_vec3(point), 1.0])
        camera = self._view_np @ world
        clip = self._projection_np @ camera
        if clip[3] <= 1e-9:
            return None
        depth = float(-camera[2])
        if depth <= 1e-6:
            return None
        ndc_x = clip[0] / clip[3]
        ndc_y = clip[1] / clip[3]
        u = (ndc_x * 0.5 + 0.5) * self.width
        v = (0.5 - ndc_y * 0.5) * self.height
        return float(u), float(v), depth

    def pixel_ray(self, u: float, v: float) -> tuple[np.ndarray, np.ndarray]:
        """Return the world origin and unit direction for a pixel ray."""

        direction = (
            self.forward
            + self.right * ((u - self.cx) / self.focal_px)
            + self.down * ((v - self.cy) / self.focal_px)
        )
        return self._eye.copy(), _normalize(direction)

    def pixel_to_plane(
        self, u: float, v: float, plane_z: float
    ) -> tuple[float, float] | None:
        origin, direction = self.pixel_ray(u, v)
        if abs(direction[2]) < 1e-9:
            return None
        t = (plane_z - origin[2]) / direction[2]
        if t <= 0:
            return None
        point = origin + direction * t
        return float(point[0]), float(point[1])

    def with_pose(
        self,
        *,
        name: str | None = None,
        eye=None,
        target=None,
        up=None,
        fov_deg: float | None = None,
        width: int | None = None,
        height: int | None = None,
        near: float | None = None,
        far: float | None = None,
    ) -> "CameraPose":
        return CameraPose(
            name=name or self.name,
            eye=_vec3(eye) if eye is not None else self.eye,
            target=_vec3(target) if target is not None else self.target,
            up=_vec3(up) if up is not None else self.up,
            fov_deg=self.fov_deg if fov_deg is None else fov_deg,
            width=self.width if width is None else width,
            height=self.height if height is None else height,
            near=self.near if near is None else near,
            far=self.far if far is None else far,
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "eye": [round(float(v), 5) for v in self.eye],
            "target": [round(float(v), 5) for v in self.target],
            "up": [round(float(v), 5) for v in self.up],
            "fov_deg": self.fov_deg,
            "width": self.width,
            "height": self.height,
            "near": self.near,
            "far": self.far,
        }


def orbit_camera(
    camera: CameraPose,
    *,
    zoom: float = 1.0,
    orbit_yaw_deg: float = 0.0,
    orbit_pitch_deg: float = 0.0,
) -> CameraPose:
    """Return a camera orbited around its target and zoomed in or out.

    ``zoom`` > 1 moves the eye closer to the target; ``zoom`` < 1 moves it
    farther away. Orbit angles rotate the eye around the target in world Z and
    around the camera's right axis.
    """

    zoom_value = max(0.25, min(4.0, float(zoom)))
    target = camera.target_vec
    offset = camera.eye_vec - target
    distance = float(np.linalg.norm(offset))
    if distance < 1e-9:
        return camera
    new_distance = max(0.15, distance / zoom_value)
    direction = offset / distance

    yaw = math.radians(float(orbit_yaw_deg))
    if abs(yaw) > 1e-9:
        c, s = math.cos(yaw), math.sin(yaw)
        direction = np.array([
            c * direction[0] - s * direction[1],
            s * direction[0] + c * direction[1],
            direction[2],
        ])
    pitch = math.radians(max(-75.0, min(75.0, float(orbit_pitch_deg))))
    if abs(pitch) > 1e-9:
        right_axis = _normalize(np.cross(-direction, camera.up_vec))
        c, s = math.cos(pitch), math.sin(pitch)
        # Rodrigues rotation around the horizontal right axis.
        direction = (
            direction * c
            + np.cross(right_axis, direction) * s
            + right_axis * np.dot(right_axis, direction) * (1 - c)
        )
    new_eye = target + direction * new_distance
    # Keep the eye safely above the floor and table.
    new_eye[2] = max(0.08, float(new_eye[2]))
    up = camera.up
    view_direction = _normalize(new_eye - target)
    if abs(float(np.dot(view_direction, camera.up_vec))) > 0.99:
        up = (0.0, 1.0, 0.0)
    return camera.with_pose(eye=_vec3(new_eye), up=up)

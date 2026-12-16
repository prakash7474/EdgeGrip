"""RGB camera model: calibration, transforms and PyBullet capture."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from ..config import CameraConfig


def _normalize(vector: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vector))
    if norm < 1e-12:
        raise ValueError("camera vector is degenerate")
    return vector / norm


@dataclass
class RGBCamera:
    config: CameraConfig = CameraConfig()

    def __post_init__(self) -> None:
        cfg = self.config
        self.eye = np.asarray(cfg.eye, dtype=float)
        self.target = np.asarray(cfg.target, dtype=float)
        self.up = np.asarray(cfg.up, dtype=float)
        self.forward = _normalize(self.target - self.eye)
        self.right = _normalize(np.cross(self.forward, self.up))
        self.down = np.cross(self.forward, self.right)
        self.focal_px = 0.5 * cfg.height / math.tan(math.radians(cfg.fov_deg) / 2.0)
        self.cx = cfg.width / 2.0
        self.cy = cfg.height / 2.0

    # ----------------------------------------------------------- transforms
    def world_to_camera(self, point) -> tuple[float, float, float]:
        relative = np.asarray(point, dtype=float) - self.eye
        return (
            float(np.dot(relative, self.right)),
            float(np.dot(relative, self.down)),
            float(np.dot(relative, self.forward)),
        )

    def camera_to_world(self, point) -> tuple[float, float, float]:
        x, y, z = (float(v) for v in point)
        world = self.eye + self.right * x + self.down * y + self.forward * z
        return tuple(float(v) for v in world)

    def project(self, point) -> tuple[float, float, float] | None:
        x, y, z = self.world_to_camera(point)
        if z <= 1e-6:
            return None
        u = self.cx + self.focal_px * x / z
        v = self.cy + self.focal_px * y / z
        return u, v, z

    def ray_world(self, u: float, v: float) -> tuple[np.ndarray, np.ndarray]:
        direction = (
            self.forward
            + self.right * ((u - self.cx) / self.focal_px)
            + self.down * ((v - self.cy) / self.focal_px)
        )
        return self.eye, _normalize(direction)

    def pixel_to_plane(self, u: float, v: float, plane_z: float) -> tuple[float, float] | None:
        origin, direction = self.ray_world(u, v)
        if abs(direction[2]) < 1e-9:
            return None
        t = (plane_z - origin[2]) / direction[2]
        if t <= 0:
            return None
        point = origin + direction * t
        return float(point[0]), float(point[1])

    # -------------------------------------------------------------- capture
    def view_matrix(self) -> list[float]:
        return [
            float(self.right[0]), float(self.down[0]), float(-self.forward[0]), 0.0,
            float(self.right[1]), float(self.down[1]), float(-self.forward[1]), 0.0,
            float(self.right[2]), float(self.down[2]), float(-self.forward[2]), 0.0,
            -float(np.dot(self.right, self.eye)),
            -float(np.dot(self.down, self.eye)),
            float(np.dot(self.forward, self.eye)),
            1.0,
        ]

    def projection_matrix(self) -> list[float]:
        cfg = self.config
        aspect = cfg.width / cfg.height
        f = 1.0 / math.tan(math.radians(cfg.fov_deg) / 2.0)
        near, far = cfg.near_m, cfg.far_m
        return [
            f / aspect, 0.0, 0.0, 0.0,
            0.0, f, 0.0, 0.0,
            0.0, 0.0, (far + near) / (near - far), -1.0,
            0.0, 0.0, 2.0 * far * near / (near - far), 0.0,
        ]

    def capture(self, world) -> dict:
        if not getattr(world, "connected", False):
            raise RuntimeError("physics world is not connected")
        cfg = self.config
        image = world.camera_image(
            cfg.width, cfg.height, self.view_matrix(), self.projection_matrix()
        )
        rgba = image[2]
        depth_buffer = image[3]
        if isinstance(rgba, (bytes, bytearray)):
            array = np.frombuffer(rgba, dtype=np.uint8).reshape(cfg.height, cfg.width, 4)
        else:
            array = np.asarray(rgba, dtype=np.uint8).reshape(cfg.height, cfg.width, 4)
        return {
            "rgb": array[:, :, :3].copy(),
            "rgba": array.copy(),
            "depth_buffer": np.asarray(depth_buffer, dtype=float).reshape(cfg.height, cfg.width),
            "width": cfg.width,
            "height": cfg.height,
        }

    def calibration_dict(self) -> dict:
        return {
            "width": self.config.width,
            "height": self.config.height,
            "fov_deg": self.config.fov_deg,
            "fx": round(self.focal_px, 4),
            "fy": round(self.focal_px, 4),
            "cx": self.cx,
            "cy": self.cy,
            "eye": self.eye.tolist(),
            "target": self.target.tolist(),
            "up": self.up.tolist(),
            "right": self.right.tolist(),
            "down": self.down.tolist(),
            "forward": self.forward.tolist(),
        }

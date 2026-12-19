"""RGB camera model: calibration, transforms and PyBullet capture."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..config import CameraConfig
from .cameras import CameraPose, Point3


@dataclass
class RGBCamera:
    config: CameraConfig = CameraConfig()

    def __post_init__(self) -> None:
        cfg = self.config
        self.pose = CameraPose(
            name="camera",
            eye=tuple(float(v) for v in cfg.eye),
            target=tuple(float(v) for v in cfg.target),
            up=tuple(float(v) for v in cfg.up),
            fov_deg=cfg.fov_deg,
            width=cfg.width,
            height=cfg.height,
            near=cfg.near_m,
            far=cfg.far_m,
        )
        self.eye = self.pose.eye_vec
        self.target = self.pose.target_vec
        self.up = np.asarray(cfg.up, dtype=float)
        self.forward = self.pose.forward
        self.right = self.pose.right
        self.down = self.pose.down
        self.focal_px = self.pose.focal_px
        self.cx = self.pose.cx
        self.cy = self.pose.cy

    # ----------------------------------------------------------- transforms
    def world_to_camera(self, point) -> Point3:
        return self.pose.world_to_camera(point)

    def camera_to_world(self, point) -> Point3:
        return self.pose.camera_to_world(point)

    def project(self, point) -> Point3 | None:
        return self.pose.project(point)

    def ray_world(self, u: float, v: float) -> tuple[np.ndarray, np.ndarray]:
        return self.pose.pixel_ray(u, v)

    def pixel_to_plane(
        self, u: float, v: float, plane_z: float
    ) -> tuple[float, float] | None:
        return self.pose.pixel_to_plane(u, v, plane_z)

    # -------------------------------------------------------------- capture
    def view_matrix(self) -> list[float]:
        return self.pose.view_matrix()

    def projection_matrix(self) -> list[float]:
        return self.pose.projection_matrix()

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
            array = np.frombuffer(rgba, dtype=np.uint8)
        else:
            array = np.asarray(rgba, dtype=np.uint8)
        array = array.reshape(cfg.height, cfg.width, 4)
        return {
            "rgb": array[:, :, :3].copy(),
            "rgba": array.copy(),
            "depth_buffer": np.asarray(depth_buffer, dtype=float).reshape(
                cfg.height, cfg.width
            ),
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

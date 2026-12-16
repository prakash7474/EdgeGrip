"""Depth camera conversion and point cloud helpers."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .rgb_camera import RGBCamera


@dataclass
class DepthCamera:
    rgb_camera: RGBCamera

    @property
    def near(self) -> float:
        return self.rgb_camera.config.near_m

    @property
    def far(self) -> float:
        return self.rgb_camera.config.far_m

    def depth_buffer_to_meters(self, depth_buffer) -> np.ndarray:
        """Inverse of the PyBullet nonlinear depth-buffer mapping."""

        buffer = np.asarray(depth_buffer, dtype=float)
        near, far = self.near, self.far
        return far * near / (far - (far - near) * buffer)

    def capture(self, world) -> dict:
        frame = self.rgb_camera.capture(world)
        depth_m = self.depth_buffer_to_meters(frame["depth_buffer"])
        frame["depth_m"] = depth_m
        frame["depth"] = depth_m
        return frame

    def pointcloud(self, depth_m, *, stride: int = 8) -> np.ndarray:
        """Return world-frame points sampled from a metric depth image."""

        camera = self.rgb_camera
        depth = np.asarray(depth_m, dtype=float)
        height, width = depth.shape

        def collect(step: int) -> list[list[float]]:
            points: list[list[float]] = []
            for v in range(0, height, max(1, step)):
                for u in range(0, width, max(1, step)):
                    z = float(depth[v, u])
                    if not np.isfinite(z) or z <= 0 or z >= self.far * 0.999:
                        continue
                    x = (u - camera.cx) * z / camera.focal_px
                    y = (v - camera.cy) * z / camera.focal_px
                    world = camera.camera_to_world((x, y, z))
                    points.append([world[0], world[1], world[2]])
            return points

        points = collect(stride)
        if not points and stride > 1:
            points = collect(1)
        return np.asarray(points, dtype=float).reshape(-1, 3)

    def depth_at_pixel(self, depth_m, u: int, v: int) -> float | None:
        depth = np.asarray(depth_m, dtype=float)
        if not (0 <= v < depth.shape[0] and 0 <= u < depth.shape[1]):
            return None
        value = float(depth[v, u])
        if not np.isfinite(value) or value <= 0 or value >= self.far * 0.999:
            return None
        return value

    def pixel_to_world(self, depth_m, u: float, v: float) -> tuple[float, float, float] | None:
        camera = self.rgb_camera
        z = self.depth_at_pixel(depth_m, int(round(u)), int(round(v)))
        if z is None:
            return None
        x = (u - camera.cx) * z / camera.focal_px
        y = (v - camera.cy) * z / camera.focal_px
        return camera.camera_to_world((x, y, z))

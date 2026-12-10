"""RGB-D camera built on PyBullet's offscreen renderer.

The depth buffer is *not* metric depth: PyBullet returns the normalised
OpenGL depth. :func:`depth_buffer_to_metric` applies the near/far conversion
before any pixel is back-projected.

Frames:
    camera frame: X right, Y down, Z forward (OpenGL convention)
    world frame:  X forward from the robot, Y left, Z up
"""

from __future__ import annotations

import io
from dataclasses import dataclass

import numpy as np
from PIL import Image

from ..config import CameraConfig

__all__ = [
    "CameraFrame",
    "RGBDCamera",
    "depth_buffer_to_metric",
    "projection_intrinsics",
    "unproject",
]


def depth_buffer_to_metric(depth_buffer, near: float, far: float) -> np.ndarray:
    """Convert PyBullet's normalised depth buffer to metres."""

    buffer = np.asarray(depth_buffer, dtype=np.float64)
    clipped = np.clip(buffer, 1e-9, 1.0)
    metric = far * near / (far - (far - near) * clipped)
    # ``np.where`` also handles scalar input used by unit tests.
    metric = np.where(buffer >= 1.0, 0.0, metric)  # sky / no hit
    return metric.astype(np.float32)


def projection_intrinsics(projection_matrix, width: int, height: int) -> dict[str, float]:
    """Extract fx, fy, cx, cy from a column-major PyBullet projection matrix."""

    matrix = np.asarray(projection_matrix, dtype=np.float64).reshape(4, 4).T
    fx = float(matrix[0, 0]) * width / 2.0
    fy = float(matrix[1, 1]) * height / 2.0
    cx = (1.0 - float(matrix[0, 2])) * width / 2.0
    cy = (1.0 - float(matrix[1, 2])) * height / 2.0
    return {"fx": fx, "fy": fy, "cx": cx, "cy": cy}


def unproject(
    pixels: np.ndarray,
    depths: np.ndarray,
    intrinsics: dict[str, float],
    world_from_camera: np.ndarray,
) -> np.ndarray:
    """Back-project pixel coordinates with metric depth into world metres.

    ``pixels`` is (N, 2) as (u, v); ``depths`` is (N,) metres.
    """

    points = np.asarray(pixels, dtype=np.float64)
    z = np.asarray(depths, dtype=np.float64).reshape(-1)
    if points.ndim != 2 or points.shape[0] != z.shape[0]:
        raise ValueError("pixels and depths must contain the same number of rows")
    u = points[:, 0]
    v = points[:, 1]
    # OpenGL camera space looks down -Z and has +Y up, while pixel rows grow
    # downward. Convert both conventions before applying the camera transform.
    x_cam = (u - intrinsics["cx"]) * z / intrinsics["fx"]
    y_cam = -(v - intrinsics["cy"]) * z / intrinsics["fy"]
    z_cam = -z
    camera_points = np.stack([x_cam, y_cam, z_cam], axis=1)
    rotation = world_from_camera[:3, :3]
    translation = world_from_camera[:3, 3]
    return camera_points @ rotation.T + translation


@dataclass
class CameraFrame:
    """One captured frame with everything needed for 3-D estimation."""

    rgb: np.ndarray
    depth_m: np.ndarray
    segmentation: np.ndarray
    view_matrix: np.ndarray
    projection_matrix: np.ndarray
    width: int
    height: int
    camera_eye: tuple[float, float, float]
    camera_target: tuple[float, float, float]
    near: float
    far: float
    world_from_camera: np.ndarray
    camera_from_world: np.ndarray
    intrinsics: dict[str, float]

    def jpeg(self, quality: int = 85) -> bytes:
        image = Image.fromarray(self.rgb.astype(np.uint8))
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=quality)
        return buffer.getvalue()

    def to_dict(self) -> dict[str, object]:
        valid = self.depth_m[self.depth_m > 0]
        return {
            "width": self.width,
            "height": self.height,
            "camera_eye": list(self.camera_eye),
            "camera_target": list(self.camera_target),
            "near": self.near,
            "far": self.far,
            "intrinsics": {k: round(v, 4) for k, v in self.intrinsics.items()},
            "depth_valid_ratio": round(float(valid.size) / self.depth_m.size, 4),
            "depth_min_m": round(float(valid.min()), 4) if valid.size else None,
            "depth_max_m": round(float(valid.max()), 4) if valid.size else None,
        }


class RGBDCamera:
    """Capture RGB, metric depth and segmentation from the physics client."""

    def __init__(self, manager, config: CameraConfig) -> None:
        self.manager = manager
        self.config = config
        self._last: CameraFrame | None = None

    @property
    def p(self):
        return self.manager.p

    @property
    def cid(self) -> int:
        return self.manager.client_id

    def _renderer(self) -> int:
        p = self.p
        if self.config.renderer in {"hardware", "opengl"} and self.manager.connected:
            return p.ER_BULLET_HARDWARE_OPENGL
        return p.ER_TINY_RENDERER

    def capture_rgbd(self, *, settle: bool = True) -> CameraFrame:
        if not self.manager.connected:
            raise RuntimeError("Simulation is not connected")
        p, cid, cfg = self.p, self.cid, self.config
        if settle and cfg.settle_steps:
            self.manager.step(cfg.settle_steps)
        view = p.computeViewMatrix(cfg.eye, cfg.target, cfg.up)
        projection = p.computeProjectionMatrixFOV(
            fov=cfg.fov_deg,
            aspect=cfg.width / cfg.height,
            nearVal=cfg.near,
            farVal=cfg.far,
        )
        _, _, rgba, depth_buffer, segmentation = p.getCameraImage(
            cfg.width,
            cfg.height,
            view,
            projection,
            renderer=self._renderer(),
            shadow=1,
            lightDirection=[0.4, -0.4, 1.0],
            physicsClientId=cid,
        )
        if isinstance(rgba, (bytes, bytearray)):
            rgb = np.frombuffer(rgba, dtype=np.uint8).reshape(cfg.height, cfg.width, 4)[:, :, :3]
        else:
            rgb = np.reshape(np.asarray(rgba, dtype=np.uint8), (cfg.height, cfg.width, 4))[:, :, :3]
        depth_m = depth_buffer_to_metric(
            np.reshape(np.asarray(depth_buffer), (cfg.height, cfg.width)),
            cfg.near,
            cfg.far,
        )
        segmentation = np.reshape(np.asarray(segmentation), (cfg.height, cfg.width)).astype(np.int32)
        view_matrix = np.asarray(view, dtype=np.float64).reshape(4, 4).T
        projection_matrix = np.asarray(projection, dtype=np.float64).reshape(4, 4).T
        world_from_camera = np.linalg.inv(view_matrix)
        frame = CameraFrame(
            rgb=rgb,
            depth_m=depth_m,
            segmentation=segmentation,
            view_matrix=view_matrix,
            projection_matrix=projection_matrix,
            width=cfg.width,
            height=cfg.height,
            camera_eye=cfg.eye,
            camera_target=cfg.target,
            near=cfg.near,
            far=cfg.far,
            world_from_camera=world_from_camera,
            camera_from_world=view_matrix,
            intrinsics=projection_intrinsics(projection, cfg.width, cfg.height),
        )
        self._last = frame
        return frame

    def capture_rgb(self) -> np.ndarray:
        return self.capture_rgbd().rgb

    def capture_depth(self) -> np.ndarray:
        return self.capture_rgbd().depth_m

    def capture_segmentation(self) -> np.ndarray:
        return self.capture_rgbd().segmentation

    def last_frame(self) -> CameraFrame | None:
        return self._last

    def pixel_to_world(self, u: float, v: float, depth_m: float) -> tuple[float, float, float]:
        frame = self._last or self.capture_rgbd()
        point = unproject(
            np.array([[u, v]]),
            np.array([depth_m]),
            frame.intrinsics,
            frame.world_from_camera,
        )[0]
        return tuple(float(value) for value in point)

    def status(self) -> dict[str, object]:
        return self.config.to_dict()

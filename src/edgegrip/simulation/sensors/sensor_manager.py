"""RGB-D sensor manager and perception bridge."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..config import CameraConfig
from .depth_camera import DepthCamera
from .rgb_camera import RGBCamera


@dataclass
class SensorManager:
    camera_config: CameraConfig = field(default_factory=CameraConfig)
    rgb_camera: RGBCamera = field(init=False)
    depth_camera: DepthCamera = field(init=False)
    last_capture: dict | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        self.rgb_camera = RGBCamera(self.camera_config)
        self.depth_camera = DepthCamera(self.rgb_camera)

    def capture_rgb(self, world) -> dict:
        frame = self.rgb_camera.capture(world)
        self.last_capture = frame
        return frame

    def capture_rgbd(self, world) -> dict:
        frame = self.depth_camera.capture(world)
        self.last_capture = frame
        return frame

    def camera_to_robot(self, point, robot_base=(0.0, 0.0, 0.0)) -> tuple[float, float, float]:
        """Transform a camera/world point into the robot base frame."""

        return (
            float(point[0]) - float(robot_base[0]),
            float(point[1]) - float(robot_base[1]),
            float(point[2]) - float(robot_base[2]),
        )

    def robot_to_camera(self, point, robot_base=(0.0, 0.0, 0.0)) -> tuple[float, float, float]:
        return (
            float(point[0]) + float(robot_base[0]),
            float(point[1]) + float(robot_base[1]),
            float(point[2]) + float(robot_base[2]),
        )

    def pixel_to_table(self, u: float, v: float, plane_z: float) -> tuple[float, float] | None:
        return self.rgb_camera.pixel_to_plane(u, v, plane_z)

    def table_point_to_pixel(self, x: float, y: float, plane_z: float) -> tuple[float, float] | None:
        projected = self.rgb_camera.project((x, y, plane_z))
        if projected is None:
            return None
        return projected[0], projected[1]

    def to_perception_payload(self, frame: dict) -> dict:
        """Convert a capture into the payload used by EdgeGrip perception."""

        camera = self.rgb_camera
        return {
            "rgb": frame["rgb"],
            "depth_m": frame.get("depth_m"),
            "width": frame["width"],
            "height": frame["height"],
            "calibration": camera.calibration_dict(),
            "transforms": {
                "world_to_camera": "projection from camera extrinsics",
                "camera_to_robot": "world point minus robot base position",
            },
        }

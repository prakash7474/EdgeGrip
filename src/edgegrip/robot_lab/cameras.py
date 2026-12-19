"""Robot Lab camera presets.

Two roles are kept separate:

* the fixed top-down **perception** camera comes from the Simulation V2
  ``CameraConfig`` and is the calibration source for detection boxes,
* human **preset** views (overview, top-down, side, follow gripper) all return
  a :class:`CameraPose` whose view and projection matrices are used for both
  rendering and overlay box projection.

Zoom and orbit are render-on-demand modifiers on any preset.
"""

from __future__ import annotations

from dataclasses import dataclass

from edgegrip.simulation.sensors.cameras import CameraPose, orbit_camera

from .config import LabConfig
from .motion.kinematics import ArmKinematics

VIEW_PRESETS: tuple[str, ...] = ("overview", "top-down", "side", "follow")
DEFAULT_VIEW = "overview"
_PERCEPTION_ALIASES = {
    "top-down": "top-down",
    "topdown": "top-down",
    "top": "top-down",
    "perception": "top-down",
    "top_down": "top-down",
}


class CameraViewError(ValueError):
    """Raised for an unknown camera preset name."""


@dataclass(frozen=True)
class CameraParams:
    view: str = DEFAULT_VIEW
    zoom: float = 1.0
    orbit_yaw_deg: float = 0.0
    orbit_pitch_deg: float = 0.0

    def normalized_view(self) -> str:
        return normalize_view_name(self.view)

    @property
    def is_unmodified(self) -> bool:
        """True when zoom and orbit match the preset camera."""
        return (
            abs(float(self.zoom) - 1.0) < 1e-9
            and abs(float(self.orbit_yaw_deg)) < 1e-9
            and abs(float(self.orbit_pitch_deg)) < 1e-9
        )

    @property
    def is_perception_view(self) -> bool:
        """True for the fixed, unmodified top-down perception camera."""
        return self.normalized_view() == "top-down" and self.is_unmodified

    def to_dict(self) -> dict[str, object]:
        return {
            "view": self.normalized_view(),
            "zoom": round(float(self.zoom), 3),
            "orbit_yaw_deg": round(float(self.orbit_yaw_deg), 2),
            "orbit_pitch_deg": round(float(self.orbit_pitch_deg), 2),
        }


def normalize_view_name(view: str | None) -> str:
    raw = (view or DEFAULT_VIEW).strip().lower()
    if raw in _PERCEPTION_ALIASES:
        return _PERCEPTION_ALIASES[raw]
    if raw in VIEW_PRESETS:
        return raw
    raise CameraViewError(
        f"unknown camera view {view!r}; choose one of {', '.join(VIEW_PRESETS)}"
    )


def _camera_from_config(
    config: LabConfig,
    *,
    name: str,
    eye,
    target,
    up,
    fov_deg: float,
    near: float,
    far: float,
) -> CameraPose:
    cam = config.camera
    return CameraPose(
        name=name,
        eye=tuple(float(v) for v in eye),
        target=tuple(float(v) for v in target),
        up=tuple(float(v) for v in up),
        fov_deg=float(fov_deg),
        width=int(cam.width),
        height=int(cam.height),
        near=near,
        far=far,
    )


def perception_camera(config: LabConfig) -> CameraPose:
    cam = config.camera
    return _camera_from_config(
        config,
        name="top-down",
        eye=cam.eye,
        target=cam.target,
        up=cam.up,
        fov_deg=cam.fov_deg,
        near=float(getattr(cam, "near_m", 0.05)),
        far=float(getattr(cam, "far_m", 4.0)),
    )


def _scene_camera(
    config: LabConfig,
    *,
    name: str,
    eye,
    target,
    up,
    fov_deg: float,
) -> CameraPose:
    return _camera_from_config(
        config,
        name=name,
        eye=eye,
        target=target,
        up=up,
        fov_deg=fov_deg,
        near=0.05,
        far=8.0,
    )


def overview_camera(config: LabConfig) -> CameraPose:
    """Three-quarter human view that shows the whole arm, table and tools."""

    return _scene_camera(
        config,
        name="overview",
        eye=(0.94, -0.98, 1.18),
        target=(0.0, 0.12, 0.84),
        up=(0.0, 0.0, 1.0),
        fov_deg=46.0,
    )


def side_camera(config: LabConfig) -> CameraPose:
    """Side profile of the table, pedestal and arm."""

    return _scene_camera(
        config,
        name="side",
        eye=(1.42, 0.08, 0.98),
        target=(0.0, 0.10, 0.84),
        up=(0.0, 0.0, 1.0),
        fov_deg=46.0,
    )


def follow_gripper_camera(
    config: LabConfig, joints: tuple[float, ...] | None = None
) -> CameraPose:
    """Close view that follows the simulated gripper/tool tip."""

    resolved = (
        tuple(float(v) for v in joints)
        if joints is not None
        else tuple(config.arm.home_joints)
    )
    try:
        pose = ArmKinematics(config.arm).forward(resolved)
        tip = pose["tool_tip"]
        flange = pose["end_effector"]
        target = (
            (tip["x"] + flange["x"]) / 2.0,
            (tip["y"] + flange["y"]) / 2.0,
            (tip["z"] + flange["z"]) / 2.0,
        )
    except Exception:  # keep a usable fallback if FK rejects odd joint input
        target = (0.0, 0.0, 0.82)
    eye = (target[0] + 0.36, target[1] - 0.42, target[2] + 0.28)
    return _scene_camera(
        config,
        name="follow",
        eye=eye,
        target=target,
        up=(0.0, 0.0, 1.0),
        fov_deg=50.0,
    )


def base_camera_for_view(
    config: LabConfig,
    view: str,
    *,
    joints: tuple[float, ...] | None = None,
) -> CameraPose:
    resolved = normalize_view_name(view)
    if resolved == "follow":
        return follow_gripper_camera(config, joints)
    builders = {
        "top-down": perception_camera,
        "overview": overview_camera,
        "side": side_camera,
    }
    return builders[resolved](config)


def camera_for_view(
    config: LabConfig,
    view: str = DEFAULT_VIEW,
    *,
    joints: tuple[float, ...] | None = None,
    zoom: float = 1.0,
    orbit_yaw_deg: float = 0.0,
    orbit_pitch_deg: float = 0.0,
) -> CameraPose:
    base = base_camera_for_view(config, view, joints=joints)
    params = CameraParams(
        view=normalize_view_name(view),
        zoom=zoom,
        orbit_yaw_deg=orbit_yaw_deg,
        orbit_pitch_deg=orbit_pitch_deg,
    )
    if params.is_unmodified:
        return base
    return orbit_camera(
        base,
        zoom=params.zoom,
        orbit_yaw_deg=params.orbit_yaw_deg,
        orbit_pitch_deg=params.orbit_pitch_deg,
    )


def camera_views_payload(config: LabConfig) -> dict[str, object]:
    """Describe the available views for UI/status output."""

    return {
        "default": DEFAULT_VIEW,
        "perception": "top-down",
        "views": list(VIEW_PRESETS),
        "cameras": {
            "overview": overview_camera(config).to_dict(),
            "top-down": perception_camera(config).to_dict(),
            "side": side_camera(config).to_dict(),
        },
        "follow_target": "simulated gripper/tool tip",
    }

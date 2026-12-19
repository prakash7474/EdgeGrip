"""Configuration for the Robot Lab simulation and decision engine.

Environment variables use the ``ROBOT_LAB_`` prefix so they cannot collide with
the Phase 1-9 settings. Nothing here downloads a model or starts a physics
engine; the backend is selected lazily by the engine.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from .types import AutonomyMode, BackendKind, PerceptionSource

PACKAGE_ROOT = Path(__file__).resolve().parent
ASSETS_DIR = PACKAGE_ROOT / "assets"
PROJECT_ROOT = PACKAGE_ROOT.parents[2]

SUPPORTED_TOOL_PROMPTS: tuple[str, ...] = (
    "a screwdriver. a wrench. a hammer. a pair of pliers. "
    "an adjustable wrench. a spanner."
)


class LabConfigurationError(RuntimeError):
    """Raised when a Robot Lab environment setting is invalid."""


@lru_cache(maxsize=1)
def _v2_robot_spec():
    """Load the single Simulation V2 arm specification."""

    from edgegrip.simulation.config import load_robot_spec

    return load_robot_spec()


@lru_cache(maxsize=1)
def _v2_simulation_config():
    """Load the single Simulation V2 workcell configuration."""

    from edgegrip.simulation.config import SimulationConfig

    return SimulationConfig()


def _v2_dimension(name: str) -> float:
    return float(_v2_robot_spec().dimensions_m[name])


@dataclass(frozen=True)
class WorkspaceBounds:
    x_min: float = -0.40
    x_max: float = 0.40
    y_min: float = -0.28
    y_max: float = 0.28
    z_min: float = 0.755
    z_max: float = 1.20

    def contains(self, x: float, y: float, z: float) -> bool:
        return self.contains_xy(x, y) and self.z_min <= z <= self.z_max

    def contains_xy(self, x: float, y: float) -> bool:
        return self.x_min <= x <= self.x_max and self.y_min <= y <= self.y_max

    def to_dict(self) -> dict[str, float]:
        return {
            "x_min": self.x_min, "x_max": self.x_max,
            "y_min": self.y_min, "y_max": self.y_max,
            "z_min": self.z_min, "z_max": self.z_max,
        }


@dataclass(frozen=True)
class ArmConfig:
    """EdgeGrip Simulation V2 six-axis arm (metres / radians).

    Shared geometry and joint limits come from the Simulation V2
    ``robot.json``/``RobotSpec`` so Robot Lab and the physics model cannot
    drift apart. Values match ``edgegrip.simulation.assets/urdf/edgegrip_arm_v2.urdf``:
    140 mm base, 240 mm upper arm, 200 mm forearm and 120 mm wrist assembly.
    """

    base_x: float = field(default_factory=lambda: _v2_simulation_config().base_position[0])
    base_y: float = field(default_factory=lambda: _v2_simulation_config().base_position[1])
    base_z: float = field(default_factory=lambda: _v2_simulation_config().base_position[2])
    # Values come from Simulation V2 config; kept as fields for status output.
    # Joint origins in the V2 URDF: J1 (0.175 m) plus J2 (0.120 m).
    shoulder_height: float = field(
        default_factory=lambda: _v2_dimension("shoulder_height_from_ground")
    )
    upper_arm_m: float = field(default_factory=lambda: _v2_dimension("upper_arm_length"))
    forearm_m: float = field(default_factory=lambda: _v2_dimension("forearm_length"))
    wrist_to_tool_m: float = field(
        default_factory=lambda: _v2_dimension("wrist_assembly_length")
    )
    tool_length_m: float = 0.085
    finger_length_m: float = 0.050
    # (lower, upper) per joint:
    # J1 base, J2 shoulder, J3 elbow, J4 roll, J5 pitch, J6 yaw.
    joint_limits: tuple[tuple[float, float], ...] = field(
        default_factory=lambda: _v2_robot_spec().joint_limits_rad
    )
    joint_velocity_limits: tuple[float, ...] = (2.0, 2.0, 2.5, 3.0, 3.0, 3.5)
    # Named poses. ``home`` parks the arm folded back over its pedestal, outside
    # the fixed top-down perception view. ``ready`` raises the arm with a bent
    # elbow so it is fully visible to the overview camera. Neither is zero.
    home_joints: tuple[float, ...] = (1.5708, -1.40, 2.40, 0.0, 0.60, 0.0)
    ready_joints: tuple[float, ...] = (-1.5708, -0.932, 1.190, 0.0, 1.312, 0.0)

    @property
    def named_poses(self) -> dict[str, tuple[float, ...]]:
        return {"home": tuple(self.home_joints), "ready": tuple(self.ready_joints)}

    @property
    def default_pose_name(self) -> str:
        return "home"

    @property
    def max_reach_m(self) -> float:
        return self.upper_arm_m + self.forearm_m + self.wrist_to_tool_m

    @property
    def joint_names(self) -> tuple[str, ...]:
        return _v2_robot_spec().joint_names


@dataclass(frozen=True)
class HandConfig:
    """Three-finger hand approximation with one driven joint per finger."""

    finger_count: int = 3
    min_opening_m: float = 0.012
    max_opening_m: float = 0.085
    open_position_m: float = 0.075
    closed_position_m: float = 0.0
    close_margin_m: float = 0.004
    preshape_open: str = "spread"
    preshape_pinch: str = "pinch"
    finger_force_n: float = 25.0
    finger_joint_prefix: str = "finger"

    @property
    def finger_joints(self) -> tuple[str, ...]:
        return tuple(
            f"{self.finger_joint_prefix}_{index}_slide"
            for index in range(self.finger_count)
        )


@dataclass(frozen=True)
class CameraConfig:
    width: int = field(default_factory=lambda: _v2_simulation_config().camera.width)
    height: int = field(default_factory=lambda: _v2_simulation_config().camera.height)
    fov_deg: float = field(default_factory=lambda: _v2_simulation_config().camera.fov_deg)
    eye: tuple[float, float, float] = field(
        default_factory=lambda: _v2_simulation_config().camera.eye
    )
    target: tuple[float, float, float] = field(
        default_factory=lambda: _v2_simulation_config().camera.target
    )
    up: tuple[float, float, float] = field(
        default_factory=lambda: _v2_simulation_config().camera.up
    )
    table_plane_z: float = field(
        default_factory=lambda: _v2_simulation_config().camera.table_plane_z
    )
    settle_steps: int = field(
        default_factory=lambda: _v2_simulation_config().camera.settle_steps
    )

    def to_dict(self) -> dict[str, object]:
        return {
            "width": self.width,
            "height": self.height,
            "fov_deg": self.fov_deg,
            "eye": list(self.eye),
            "target": list(self.target),
            "table_plane_z": self.table_plane_z,
        }


@dataclass(frozen=True)
class ObstacleBox:
    name: str
    x: float
    y: float
    z_center: float
    half_x: float
    half_y: float
    half_z: float

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "position": {"x": self.x, "y": self.y, "z": self.z_center},
            "half_extents": {"x": self.half_x, "y": self.half_y, "z": self.half_z},
        }


@dataclass(frozen=True)
class ToolPlacement:
    name: str
    x: float
    y: float
    yaw_deg: float


@dataclass(frozen=True)
class LabConfig:
    enabled: bool = True
    backend: BackendKind = BackendKind.MOCK
    # ``LabConfig()`` (tests/tools) uses the deterministic mock. Environment
    # loading keeps ``auto`` so the UI selects PyBullet when it is importable.
    backend_preference: str = "mock"
    autonomy: AutonomyMode = AutonomyMode.OBSERVE_ONLY
    perception_mode: PerceptionSource = PerceptionSource.MOCK
    segmentation_enabled: bool = False
    confidence_threshold: float = 0.35
    duplicate_iou_threshold: float = 0.75
    tracker_iou_threshold: float = 0.30
    tracker_centroid_px: float = 60.0
    tracker_max_missing_frames: int = 5
    min_tracking_confidence: float = 0.20
    table_top_z: float = field(
        default_factory=lambda: _v2_simulation_config().table_top_z
    )
    table_half_extents: tuple[float, float] = field(
        default_factory=lambda: _v2_simulation_config().table_half_extents
    )
    tray_center: tuple[float, float] = field(
        default_factory=lambda: _v2_simulation_config().tray_center
    )
    tray_half_extents: tuple[float, float] = field(
        default_factory=lambda: _v2_simulation_config().tray_half_extents
    )
    pedestal_center: tuple[float, float] = field(
        default_factory=lambda: _v2_simulation_config().pedestal_center
    )
    pedestal_half_extents: tuple[float, float] = field(
        default_factory=lambda: _v2_simulation_config().pedestal_half_extents
    )
    workspace: WorkspaceBounds = field(default_factory=WorkspaceBounds)
    arm: ArmConfig = field(default_factory=ArmConfig)
    hand: HandConfig = field(default_factory=HandConfig)
    camera: CameraConfig = field(default_factory=CameraConfig)
    obstacles: tuple[ObstacleBox, ...] = (
        ObstacleBox("back_rail", 0.02, -0.295, 0.79, 0.30, 0.008, 0.04),
        ObstacleBox("divider", 0.40, -0.20, 0.81, 0.03, 0.03, 0.06),
    )
    approach_height_m: float = 0.10
    lift_height_m: float = 0.10
    grasp_offsets_fraction: tuple[float, ...] = (-0.30, -0.12, 0.12, 0.30)
    nominal_height_m: float = 0.03
    motion_samples_per_phase: int = 8
    max_motion_steps: int = 2000
    task_timeout_s: float = 60.0
    stale_task_s: float = 120.0
    frame_cache_ms: int = 400
    gui: bool = False
    default_tool: str = "parallel"
    supported_tools: tuple[str, ...] = ("parallel", "three_finger")
    mock_seed: int = 7
    mock_perception_jitter_px: float = 3.0
    allow_motion_in_tests_only: bool = False
    default_prompts: str = SUPPORTED_TOOL_PROMPTS

    def to_dict(self) -> dict[str, object]:
        return {
            "enabled": self.enabled,
            "backend": self.backend.value,
            "backend_preference": self.backend_preference,
            "autonomy": self.autonomy.value,
            "perception_mode": self.perception_mode.value,
            "segmentation_enabled": self.segmentation_enabled,
            "confidence_threshold": self.confidence_threshold,
            "table_top_z": self.table_top_z,
            "workspace": self.workspace.to_dict(),
            "arm": {
                "base": {"x": self.arm.base_x, "y": self.arm.base_y, "z": self.arm.base_z},
                "joint_names": list(self.arm.joint_names),
                "joint_limits": [list(limit) for limit in self.arm.joint_limits],
                "max_reach_m": round(self.arm.max_reach_m, 4),
            },
            "hand": {
                "finger_count": self.hand.finger_count,
                "min_opening_m": self.hand.min_opening_m,
                "max_opening_m": self.hand.max_opening_m,
            },
            "camera": self.camera.to_dict(),
            "obstacles": [obstacle.to_dict() for obstacle in self.obstacles],
            "safety": {
                "default_autonomy": AutonomyMode.OBSERVE_ONLY.value,
                "physical_actuation": "disabled",
                "task_timeout_s": self.task_timeout_s,
            },
        }


def default_scene() -> tuple[ToolPlacement, ...]:
    """Fixed, reproducible tool layout on the workcell tray.

    Positions are in table metres. They are a fixture, not a measurement.
    The tray is centred at ``(0.0, 0.11)`` with 0.32 x 0.19 m half extents.
    Tools are placed in two columns and three rows with at least 8 cm of
    clear space between any two tool footprints, all inside the workspace
    and the 0.56 m arm reach envelope.
    """

    return (
        ToolPlacement("hammer", -0.15, 0.245, 0.0),
        ToolPlacement("spanner", 0.15, 0.245, 0.0),
        ToolPlacement("screwdriver", -0.15, 0.103, 0.0),
        ToolPlacement("wrench", 0.15, 0.103, 0.0),
        ToolPlacement("adjustable_wrench", -0.15, -0.019, 0.0),
        ToolPlacement("pliers", 0.15, -0.019, 0.0),
    )


def _text(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _float(name: str, default: float, *, minimum: float, maximum: float) -> float:
    raw = _text(name)
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise LabConfigurationError(f"{name} must be a number, got {raw!r}") from exc
    if not minimum <= value <= maximum:
        raise LabConfigurationError(f"{name} must be between {minimum} and {maximum}, got {value}")
    return value


def _int(name: str, default: int, *, minimum: int) -> int:
    raw = _text(name)
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise LabConfigurationError(f"{name} must be an integer, got {raw!r}") from exc
    if value < minimum:
        raise LabConfigurationError(f"{name} must be at least {minimum}, got {value}")
    return value


def _boolean(name: str, default: bool) -> bool:
    raw = _text(name).lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise LabConfigurationError(f"{name} must be a boolean, got {raw!r}")


def load_lab_config() -> LabConfig:
    """Resolve the Robot Lab settings from the environment."""

    preference = (_text("ROBOT_LAB_BACKEND") or "auto").lower()
    if preference not in {"auto", "pybullet", "mock"}:
        raise LabConfigurationError(
            f"ROBOT_LAB_BACKEND must be auto, pybullet or mock, got {preference!r}"
        )
    # ``auto`` starts on the mock backend; the engine upgrades to PyBullet when
    # the package imports, so importing configuration never touches physics.
    backend = BackendKind.PYBULLET if preference == "pybullet" else BackendKind.MOCK

    autonomy_raw = (_text("ROBOT_LAB_AUTONOMY") or "OBSERVE_ONLY").upper()
    try:
        autonomy = AutonomyMode(autonomy_raw)
    except ValueError as exc:
        raise LabConfigurationError(
            "ROBOT_LAB_AUTONOMY must be one of "
            + ", ".join(mode.value for mode in AutonomyMode)
        ) from exc

    perception_raw = (_text("ROBOT_LAB_PERCEPTION") or "mock").lower()
    perception_aliases = {
        "mock": PerceptionSource.MOCK,
        "grounding_dino": PerceptionSource.GROUNDING_DINO,
        "real": PerceptionSource.GROUNDING_DINO,
        "simulator": PerceptionSource.SIMULATOR,
        "simulator_rgb": PerceptionSource.SIMULATOR,
    }
    if perception_raw not in perception_aliases:
        raise LabConfigurationError(
            "ROBOT_LAB_PERCEPTION must be mock, grounding_dino or simulator_rgb"
        )

    return LabConfig(
        enabled=_boolean("ROBOT_LAB_ENABLED", True),
        backend=backend,
        backend_preference=preference,
        autonomy=autonomy,
        perception_mode=perception_aliases[perception_raw],
        segmentation_enabled=_boolean("ROBOT_LAB_SEGMENTATION", False),
        confidence_threshold=_float(
            "ROBOT_LAB_CONFIDENCE_THRESHOLD", 0.35, minimum=0.0, maximum=1.0
        ),
        tracker_max_missing_frames=_int("ROBOT_LAB_TRACK_MISSING_FRAMES", 5, minimum=1),
        task_timeout_s=_float("ROBOT_LAB_TASK_TIMEOUT_S", 60.0, minimum=1.0, maximum=600.0),
        frame_cache_ms=_int("ROBOT_LAB_FRAME_CACHE_MS", 400, minimum=0),
        gui=_boolean("ROBOT_LAB_GUI", False),
        mock_seed=_int("ROBOT_LAB_MOCK_SEED", 7, minimum=0),
    )

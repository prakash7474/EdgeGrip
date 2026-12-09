"""Configuration for the EdgeGrip Panda 7-DOF simulation.

All values are plain data so a deterministic world can be rebuilt from a single
object. Environment overrides use the ``PANDA_SIM_`` prefix; nothing here starts
a physics client or loads a model.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_EVENT_LOG = PROJECT_ROOT / "logs" / "panda_sim_events.jsonl"


class PandaSimConfigError(RuntimeError):
    """Raised when an environment setting is invalid."""


@dataclass(frozen=True)
class WorkspaceBounds:
    """Rectangular task workspace in world metres (Z is up).

    A rectangular bound is a safety envelope, never proof of reachability.
    Reachability is checked separately with inverse kinematics.
    """

    x_min: float = 0.20
    x_max: float = 0.78
    y_min: float = -0.28
    y_max: float = 0.28
    z_min: float = 0.40
    z_max: float = 1.08

    def contains(self, x: float, y: float, z: float) -> bool:
        return self.contains_xy(x, y) and self.z_min <= z <= self.z_max

    def contains_xy(self, x: float, y: float) -> bool:
        return self.x_min <= x <= self.x_max and self.y_min <= y <= self.y_max

    def clamp(self, x: float, y: float, z: float) -> tuple[float, float, float]:
        return (
            min(self.x_max, max(self.x_min, x)),
            min(self.y_max, max(self.y_min, y)),
            min(self.z_max, max(self.z_min, z)),
        )

    def to_dict(self) -> dict[str, float]:
        return {
            "x_min": self.x_min,
            "x_max": self.x_max,
            "y_min": self.y_min,
            "y_max": self.y_max,
            "z_min": self.z_min,
            "z_max": self.z_max,
        }


@dataclass(frozen=True)
class CameraConfig:
    """RGB-D camera. The defaults look slightly down at the work table."""

    width: int = 640
    height: int = 480
    fov_deg: float = 60.0
    eye: tuple[float, float, float] = (0.45, -0.72, 1.16)
    target: tuple[float, float, float] = (0.45, 0.02, 0.43)
    up: tuple[float, float, float] = (0.0, 0.0, 1.0)
    near: float = 0.05
    far: float = 3.0
    settle_steps: int = 8
    renderer: str = "tiny"  # "tiny" (headless) or "hardware" (GUI OpenGL)

    def to_dict(self) -> dict[str, object]:
        return {
            "width": self.width,
            "height": self.height,
            "fov_deg": self.fov_deg,
            "eye": list(self.eye),
            "target": list(self.target),
            "near": self.near,
            "far": self.far,
            "resolution": f"{self.width}x{self.height}",
        }


@dataclass(frozen=True)
class GripperConfig:
    """Parallel-jaw gripper driven through the real URDF finger joints."""

    max_width_m: float = 0.08
    open_width_m: float = 0.075
    grasp_force_n: float = 45.0
    max_velocity_m_s: float = 0.15
    contact_tolerance_m: float = 0.002
    stall_delta_m: float = 0.0005
    allow_constraint_demo: bool = False

    def to_dict(self) -> dict[str, object]:
        return {
            "type": "parallel_jaw",
            "max_width_m": self.max_width_m,
            "open_width_m": self.open_width_m,
            "force_n": self.grasp_force_n,
            "max_velocity_m_s": self.max_velocity_m_s,
            "constraint_demo_enabled": self.allow_constraint_demo,
        }


@dataclass(frozen=True)
class PandaSimConfig:
    """Physics, world, camera, controller and safety configuration."""

    # --- physics -----------------------------------------------------------
    gui: bool = False
    real_time: bool = True
    time_step: float = 1.0 / 240.0
    gravity: float = -9.81
    solver_iterations: int = 60
    enable_ccd: bool = True
    deterministic_seed: int = 20261209

    # --- robot -------------------------------------------------------------
    robot_urdf: str = "franka_panda/panda.urdf"
    base_position: tuple[float, float, float] = (0.0, 0.0, 0.40)
    home_joints: tuple[float, ...] = (0.0, -0.785, 0.0, -2.356, 0.0, 1.571, 0.785)
    position_gain: float = 0.35
    velocity_gain: float = 1.0
    arm_force_scale: float = 1.0
    joint_velocity_scale: float = 0.55
    torque_mode_force: float = 20.0

    # --- world -------------------------------------------------------------
    table_top_z: float = 0.40
    table_center: tuple[float, float, float] = (0.45, 0.0, 0.38)
    table_half_extents: tuple[float, float, float] = (0.32, 0.30, 0.02)
    pedestal_half_extents: tuple[float, float, float] = (0.10, 0.10, 0.20)
    workspace: WorkspaceBounds = field(default_factory=WorkspaceBounds)
    obstacles: tuple[tuple[str, tuple[float, float, float], tuple[float, float, float]], ...] = (
        ("back_guard", (0.45, 0.295, 0.46), (0.32, 0.01, 0.06)),
        ("left_divider", (0.20, 0.0, 0.455), (0.012, 0.20, 0.055)),
    )
    safety_rail_half_extents: tuple[float, float, float] = (0.34, 0.32, 0.005)

    # --- camera / gripper / safety -----------------------------------------
    camera: CameraConfig = field(default_factory=CameraConfig)
    gripper: GripperConfig = field(default_factory=GripperConfig)
    min_grasp_width_m: float = 0.012
    max_grasp_width_m: float = 0.075
    approach_height_m: float = 0.12
    retreat_height_m: float = 0.17
    max_waypoint_step_m: float = 0.015
    max_cartesian_speed_m_s: float = 0.25
    max_joint_speed_rad_s: float = 1.2
    motion_timeout_s: float = 12.0
    task_timeout_s: float = 90.0
    joint_tolerance_rad: float = 0.02
    position_tolerance_m: float = 0.012
    orientation_tolerance_rad: float = 0.15
    place_position: tuple[float, float, float] = (0.55, 0.18, 0.43)

    # --- integration -------------------------------------------------------
    event_log_path: Path = DEFAULT_EVENT_LOG
    max_telemetry_events: int = 200
    perception_confidence_threshold: float = 0.20
    perception_backend: str = "auto"

    def to_dict(self) -> dict[str, object]:
        return {
            "physics": {
                "engine": "pybullet",
                "gui": self.gui,
                "time_step_s": self.time_step,
                "frequency_hz": round(1.0 / self.time_step, 2),
                "gravity_m_s2": self.gravity,
                "solver_iterations": self.solver_iterations,
                "deterministic_seed": self.deterministic_seed,
            },
            "robot": {
                "model": "Franka Emika Panda",
                "dof": 7,
                "urdf": self.robot_urdf,
                "base_position": list(self.base_position),
                "home_joints": list(self.home_joints),
            },
            "world": {
                "table_top_z": self.table_top_z,
                "table_center": list(self.table_center),
                "table_half_extents": list(self.table_half_extents),
                "workspace": self.workspace.to_dict(),
                "obstacles": [
                    {"name": name, "center": list(center), "half_extents": list(half)}
                    for name, center, half in self.obstacles
                ],
            },
            "camera": self.camera.to_dict(),
            "gripper": self.gripper.to_dict(),
            "limits": {
                "max_joint_speed_rad_s": self.max_joint_speed_rad_s,
                "max_cartesian_speed_m_s": self.max_cartesian_speed_m_s,
                "motion_timeout_s": self.motion_timeout_s,
                "task_timeout_s": self.task_timeout_s,
            },
        }


def _text(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _float(name: str, default: float, minimum: float, maximum: float) -> float:
    raw = _text(name)
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise PandaSimConfigError(f"{name} must be a number, got {raw!r}") from exc
    if not minimum <= value <= maximum:
        raise PandaSimConfigError(
            f"{name} must be between {minimum} and {maximum}, got {value}"
        )
    return value


def _boolean(name: str, default: bool) -> bool:
    raw = _text(name).lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise PandaSimConfigError(f"{name} must be a boolean, got {raw!r}")


def load_config() -> PandaSimConfig:
    """Resolve configuration from the environment.

    Invalid values raise ``PandaSimConfigError`` instead of silently degrading,
    because an out-of-range safety limit is not a recoverable default.
    """

    backend = (_text("PANDA_SIM_PERCEPTION") or "auto").lower()
    if backend not in {"auto", "mirage", "color"}:
        raise PandaSimConfigError(
            "PANDA_SIM_PERCEPTION must be auto, mirage or color"
        )
    event_log = _text("PANDA_SIM_EVENT_LOG")
    return PandaSimConfig(
        gui=_boolean("PANDA_SIM_GUI", False),
        real_time=_boolean("PANDA_SIM_REAL_TIME", True),
        perception_backend=backend,
        event_log_path=Path(event_log) if event_log else DEFAULT_EVENT_LOG,
        max_joint_speed_rad_s=_float(
            "PANDA_SIM_MAX_JOINT_SPEED", 1.2, minimum=0.05, maximum=2.61
        ),
        max_cartesian_speed_m_s=_float(
            "PANDA_SIM_MAX_CARTESIAN_SPEED", 0.25, minimum=0.01, maximum=0.8
        ),
        motion_timeout_s=_float(
            "PANDA_SIM_MOTION_TIMEOUT", 12.0, minimum=0.5, maximum=120.0
        ),
        task_timeout_s=_float(
            "PANDA_SIM_TASK_TIMEOUT", 90.0, minimum=2.0, maximum=900.0
        ),
    )

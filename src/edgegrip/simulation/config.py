"""Configuration for the EdgeGrip Simulation V2 workcell.

Single source of configuration for the simulation package:

* :class:`PhysicsConfig` - PyBullet world settings,
* :class:`RobotSpec` / :func:`load_robot_spec` - the six-axis arm definition
  from ``assets/config/robot.json`` (validated against the URDF),
* :class:`GripperConfig` - limits of the interchangeable grippers,
* :class:`CameraConfig` - RGB-D camera pose and intrinsics,
* :class:`SimulationConfig` - complete workcell configuration.

Nothing here downloads a model or starts a physics engine.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent
ASSETS_DIR = PACKAGE_ROOT / "assets"
PROJECT_ROOT = PACKAGE_ROOT.parents[2]

ARM_URDF = ASSETS_DIR / "urdf" / "edgegrip_arm_v2.urdf"
ROBOT_CONFIG_PATH = ASSETS_DIR / "config" / "robot.json"
GRIPPER_URDFS: dict[str, Path] = {
    "parallel": ASSETS_DIR / "urdf" / "parallel_jaw_gripper.urdf",
    "three_finger": ASSETS_DIR / "urdf" / "adaptive_three_finger_gripper.urdf",
}


class SimulationConfigError(RuntimeError):
    """Raised when a simulation environment setting or asset is invalid."""


@dataclass(frozen=True)
class PhysicsConfig:
    """PyBullet world parameters."""

    time_step_s: float = 1.0 / 240.0
    solver_iterations: int = 100
    gravity: tuple[float, float, float] = (0.0, 0.0, -9.81)
    gui: bool = False


@dataclass(frozen=True)
class CameraConfig:
    """Fixed top-down perception camera calibrated to the table plane.

    The camera is centred over the table at ``(0, 0, 0.75)`` and looks straight
    down. It is the single source for the perception homography; the human
    overview, side and follow-gripper cameras are separate preset views in
    ``edgegrip.robot_lab.cameras``.
    """

    width: int = 640
    height: int = 480
    fov_deg: float = 58.0
    eye: tuple[float, float, float] = (0.0, 0.0, 1.36)
    target: tuple[float, float, float] = (0.0, 0.0, 0.75)
    up: tuple[float, float, float] = (0.0, 1.0, 0.0)
    table_plane_z: float = 0.75
    settle_steps: int = 24
    near_m: float = 0.05
    far_m: float = 4.0

    def to_dict(self) -> dict[str, object]:
        return {
            "width": self.width,
            "height": self.height,
            "fov_deg": self.fov_deg,
            "eye": list(self.eye),
            "target": list(self.target),
            "up": list(self.up),
            "table_plane_z": self.table_plane_z,
        }


@dataclass(frozen=True)
class GripperConfig:
    """Limits for the interchangeable parallel-jaw and three-finger grippers."""

    parallel_min_opening_m: float = 0.0
    parallel_max_opening_m: float = 0.085
    parallel_force_n: float = 40.0
    three_finger_min_opening_m: float = 0.0
    three_finger_max_opening_m: float = 0.085
    three_finger_force_n: float = 15.0


@dataclass(frozen=True)
class RobotSpec:
    """Definition of the EdgeGrip Industrial Arm V2 from ``robot.json``."""

    name: str
    payload_target_kg: float
    dimensions_m: dict[str, float]
    joint_names: tuple[str, ...]
    joint_limits_rad: tuple[tuple[float, float], ...]
    physics: PhysicsConfig

    @property
    def payload_validated(self) -> bool:
        """The 2 kg figure is a design target, not a validated rating."""

        return False

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "dof": len(self.joint_names),
            "joint_names": list(self.joint_names),
            "joint_limits_rad": [list(limit) for limit in self.joint_limits_rad],
            "joint_limits_deg": [
                [round(math.degrees(low), 2), round(math.degrees(high), 2)]
                for low, high in self.joint_limits_rad
            ],
            "dimensions_m": dict(self.dimensions_m),
            "payload_target_kg": self.payload_target_kg,
            "payload_validated": self.payload_validated,
            "payload_note": (
                "2 kg is a design target; it has not been validated by a "
                "dedicated payload test."
            ),
        }


@lru_cache(maxsize=1)
def load_robot_spec() -> RobotSpec:
    """Load and validate the V2 arm specification from ``robot.json``."""

    try:
        payload = json.loads(ROBOT_CONFIG_PATH.read_text(encoding="utf-8"))
    except OSError as exc:
        raise SimulationConfigError(
            f"cannot read robot configuration {ROBOT_CONFIG_PATH}: {exc}"
        ) from exc
    except json.JSONDecodeError as exc:
        raise SimulationConfigError(
            f"robot configuration is not valid JSON: {exc}"
        ) from exc

    joint_names = tuple(str(name) for name in payload.get("joint_names", ()))
    raw_limits = payload.get("joint_limits_degrees", ())
    if len(joint_names) != 6 or len(raw_limits) != 6:
        raise SimulationConfigError("robot configuration must define six joints")
    limits_rad = tuple(
        (math.radians(float(low)), math.radians(float(high)))
        for low, high in raw_limits
    )
    physics_payload = payload.get("physics", {})
    physics = PhysicsConfig(
        time_step_s=float(physics_payload.get("time_step", 1.0 / 240.0)),
        solver_iterations=int(physics_payload.get("solver_iterations", 100)),
        gravity=tuple(
            float(value) for value in physics_payload.get("gravity", (0.0, 0.0, -9.81))
        ),
    )
    return RobotSpec(
        name=str(payload.get("name", "EdgeGrip Industrial Arm V2")),
        payload_target_kg=float(payload.get("payload_target_kg", 2.0)),
        dimensions_m={
            str(key): float(value)
            for key, value in dict(payload.get("dimensions_m", {})).items()
        },
        joint_names=joint_names,
        joint_limits_rad=limits_rad,
        physics=physics,
    )


@dataclass(frozen=True)
class SimulationConfig:
    """Complete configuration of one simulated V2 workcell."""

    robot: RobotSpec = field(default_factory=load_robot_spec)
    physics: PhysicsConfig = field(default_factory=PhysicsConfig)
    camera: CameraConfig = field(default_factory=CameraConfig)
    grippers: GripperConfig = field(default_factory=GripperConfig)
    # Base sits on a pedestal at the back edge of the 0.90 x 0.60 m table.
    base_position: tuple[float, float, float] = (0.0, 0.42, 0.75)
    table_top_z: float = 0.75
    table_half_extents: tuple[float, float] = (0.45, 0.30)
    pedestal_center: tuple[float, float] = (0.0, 0.42)
    pedestal_half_extents: tuple[float, float] = (0.09, 0.12)
    tray_center: tuple[float, float] = (0.0, 0.11)
    tray_half_extents: tuple[float, float] = (0.32, 0.19)
    tool_tip_offset_m: float = 0.085
    default_tool: str = "parallel"

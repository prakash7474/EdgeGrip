"""EdgeGrip Simulation V2: PyBullet six-axis industrial arm simulation.

This is the single authoritative simulation implementation for EdgeGrip.
"""

from __future__ import annotations

from .config import (
    ARM_URDF,
    GRIPPER_URDFS,
    CameraConfig,
    SimulationConfig,
    load_robot_spec,
)
from .engine import SimulationEngine

__version__ = "2.0.0"

__all__ = [
    "ARM_URDF",
    "GRIPPER_URDFS",
    "CameraConfig",
    "SimulationConfig",
    "SimulationEngine",
    "load_robot_spec",
    "__version__",
]

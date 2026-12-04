"""EdgeGrip Robot Lab: perception-driven robotic tool picking in simulation.

This package is simulation-only. It reuses the M1 Grounding DINO detector and
never commands physical actuators. The public entry point is
:class:`edgegrip.robot_lab.engine.RobotLabEngine`; see ``docs/robot_lab/``.
"""

from __future__ import annotations

from .config import LabConfig, load_lab_config
from .types import AutonomyMode, LifecycleState, PerceptionSource, TaskState

__version__ = "1.0.0"

__all__ = [
    "LabConfig",
    "load_lab_config",
    "AutonomyMode",
    "LifecycleState",
    "PerceptionSource",
    "TaskState",
]

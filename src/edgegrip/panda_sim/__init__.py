"""Franka Emika Panda 7-DOF manipulation simulation for EdgeGrip.

This package is a self-contained, physics-based simulation subsystem. It loads
the real Panda URDF shipped with ``pybullet_data``, discovers the joints at
runtime, and exposes joint, Cartesian, gripper, RGB-D perception, motion
planning, grasp and autonomous pick-and-place services.

It is simulation only: no hardware actuator is ever commanded. PyBullet is
imported lazily so the rest of the EdgeGrip console keeps working on machines
without a usable PyBullet build.

Public entry points::

    from edgegrip.panda_sim import PandaSimConfig, load_config
    from edgegrip.panda_sim.engine import PandaSimEngine
"""

from __future__ import annotations

from .config import PandaSimConfig, WorkspaceBounds, load_config

__all__ = ["PandaSimConfig", "WorkspaceBounds", "load_config"]
__version__ = "1.0.0"

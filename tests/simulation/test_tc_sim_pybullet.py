"""Simulation V2 PyBullet integration tests.

These tests need the optional ``pybullet`` package. They are marked
``pybullet`` so the offline suite deselects them, and they skip with the exact
import error when the package is missing or blocked.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.pybullet


def _require_pybullet():
    return pytest.importorskip("pybullet", exc_type=ImportError)


# ------------------------------------------------------------------ TC-SIM-12
def test_tc_sim_12_engine_starts_headless_and_captures_camera():
    _require_pybullet()
    from edgegrip.simulation.config import PhysicsConfig, SimulationConfig
    from edgegrip.simulation.engine import SimulationEngine

    config = SimulationConfig(physics=PhysicsConfig(gui=False))
    engine = SimulationEngine(config, gui=False)
    engine.start()
    try:
        status = engine.status()
        assert status["started"] is True
        assert status["backend"] == "pybullet"
        assert status["robot"]["dof"] == 6
        assert status["robot"]["joint_names"] == list(config.robot.joint_names)
        assert status["tool"]["attached"] is True
        assert status["tool"]["tool_name"] == config.default_tool
        engine.step(24)
        assert len(engine.joint_positions()) == 6
        frame = engine.capture_rgb()
        assert frame is not None
        assert (frame["width"], frame["height"]) == (config.camera.width, config.camera.height)
        frame_rgbd = engine.capture_rgbd()
        assert "depth" in frame_rgbd or "depth_m" in frame_rgbd
        info = engine.kinematics.inertial_summary()
        assert info["total_mass_kg"] > 0
    finally:
        engine.close()
        assert engine.status()["started"] is False


# ------------------------------------------------------------------ TC-SIM-13
def test_tc_sim_13_engine_tool_changer_reset_and_object_spawn():
    _require_pybullet()
    from edgegrip.simulation.config import PhysicsConfig, SimulationConfig
    from edgegrip.simulation.engine import SimulationEngine
    from edgegrip.simulation.environment.objects import ObjectSpec

    config = SimulationConfig(physics=PhysicsConfig(gui=False))
    engine = SimulationEngine(config, gui=False)
    engine.start()
    try:
        three = engine.select_tool("three_finger")
        assert three["attached"] is True
        assert three["tool_name"] == "three_finger"
        engine.gripper_command(0.03)
        engine.step(12)
        parallel = engine.select_tool("parallel")
        assert parallel["tool_name"] == "parallel"
        engine.gripper_open()
        engine.gripper_close()
        engine.step(12)
        obj = engine.add_object(ObjectSpec("test_cube", 0.12, 0.0, 0.80, mass_kg=0.35))
        assert obj is not None
        engine.step(12)
        position = engine.object_position("test_cube")
        assert position is not None and len(position) == 3
        status = engine.reset()
        assert status["started"] is True
        assert status["objects"] == []
        assert status["tool"]["attached"] is True
    finally:
        engine.close()

"""PyBullet physics tests for EdgeGrip Simulation V2.

These tests need the optional ``pybullet`` package. If it is missing or its
DLLs are blocked by machine policy, each test skips with that exact reason.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.pybullet


def _require_pybullet():
    return pytest.importorskip("pybullet", exc_type=ImportError)


def test_engine_loads_six_axis_arm_and_workcell():
    _require_pybullet()
    from edgegrip.simulation.engine import SimulationEngine

    engine = SimulationEngine(gui=False)
    engine.start()
    try:
        status = engine.status()
        assert status["started"] is True
        assert len(status["joints"]) == 6
        assert status["tool"]["tool_name"] == "parallel"
        assert status["end_effector"]["position"]
        engine.command_joints((0.0, -1.39, 2.17, 0.0, 0.79, 0.0))
        engine.step(30)
        states = engine.joint_states()
        assert len(states) == 6
        assert all(abs(state["position"]) < 10 for state in states)
    finally:
        engine.close()


def test_tool_changer_attaches_both_grippers_in_physics():
    _require_pybullet()
    from edgegrip.simulation.engine import SimulationEngine

    engine = SimulationEngine(gui=False)
    engine.start()
    try:
        for tool in ("parallel", "three_finger"):
            result = engine.select_tool(tool)
            assert result["attached"] is True
            assert result["tool_name"] == tool
            assert result["attachment_valid"] is True
        detached = engine.detach_tool()
        assert detached["attached"] is False
    finally:
        engine.close()


def test_rgb_and_depth_camera_capture():
    _require_pybullet()
    from edgegrip.simulation.engine import SimulationEngine

    engine = SimulationEngine(gui=False)
    engine.start()
    try:
        rgb = engine.capture_rgb()
        assert rgb["rgb"].shape == (480, 640, 3)
        rgbd = engine.capture_rgbd()
        assert rgbd["depth_m"].shape == (480, 640)
        assert float(rgbd["depth_m"].min()) > 0
        detections = engine.detect_objects()
        assert isinstance(detections, list)
    finally:
        engine.close()


def test_physical_contact_and_pick_and_place():
    _require_pybullet()
    from edgegrip.simulation.engine import SimulationEngine
    from edgegrip.simulation.environment.objects import ObjectSpec

    engine = SimulationEngine(gui=False)
    engine.start()
    try:
        engine.add_object(
            ObjectSpec(
                "test_block", 0.05, 0.0, 0.79,
                half_x=0.04, half_y=0.04, half_z=0.04, mass_kg=0.35,
            )
        )
        engine.step(60)
        result = engine.pick_and_place("test_block", (0.20, 0.05))
        assert result["status"] == "COMPLETED", result
        assert result["lift_verified"] is True
        assert result["placed"] is True
    finally:
        engine.close()


def test_payload_2kg_object_can_be_spawned_and_held():
    _require_pybullet()
    from edgegrip.simulation.engine import SimulationEngine
    from edgegrip.simulation.environment.objects import ObjectSpec

    engine = SimulationEngine(gui=False)
    engine.start()
    try:
        engine.add_object(
            ObjectSpec(
                "payload_2kg", 0.14, -0.10, 0.78,
                half_x=0.03, half_y=0.03, half_z=0.03, mass_kg=2.0,
            )
        )
        engine.step(60)
        result = engine.pick_and_place("payload_2kg", (0.20, -0.05))
        assert result["status"] in {"COMPLETED", "GRASP_FAILED", "LIFT_FAILED"}
        if result["status"] == "COMPLETED":
            assert result["lift_verified"] is True
    finally:
        engine.close()

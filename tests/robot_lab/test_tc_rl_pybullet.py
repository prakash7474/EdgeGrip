"""PyBullet integration for Robot Lab (separate from the offline mock tests).

These tests require the optional ``pybullet`` package and are marked ``pybullet``
so the normal offline suite deselects them. If the package is missing or its
DLLs are blocked, each test skips with that exact reason; it is never reported
as passing.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.pybullet


def _require_pybullet():
    # A blocked DLL surfaces as ImportError, not ModuleNotFoundError.
    return pytest.importorskip("pybullet", exc_type=ImportError)


def test_tc_rl_32_pybullet_arm_loads_drives_and_renders():
    _require_pybullet()
    from edgegrip.robot_lab.config import LabConfig
    from edgegrip.robot_lab.pybullet_backend import ARM_JOINT_NAMES, PyBulletBackend

    config = LabConfig(gui=False)
    backend = PyBulletBackend(config)
    backend.connect()
    try:
        assert backend.status()["physics"] is True
        assert backend.status()["joint_count"] == 6
        assert set(ARM_JOINT_NAMES) <= backend.arm_joints.keys()
        assert len(ARM_JOINT_NAMES) == 6

        backend.command_joints(config.arm.home_joints)
        backend.step(24)
        joints = backend.get_joint_positions()
        assert len(joints) == 6
        assert all(abs(value) < 10 for value in joints)

        tool = backend.set_tool("three_finger")
        assert tool["tool_name"] == "three_finger"
        tool = backend.set_tool("parallel")
        assert tool["tool_name"] == "parallel"
        backend.command_fingers(config.hand.open_position_m)
        backend.step(24)
        assert backend.finger_contacts() >= 0
        assert backend.object_height_near(0.005, 0.045) is not None

        image = backend.render_frame()
        assert image.size == (config.camera.width, config.camera.height)
        scene = backend.scene()
        assert scene["ground_truth"] is True
        assert len(scene["objects"]) == 6
    finally:
        backend.close()


def test_tc_rl_33_pybullet_reset_rebuilds_the_scene():
    _require_pybullet()
    from edgegrip.robot_lab.config import LabConfig
    from edgegrip.robot_lab.pybullet_backend import PyBulletBackend

    backend = PyBulletBackend(LabConfig(gui=False))
    backend.connect()
    try:
        backend.reset()
        assert backend.client_id >= 0
        assert set(backend.tool_bodies) == {
            "screwdriver", "wrench", "hammer", "pliers",
            "adjustable_wrench", "spanner",
        }
    finally:
        backend.close()

"""Parallel-jaw gripper: width control, contacts and physical grasp."""

from __future__ import annotations

import math

import pybullet as p
import pytest

from edgegrip.panda_sim.errors import SafetyViolation


def test_open_and_close_width(engine):
    engine.gripper_open()
    assert engine.gripper.width_m() > 0.07
    engine.gripper.set_width(0.04)
    assert math.isclose(engine.gripper.width_m(), 0.04, abs_tol=0.003)
    engine.gripper.set_width(0.075)


def test_width_out_of_range_rejected(engine):
    with pytest.raises(SafetyViolation):
        engine.gripper.set_width(0.2)


def test_constraint_attachment_disabled_by_default(engine):
    item = engine.spawn_object("cube", position=(0.45, -0.08, 0.42))
    with pytest.raises(SafetyViolation):
        engine.gripper.attach_constraint(item.body_id)


def test_physical_grasp_and_contact(scene):
    engine = scene
    cube = engine.objects.get("red_cube")
    orientation = p.getQuaternionFromEuler([math.pi, 0.0, 0.0])
    engine.gripper.open()
    result = engine.move_cartesian(
        (0.45, -0.08, 0.56), orientation, ignore_bodies={cube.body_id}
    )
    assert result.ok, result.message
    result = engine.move_cartesian(
        (0.45, -0.08, 0.435), orientation, ignore_bodies={cube.body_id}
    )
    assert result.ok, result.message
    engine.gripper.close(object_id=cube.body_id)
    verification = engine.gripper.verify_grasp(cube.body_id)
    assert verification.grasped, verification.reason
    assert verification.left_contacts > 0
    assert verification.right_contacts > 0
    assert engine.gripper.contacts(cube.body_id) >= 2

    engine.objects.refresh()
    start_z = engine.objects.get("red_cube").position[2]
    result = engine.move_cartesian(
        (0.45, -0.08, 0.50), orientation, ignore_bodies={cube.body_id}
    )
    assert result.ok, result.message
    engine.manager.step(90)
    engine.objects.refresh()
    lifted_z = engine.objects.get("red_cube").position[2]
    assert lifted_z - start_z > 0.03, (start_z, lifted_z)
    assert engine.gripper.verify_grasp(cube.body_id).grasped

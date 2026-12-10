"""URDF loading and runtime joint discovery."""

from __future__ import annotations

import math

from edgegrip.panda_sim.robot.loader import (
    EXPECTED_ARM_JOINTS,
    EXPECTED_EE_LINK,
    EXPECTED_FINGER_JOINTS,
)


def test_pybullet_connection(engine):
    assert engine.manager.connected
    assert not engine.config.gui
    assert engine.manager.state()["mode"] == "DIRECT"


def test_robot_loads_with_seven_arm_joints(engine):
    robot = engine.robot
    assert robot is not None
    assert len(robot.arm_joint_indices) == 7
    names = [robot.joints[index].name for index in robot.arm_joint_indices]
    assert names == list(EXPECTED_ARM_JOINTS)


def test_gripper_joints_discovered(engine):
    finger_names = [
        engine.robot.joints[index].name
        for index in engine.robot.finger_joint_indices
    ]
    assert finger_names == list(EXPECTED_FINGER_JOINTS)
    for index in engine.robot.finger_joint_indices:
        assert engine.robot.joints[index].is_prismatic
        assert math.isclose(engine.robot.joints[index].upper, 0.04, abs_tol=1e-6)


def test_end_effector_link_resolved(engine):
    robot = engine.robot
    assert robot.link_indices[EXPECTED_EE_LINK] == robot.ee_link_index
    assert robot.hand_link_index > 0
    assert len(robot.finger_link_indices) == 2


def test_joint_limits_and_limits_are_not_guessed(engine):
    for index in engine.robot.arm_joint_indices:
        spec = engine.robot.joints[index]
        assert spec.lower < spec.upper
        assert spec.max_force > 0
        assert spec.max_velocity > 0
    # Panda joint 4 has an asymmetric range; the value must come from the URDF.
    joint4 = engine.robot.joint("panda_joint4")
    assert math.isclose(joint4.upper, 0.0, abs_tol=1e-6)


def test_home_pose_settles(engine):
    joints = engine.joint_controller.positions()
    for actual, target in zip(joints, engine.config.home_joints):
        assert abs(actual - target) < 0.05


def test_robot_metadata_reports_validation(engine):
    payload = engine.robot.to_dict()
    assert payload["validated"] is True
    assert payload["dof"] == 7
    assert len(payload["fixed_joints"]) >= 3

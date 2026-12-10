"""Forward kinematics and frame conventions."""

from __future__ import annotations

import math

import numpy as np

from edgegrip.panda_sim.robot.kinematics import (
    pose_matrix,
    quat_from_matrix,
    rotation_distance,
)


def test_forward_kinematics_matches_link_state(engine):
    pose = engine.kinematics.get_end_effector_pose()
    state = engine.manager.p.getLinkState(
        engine.robot.body_id,
        engine.robot.ee_link_index,
        computeForwardKinematics=True,
        physicsClientId=engine.manager.client_id,
    )
    assert math.dist(pose.position, state[4]) < 1e-9
    assert rotation_distance(pose.orientation, state[5]) < 1e-9


def test_pose_matrix_and_quaternion_roundtrip():
    position = (0.1, -0.2, 0.3)
    orientation = (0.0, 0.0, math.sin(math.pi / 4), math.cos(math.pi / 4))
    matrix = pose_matrix(position, orientation)
    assert np.allclose(matrix[:3, 3], position)
    recovered = quat_from_matrix(matrix[:3, :3])
    assert rotation_distance(orientation, recovered) < 1e-9


def test_base_frame_transform(engine):
    world = engine.kinematics.get_end_effector_pose()
    local = engine.kinematics.get_end_effector_pose_base_frame()
    base_z = engine.robot.base_position[2]
    assert math.isclose(local.position[2], world.position[2] - base_z, abs_tol=1e-6)
    origin = engine.kinematics.world_point_in_base(0.0, 0.0, base_z)
    assert math.isclose(origin[2], 0.0, abs_tol=1e-6)


def test_joint_velocity_readback(engine):
    velocities = engine.kinematics.get_joint_velocities()
    assert len(velocities) == 7
    assert all(abs(value) < 0.2 for value in velocities)


def test_pose_error_reports_position_and_orientation(engine):
    pose = engine.kinematics.get_end_effector_pose()
    error, angle = engine.kinematics.pose_error(pose.position, pose.orientation)
    assert error < 1e-6
    assert angle < 1e-6
    error, _ = engine.kinematics.pose_error(
        (pose.position[0] + 0.05, pose.position[1], pose.position[2])
    )
    assert abs(error - 0.05) < 1e-6

"""Forward kinematics and coordinate-frame helpers.

Conventions
-----------
* World frame is PyBullet's frame: metres, Z up.
* The robot base frame has the same axes as world but its origin is the Panda
  base body origin (the URDF base link, bolted to the pedestal).
* Quaternions are ``[x, y, z, w]`` everywhere, matching PyBullet.
* Rotation matrices are 4x4 homogeneous, world-from-frame.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .loader import PandaRobotConfig


@dataclass(frozen=True)
class Pose:
    position: tuple[float, float, float]
    orientation: tuple[float, float, float, float]

    def to_dict(self) -> dict[str, object]:
        return {
            "position": {"x": round(self.position[0], 5), "y": round(self.position[1], 5), "z": round(self.position[2], 5)},
            "orientation": {
                "x": round(self.orientation[0], 6),
                "y": round(self.orientation[1], 6),
                "z": round(self.orientation[2], 6),
                "w": round(self.orientation[3], 6),
            },
        }


def pose_matrix(position, orientation) -> np.ndarray:
    """Build a homogeneous transform from a position and [x,y,z,w] quaternion."""

    x, y, z, w = (float(value) for value in orientation)
    norm = math.sqrt(x * x + y * y + z * z + w * w)
    if norm == 0.0:
        raise ValueError("zero-length quaternion")
    x, y, z, w = x / norm, y / norm, z / norm, w / norm
    matrix = np.eye(4)
    matrix[:3, :3] = [
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ]
    matrix[:3, 3] = [float(position[0]), float(position[1]), float(position[2])]
    return matrix


def quat_from_matrix(matrix) -> tuple[float, float, float, float]:
    """Convert a 3x3 rotation matrix to an [x, y, z, w] quaternion."""

    m = np.asarray(matrix, dtype=np.float64)
    trace = float(np.trace(m))
    if trace > 0.0:
        scale = math.sqrt(trace + 1.0) * 2.0
        w = 0.25 * scale
        x = (m[2, 1] - m[1, 2]) / scale
        y = (m[0, 2] - m[2, 0]) / scale
        z = (m[1, 0] - m[0, 1]) / scale
    elif m[0, 0] > m[1, 1] and m[0, 0] > m[2, 2]:
        scale = math.sqrt(1.0 + m[0, 0] - m[1, 1] - m[2, 2]) * 2.0
        w = (m[2, 1] - m[1, 2]) / scale
        x = 0.25 * scale
        y = (m[0, 1] + m[1, 0]) / scale
        z = (m[0, 2] + m[2, 0]) / scale
    elif m[1, 1] > m[2, 2]:
        scale = math.sqrt(1.0 + m[1, 1] - m[0, 0] - m[2, 2]) * 2.0
        w = (m[0, 2] - m[2, 0]) / scale
        x = (m[0, 1] + m[1, 0]) / scale
        y = 0.25 * scale
        z = (m[1, 2] + m[2, 1]) / scale
    else:
        scale = math.sqrt(1.0 + m[2, 2] - m[0, 0] - m[1, 1]) * 2.0
        w = (m[1, 0] - m[0, 1]) / scale
        x = (m[0, 2] + m[2, 0]) / scale
        y = (m[1, 2] + m[2, 1]) / scale
        z = 0.25 * scale
    norm = math.sqrt(x * x + y * y + z * z + w * w) or 1.0
    return x / norm, y / norm, z / norm, w / norm


def rotation_distance(q1, q2) -> float:
    """Shortest angular distance between two quaternions, radians."""

    a = np.asarray(q1, dtype=np.float64)
    b = np.asarray(q2, dtype=np.float64)
    a = a / np.linalg.norm(a)
    b = b / np.linalg.norm(b)
    dot = float(np.clip(abs(np.dot(a, b)), -1.0, 1.0))
    return 2.0 * math.acos(dot)


def quat_to_euler_deg(orientation) -> tuple[float, float, float]:
    import pybullet as p

    euler = p.getEulerFromQuaternion(list(orientation))
    return tuple(round(math.degrees(value), 3) for value in euler)  # type: ignore[return-value]


def quat_from_euler_deg(roll: float, pitch: float, yaw: float):
    import pybullet as p

    return p.getQuaternionFromEuler(
        [math.radians(roll), math.radians(pitch), math.radians(yaw)]
    )


class Kinematics:
    """Forward kinematics backed by the physics server's link states."""

    def __init__(self, manager, robot: PandaRobotConfig) -> None:
        self.manager = manager
        self.robot = robot

    @property
    def p(self):
        return self.manager.p

    @property
    def cid(self) -> int:
        return self.manager.client_id

    # ------------------------------------------------------------- read-back
    def get_joint_positions(self) -> list[float]:
        return [
            float(self.p.getJointState(self.robot.body_id, index, physicsClientId=self.cid)[0])
            for index in self.robot.arm_joint_indices
        ]

    def get_joint_velocities(self) -> list[float]:
        return [
            float(self.p.getJointState(self.robot.body_id, index, physicsClientId=self.cid)[1])
            for index in self.robot.arm_joint_indices
        ]

    def get_link_pose(self, link_index: int) -> Pose:
        state = self.p.getLinkState(
            self.robot.body_id,
            link_index,
            computeForwardKinematics=True,
            physicsClientId=self.cid,
        )
        return Pose(
            position=tuple(float(value) for value in state[4]),  # type: ignore[arg-type]
            orientation=tuple(float(value) for value in state[5]),  # type: ignore[arg-type]
        )

    def get_link_pose_base_frame(self, link_index: int) -> Pose:
        pose = self.get_link_pose(link_index)
        base_pos, base_orn = self.robot.base_position, self.robot.base_orientation
        base_inverse = np.linalg.inv(pose_matrix(base_pos, base_orn))
        local = base_inverse @ pose_matrix(pose.position, pose.orientation)
        quaternion = quat_from_matrix(local[:3, :3])
        return Pose(
            position=tuple(float(value) for value in local[:3, 3]),  # type: ignore[arg-type]
            orientation=tuple(float(value) for value in quaternion),  # type: ignore[arg-type]
        )

    # ------------------------------------------------------------ end effector
    def get_end_effector_pose(self) -> Pose:
        return self.get_link_pose(self.robot.ee_link_index)

    def get_end_effector_pose_base_frame(self) -> Pose:
        return self.get_link_pose_base_frame(self.robot.ee_link_index)

    def get_end_effector_position(self) -> tuple[float, float, float]:
        return self.get_end_effector_pose().position

    def get_end_effector_orientation(self) -> tuple[float, float, float, float]:
        return self.get_end_effector_pose().orientation

    def get_end_effector_matrix(self) -> np.ndarray:
        pose = self.get_end_effector_pose()
        return pose_matrix(pose.position, pose.orientation)

    # --------------------------------------------------------- analytic check
    def forward_kinematics(self, joints) -> Pose:
        """FK for an arbitrary joint vector without stepping physics.

        The arm joints are temporarily reset to the requested values to read
        the link transform, then restored exactly. This is used to validate IK
        solutions before they are commanded; it is not a control path.
        """

        values = [float(value) for value in joints]
        if len(values) != 7:
            raise ValueError("forward_kinematics expects seven arm joints")
        saved = []
        for index in self.robot.arm_joint_indices:
            position, velocity, _, _ = self.p.getJointState(
                self.robot.body_id, index, physicsClientId=self.cid
            )
            saved.append((index, float(position), float(velocity)))
        try:
            for index, value in zip(self.robot.arm_joint_indices, values):
                self.p.resetJointState(
                    self.robot.body_id, index, value, 0.0, physicsClientId=self.cid
                )
            return self.get_end_effector_pose()
        finally:
            for index, position, velocity in saved:
                self.p.resetJointState(
                    self.robot.body_id, index, position, velocity, physicsClientId=self.cid
                )

    def pose_error(
        self,
        target_position,
        target_orientation=None,
        *,
        joints=None,
    ) -> tuple[float, float]:
        """Position (m) and orientation (rad) error at the current or given joints."""

        if joints is None:
            pose = self.get_end_effector_pose()
        else:
            pose = self.forward_kinematics(joints)
        position_error = float(
            np.linalg.norm(np.asarray(target_position) - np.asarray(pose.position))
        )
        orientation_error = 0.0
        if target_orientation is not None:
            orientation_error = rotation_distance(pose.orientation, target_orientation)
        return position_error, orientation_error

    # ---------------------------------------------------------------- helpers
    def base_pose(self) -> Pose:
        return Pose(self.robot.base_position, self.robot.base_orientation)

    def world_point_in_base(self, x: float, y: float, z: float) -> tuple[float, float, float]:
        inverse = np.linalg.inv(
            pose_matrix(self.robot.base_position, self.robot.base_orientation)
        )
        point = inverse @ np.array([x, y, z, 1.0])
        return float(point[0]), float(point[1]), float(point[2])

    def state(self) -> dict[str, object]:
        pose = self.get_end_effector_pose()
        base_pose = self.get_end_effector_pose_base_frame()
        return {
            "joint_positions_rad": [round(value, 6) for value in self.get_joint_positions()],
            "joint_velocities_rad_s": [round(value, 6) for value in self.get_joint_velocities()],
            "end_effector_world": pose.to_dict(),
            "end_effector_base": base_pose.to_dict(),
            "euler_deg": quat_to_euler_deg(pose.orientation),
            "base_position": [round(value, 5) for value in self.robot.base_position],
        }

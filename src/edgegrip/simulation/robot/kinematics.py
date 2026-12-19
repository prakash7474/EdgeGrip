"""Independent forward kinematics and Jacobian for the V2 six-axis arm.

The model is derived directly from the URDF joint chain. It does not call
PyBullet, so the same kinematics is used by planning, tests and the
Robot Lab backend.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .loader import JointSpec, RobotModel, load_arm_model


def rotation_rpy(roll: float, pitch: float, yaw: float) -> np.ndarray:
    cr, sr = math.cos(roll), math.sin(roll)
    cp, sp = math.cos(pitch), math.sin(pitch)
    cy, sy = math.cos(yaw), math.sin(yaw)
    rx = np.array([[1, 0, 0], [0, cr, -sr], [0, sr, cr]], dtype=float)
    ry = np.array([[cp, 0, sp], [0, 1, 0], [-sp, 0, cp]], dtype=float)
    rz = np.array([[cy, -sy, 0], [sy, cy, 0], [0, 0, 1]], dtype=float)
    return rz @ ry @ rx


def rotation_axis_angle(axis: np.ndarray, angle: float) -> np.ndarray:
    axis = np.asarray(axis, dtype=float)
    norm = np.linalg.norm(axis)
    if norm < 1e-12:
        return np.eye(3)
    x, y, z = axis / norm
    c, s = math.cos(angle), math.sin(angle)
    t = 1.0 - c
    return np.array(
        [
            [t * x * x + c, t * x * y - s * z, t * x * z + s * y],
            [t * x * y + s * z, t * y * y + c, t * y * z - s * x],
            [t * x * z - s * y, t * y * z + s * x, t * z * z + c],
        ],
        dtype=float,
    )


def transform(rotation: np.ndarray, translation) -> np.ndarray:
    matrix = np.eye(4)
    matrix[:3, :3] = rotation
    matrix[:3, 3] = np.asarray(translation, dtype=float)
    return matrix


def origin_transform(joint: JointSpec) -> np.ndarray:
    return transform(rotation_rpy(*joint.rpy), joint.origin.to_tuple())


def downward_orientation(yaw: float = 0.0) -> np.ndarray:
    """Rotation with tool +X pointing straight down and finger axis in XY."""

    c, s = math.cos(yaw), math.sin(yaw)
    x = np.array([0.0, 0.0, -1.0])
    y = np.array([-s, c, 0.0])
    z = np.cross(x, y)
    return np.column_stack([x, y, z])


def rotation_error(target: np.ndarray, current: np.ndarray) -> np.ndarray:
    """Small-angle rotation vector that rotates ``current`` toward ``target``."""

    delta = target @ current.T
    trace = float(np.trace(delta))
    cosine = max(-1.0, min(1.0, (trace - 1.0) / 2.0))
    angle = math.acos(cosine)
    if angle < 1e-8:
        return np.zeros(3)
    if abs(math.pi - angle) < 1e-4:
        axis = np.array(
            [
                math.sqrt(max(0.0, (delta[0, 0] + 1.0) / 2.0)),
                math.sqrt(max(0.0, (delta[1, 1] + 1.0) / 2.0)),
                math.sqrt(max(0.0, (delta[2, 2] + 1.0) / 2.0)),
            ]
        )
        return axis * angle
    axis = np.array(
        [delta[2, 1] - delta[1, 2], delta[0, 2] - delta[2, 0], delta[1, 0] - delta[0, 1]]
    ) / (2.0 * math.sin(angle))
    return axis * angle


@dataclass
class ForwardResult:
    joints: tuple[float, ...]
    frames: dict[str, np.ndarray]
    flange: np.ndarray
    tip: np.ndarray

    @property
    def flange_position(self) -> tuple[float, float, float]:
        return tuple(float(v) for v in self.flange[:3, 3])

    @property
    def tip_position(self) -> tuple[float, float, float]:
        return tuple(float(v) for v in self.tip[:3, 3])

    @property
    def flange_rotation(self) -> np.ndarray:
        return self.flange[:3, :3].copy()

    def to_dict(self) -> dict:
        return {
            "joints": list(self.joints),
            "position": self.flange_position,
            "orientation": matrix_to_quaternion(self.flange[:3, :3]),
            "flange_position": self.flange_position,
            "flange_quaternion": matrix_to_quaternion(self.flange[:3, :3]),
            "tip_position": self.tip_position,
            "tip_quaternion": matrix_to_quaternion(self.tip[:3, :3]),
        }


def matrix_to_quaternion(rotation: np.ndarray) -> tuple[float, float, float, float]:
    """Convert a 3x3 rotation matrix to a (x, y, z, w) quaternion."""

    m = rotation
    trace = float(m[0, 0] + m[1, 1] + m[2, 2])
    if trace > 0:
        s = math.sqrt(trace + 1.0) * 2.0
        w = 0.25 * s
        x = (m[2, 1] - m[1, 2]) / s
        y = (m[0, 2] - m[2, 0]) / s
        z = (m[1, 0] - m[0, 1]) / s
    elif m[0, 0] > m[1, 1] and m[0, 0] > m[2, 2]:
        s = math.sqrt(1.0 + m[0, 0] - m[1, 1] - m[2, 2]) * 2.0
        w = (m[2, 1] - m[1, 2]) / s
        x = 0.25 * s
        y = (m[0, 1] + m[1, 0]) / s
        z = (m[0, 2] + m[2, 0]) / s
    elif m[1, 1] > m[2, 2]:
        s = math.sqrt(1.0 + m[1, 1] - m[0, 0] - m[2, 2]) * 2.0
        w = (m[0, 2] - m[2, 0]) / s
        x = (m[0, 1] + m[1, 0]) / s
        y = 0.25 * s
        z = (m[1, 2] + m[2, 1]) / s
    else:
        s = math.sqrt(1.0 + m[2, 2] - m[0, 0] - m[1, 1]) * 2.0
        w = (m[1, 0] - m[0, 1]) / s
        x = (m[0, 2] + m[2, 0]) / s
        y = (m[1, 2] + m[2, 1]) / s
        z = 0.25 * s
    norm = math.sqrt(x * x + y * y + z * z + w * w)
    return x / norm, y / norm, z / norm, w / norm


def quaternion_to_matrix(quaternion) -> np.ndarray:
    x, y, z, w = quaternion
    return np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ],
        dtype=float,
    )


class RobotKinematics:
    """Serial-chain FK/Jacobian for the arm URDF."""

    def __init__(
        self,
        model: RobotModel | None = None,
        base_position: tuple[float, float, float] = (0.0, 0.0, 0.0),
        tool_length: float = 0.085,
    ) -> None:
        self.model = model or load_arm_model()
        self.base_position = tuple(float(v) for v in base_position)
        self.tool_length = float(tool_length)
        self.chain = list(getattr(self.model, "full_chain", None) or self.model.chain)
        self.joint_names = tuple(j.name for j in self.chain if j.joint_type == "revolute")
        if len(self.joint_names) != 6:
            raise ValueError(f"expected six revolute joints, found {len(self.joint_names)}")
        self.lower_limits = tuple(
            j.lower if j.lower is not None else -math.pi for j in self.chain if j.joint_type == "revolute"
        )
        self.upper_limits = tuple(
            j.upper if j.upper is not None else math.pi for j in self.chain if j.joint_type == "revolute"
        )
        self.effort_limits = tuple(
            j.effort if j.effort is not None else 0.0 for j in self.chain if j.joint_type == "revolute"
        )
        self.velocity_limits = tuple(
            j.velocity if j.velocity is not None else 0.0 for j in self.chain if j.joint_type == "revolute"
        )

    def validate_joints(self, joints) -> tuple[bool, list[str]]:
        if len(joints) != 6:
            return False, ["exactly six joint values are required"]
        problems: list[str] = []
        for name, value, low, high in zip(self.joint_names, joints, self.lower_limits, self.upper_limits):
            if not math.isfinite(value):
                problems.append(f"{name} is not finite")
            elif not low - 1e-9 <= value <= high + 1e-9:
                problems.append(
                    f"{name}={math.degrees(value):.1f} deg outside "
                    f"[{math.degrees(low):.1f}, {math.degrees(high):.1f}]"
                )
        return not problems, problems

    def clamp_joints(self, joints) -> tuple[float, ...]:
        return tuple(
            min(high, max(low, float(value)))
            for value, low, high in zip(joints, self.lower_limits, self.upper_limits)
        )

    def forward(self, joints) -> ForwardResult:
        joints = tuple(float(v) for v in joints)
        valid, problems = self.validate_joints(joints)
        if len(joints) != 6:
            raise ValueError(problems[0] if problems else "invalid joint vector")
        current = transform(np.eye(3), self.base_position)
        frames: dict[str, np.ndarray] = {"base_link": current.copy()}
        index = 0
        joint_axes: list[tuple[np.ndarray, np.ndarray]] = []
        for joint in self.chain:
            current = current @ origin_transform(joint)
            if joint.joint_type == "revolute":
                local_axis = np.asarray(joint.axis.to_tuple(), dtype=float)
                axis_world = current[:3, :3] @ local_axis
                origin_world = current[:3, 3].copy()
                joint_axes.append((axis_world, origin_world))
                motion = rotation_axis_angle(local_axis, joints[index])
                current = current @ transform(motion, (0, 0, 0))
                index += 1
            frames[joint.child] = current.copy()
            if joint.name in {"J2_shoulder", "J3_elbow", "J4_wrist_roll", "J5_wrist_pitch", "J6_wrist_yaw"}:
                frames[f"{joint.name}_origin"] = current.copy()
        flange = frames.get("tool_flange", current)
        tip = flange @ transform(np.eye(3), (self.tool_length, 0.0, 0.0))
        self._last_axes = joint_axes
        return ForwardResult(joints=joints, frames=frames, flange=flange, tip=tip)

    def jacobian(self, joints, *, at_tip: bool = False) -> np.ndarray:
        result = self.forward(joints)
        point = result.tip[:3, 3] if at_tip else result.flange[:3, 3]
        jac = np.zeros((6, 6), dtype=float)
        for column, (axis, origin) in enumerate(self._last_axes):
            jac[:3, column] = np.cross(axis, point - origin)
            jac[3:, column] = axis
        return jac

    def tip_position(self, joints) -> tuple[float, float, float]:
        return self.forward(joints).tip_position

    def flange_pose(self, joints) -> tuple[tuple[float, float, float], np.ndarray]:
        result = self.forward(joints)
        return result.flange_position, result.flange_rotation

    def inertial_summary(self) -> dict:
        return {
            "total_mass_kg": round(self.model.total_mass_kg, 4),
            "links": {
                name: {
                    "mass_kg": link.inertial.mass,
                    "com_m": link.inertial.origin.to_tuple(),
                    "inertia": link.inertial.inertia_matrix,
                }
                for name, link in self.model.links.items()
            },
        }

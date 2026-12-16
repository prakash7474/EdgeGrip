"""Jacobian-based numerical inverse kinematics.

Damped least-squares is solved against the independent URDF kinematics, with
joint-limit clamping and deterministic multi-start seeds. PyBullet's built-in
IK is not required.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from ..robot.kinematics import (
    RobotKinematics,
    downward_orientation,
    rotation_error,
)

IK_OK = "ok"
IK_UNREACHABLE = "unreachable"
IK_JOINT_LIMIT = "joint_limit"
IK_NOT_CONVERGED = "not_converged"


@dataclass(frozen=True)
class IKResult:
    status: str
    joints: tuple[float, ...] | None
    reason: str = ""
    pos_error: float = 0.0
    rot_error: float = 0.0
    iterations: int = 0
    solutions_tried: int = 0

    @property
    def ok(self) -> bool:
        return self.status == IK_OK and self.joints is not None

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "joints": list(self.joints) if self.joints is not None else None,
            "reason": self.reason,
            "pos_error": round(self.pos_error, 6),
            "rot_error": round(self.rot_error, 6),
            "iterations": self.iterations,
            "solutions_tried": self.solutions_tried,
        }


def _pose_error(
    kinematics: RobotKinematics,
    joints: tuple[float, ...],
    target_position: np.ndarray,
    target_rotation: np.ndarray,
) -> tuple[np.ndarray, float, float]:
    result = kinematics.forward(joints)
    position = result.flange[:3, 3]
    rotation = result.flange[:3, :3]
    pos_vec = target_position - position
    rot_vec = rotation_error(target_rotation, rotation)
    return np.concatenate([pos_vec, rot_vec]), float(np.linalg.norm(pos_vec)), float(np.linalg.norm(rot_vec))


def solve_ik(
    kinematics: RobotKinematics,
    target_position,
    target_rotation,
    *,
    seed: tuple[float, ...] | None = None,
    seeds: list[tuple[float, ...]] | None = None,
    max_iterations: int = 160,
    pos_tolerance: float = 1e-4,
    rot_tolerance: float = 1e-3,
    damping: float = 0.05,
    max_step: float = 0.35,
) -> IKResult:
    """Solve a 6-DOF flange pose with damped least squares."""

    target_position = np.asarray(target_position, dtype=float).reshape(3)
    target_rotation = np.asarray(target_rotation, dtype=float).reshape(3, 3)
    lower = np.asarray(kinematics.lower_limits, dtype=float)
    upper = np.asarray(kinematics.upper_limits, dtype=float)
    if seed is None:
        seed = tuple(
            min(upper[i], max(lower[i], 0.0)) for i in range(6)
        )
    candidates: list[tuple[float, ...]] = [tuple(float(v) for v in seed)]
    if seeds:
        candidates.extend(tuple(float(v) for v in item) for item in seeds)
    # Deterministic restarts for elbow/wrist branches.
    for j2, j3, j5 in ((-0.6, 1.2, 1.2), (-0.8, 0.8, 1.6), (-0.2, 1.6, 0.6), (-1.1, 0.5, 2.0)):
        candidates.append((0.0, j2, j3, 0.0, j5, 0.0))

    tried = 0
    last_pos = float("inf")
    last_rot = float("inf")
    last_iterations = 0
    for start in candidates:
        tried += 1
        joints = np.clip(np.asarray(start, dtype=float), lower + 1e-6, upper - 1e-6)
        for iteration in range(1, max_iterations + 1):
            error, pos_err, rot_err = _pose_error(kinematics, tuple(joints), target_position, target_rotation)
            last_pos, last_rot, last_iterations = pos_err, rot_err, iteration
            if pos_err <= pos_tolerance and rot_err <= rot_tolerance:
                return IKResult(
                    IK_OK,
                    tuple(float(v) for v in joints),
                    "",
                    pos_err,
                    rot_err,
                    iteration,
                    tried,
                )
            jac = kinematics.jacobian(tuple(joints))
            # Weight orientation vs position to keep units comparable.
            weights = np.array([1.0, 1.0, 1.0, 0.35, 0.35, 0.35])
            jw = jac * weights[:, None]
            ew = error * weights
            lhs = jw @ jw.T + (damping ** 2) * np.eye(6)
            try:
                dq = jw.T @ np.linalg.solve(lhs, ew)
            except np.linalg.LinAlgError:
                break
            norm = float(np.linalg.norm(dq))
            if norm > max_step:
                dq *= max_step / norm
            joints = np.clip(joints + dq, lower, upper)

    reason = (
        f"IK did not converge: position error {last_pos:.4f} m, "
        f"rotation error {last_rot:.4f} rad"
    )
    return IKResult(
        IK_NOT_CONVERGED, None, reason, last_pos, last_rot, last_iterations, tried
    )


def solve_topdown_tip(
    kinematics: RobotKinematics,
    x: float,
    y: float,
    z: float,
    *,
    yaw: float = 0.0,
    seed: tuple[float, ...] | None = None,
    **kwargs,
) -> IKResult:
    """Solve a top-down grasp pose for the tool tip at ``(x, y, z)``.

    The tool approach axis (+X of the flange) points straight down. The flange
    sits one tool length above the requested tip.
    """

    target_position = np.array([x, y, z + kinematics.tool_length], dtype=float)
    rotation = downward_orientation(yaw)
    if seed is None:
        # Seed the base yaw toward the target and wrist pitch near 90 degrees.
        base_yaw = math.atan2(
            y - kinematics.base_position[1], x - kinematics.base_position[0]
        )
        base_yaw = max(kinematics.lower_limits[0], min(kinematics.upper_limits[0], base_yaw))
        seed = (base_yaw, -0.5, 1.1, 0.0, 1.0, 0.0)
    result = solve_ik(kinematics, target_position, rotation, seed=seed, **kwargs)
    if result.ok:
        return result
    # Retry with seeds that start at the base yaw and different wrist yaw.
    seeds = list(kwargs.pop("seeds", []) or [])
    base_yaw = math.atan2(
        y - kinematics.base_position[1], x - kinematics.base_position[0]
    )
    for wrist_yaw in (yaw, 0.0, math.pi / 2, -math.pi / 2):
        for j2, j3, j5 in ((-0.5, 1.1, 1.0), (-0.9, 0.7, 1.8), (-0.2, 1.5, 0.3), (-1.2, 0.4, 2.2)):
            seeds.append((base_yaw, j2, j3, 0.0, j5, wrist_yaw))
    return solve_ik(kinematics, target_position, rotation, seed=seed, seeds=seeds, **kwargs)

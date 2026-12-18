"""Forward and inverse kinematics for the six-axis EdgeGrip V2 arm.

The kinematics delegates to :mod:`edgegrip.simulation.robot.kinematics` and
:mod:`edgegrip.simulation.planning.ik`, so Robot Lab planning and the PyBullet
simulation share one URDF-derived model.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from ...simulation.planning.ik import (
    IK_JOINT_LIMIT as SIM_JOINT_LIMIT,
    IK_NOT_CONVERGED,
    IK_OK as SIM_IK_OK,
    IK_UNREACHABLE as SIM_UNREACHABLE,
    solve_topdown_tip,
)
from ...simulation.robot.kinematics import RobotKinematics, matrix_to_quaternion
from ...simulation.robot.loader import load_arm_model
from ..config import ArmConfig

IK_OK = "ok"
IK_UNREACHABLE = "unreachable"
IK_JOINT_LIMIT = "joint_limit"


class KinematicsError(ValueError):
    """Raised for malformed joint vectors."""


@dataclass(frozen=True)
class IKResult:
    status: str
    joints: tuple[float, ...] | None
    reason: str = ""
    residual_m: float = 0.0
    solutions_tried: int = 0

    @property
    def ok(self) -> bool:
        return self.status == IK_OK and self.joints is not None


@dataclass(frozen=True)
class ArmKinematics:
    config: ArmConfig

    def __post_init__(self) -> None:
        kinematics = RobotKinematics(
            load_arm_model(),
            base_position=(self.config.base_x, self.config.base_y, self.config.base_z),
            tool_length=self.config.tool_length_m,
        )
        object.__setattr__(self, "_sim", kinematics)

    @property
    def joint_names(self) -> tuple[str, ...]:
        return self.config.joint_names

    # ----------------------------------------------------------------- limits
    def within_limits(self, joints: tuple[float, ...]) -> tuple[bool, list[str]]:
        if len(joints) != len(self.config.joint_limits):
            return False, ["joint vector length does not match the arm model"]
        problems: list[str] = []
        for name, value, (low, high) in zip(
            self.config.joint_names, joints, self.config.joint_limits
        ):
            if not math.isfinite(value) or not low - 1e-9 <= value <= high + 1e-9:
                problems.append(
                    f"{name}={math.degrees(value):.1f} deg outside "
                    f"[{math.degrees(low):.1f}, {math.degrees(high):.1f}]"
                )
        return not problems, problems

    def clamp_to_limits(self, joints: tuple[float, ...]) -> tuple[float, ...]:
        return self._sim.clamp_joints(joints)

    # -------------------------------------------------------------- forward
    def forward(self, joints: tuple[float, ...]) -> dict:
        if len(joints) != len(self.config.joint_names):
            raise KinematicsError("joint vector length does not match the arm model")
        result = self._sim.forward(joints)
        frames = result.frames

        def point(raw) -> dict:
            return {"x": float(raw[0]), "y": float(raw[1]), "z": float(raw[2])}

        shoulder = frames["J2_shoulder_origin"][:3, 3]
        elbow = frames["J3_elbow_origin"][:3, 3]
        wrist = frames["J4_wrist_roll_origin"][:3, 3]
        return {
            "joints": list(joints),
            "shoulder": point(shoulder),
            "elbow": point(elbow),
            "wrist": point(wrist),
            "tool_tip": point(result.tip[:3, 3]),
            "end_effector": point(result.flange[:3, 3]),
            "end_effector_quaternion": list(matrix_to_quaternion(result.flange[:3, :3])),
            "hand_pitch_rad": float(joints[1] + joints[2] + joints[4]),
        }

    def link_segments(self, joints: tuple[float, ...]) -> list[tuple[str, tuple[float, float, float], tuple[float, float, float]]]:
        """Straight link segments for collision sampling."""

        pose = self.forward(joints)
        shoulder = (pose["shoulder"]["x"], pose["shoulder"]["y"], pose["shoulder"]["z"])
        elbow = (pose["elbow"]["x"], pose["elbow"]["y"], pose["elbow"]["z"])
        wrist = (pose["wrist"]["x"], pose["wrist"]["y"], pose["wrist"]["z"])
        tip = (pose["tool_tip"]["x"], pose["tool_tip"]["y"], pose["tool_tip"]["z"])
        return [
            ("upper_arm", shoulder, elbow),
            ("forearm", elbow, wrist),
            ("hand", wrist, tip),
        ]

    def tip_position(self, joints: tuple[float, ...]) -> tuple[float, float, float]:
        tip = self.forward(joints)["tool_tip"]
        return tip["x"], tip["y"], tip["z"]

    def end_effector_pose(self, joints: tuple[float, ...]) -> dict:
        pose = self.forward(joints)
        return {
            "position": pose["end_effector"],
            "orientation_quaternion": pose["end_effector_quaternion"],
            "tool_tip": pose["tool_tip"],
        }

    # -------------------------------------------------------------- inverse
    def inverse(
        self,
        x: float,
        y: float,
        z: float,
        *,
        yaw: float | None = None,
    ) -> IKResult:
        """Solve a top-down pose for the tool tip at ``(x, y, z)``."""

        cfg = self.config
        dx = x - cfg.base_x
        dy = y - cfg.base_y
        radial = math.hypot(dx, dy)
        reach_from_base = math.dist(
            (x, y, z),
            (cfg.base_x, cfg.base_y, cfg.base_z + cfg.shoulder_height),
        )
        max_reach = (
            cfg.upper_arm_m + cfg.forearm_m + cfg.wrist_to_tool_m + cfg.tool_length_m
        )
        if reach_from_base > max_reach:
            return IKResult(
                IK_UNREACHABLE,
                None,
                f"target is {reach_from_base:.3f} m from the shoulder, beyond {max_reach:.3f} m reach",
                solutions_tried=1,
            )
        resolved_yaw = math.atan2(dy, dx) if yaw is None else yaw
        seed_yaw = max(
            cfg.joint_limits[0][0], min(cfg.joint_limits[0][1], resolved_yaw)
        )
        seed = (seed_yaw, -0.9, 2.0, 0.0, 0.5, seed_yaw)
        result = solve_topdown_tip(
            self._sim, x, y, z, yaw=resolved_yaw, seed=seed
        )
        if result.ok:
            residual = math.dist(self.tip_position(result.joints), (x, y, z))
            return IKResult(IK_OK, result.joints, "", residual, result.solutions_tried)
        status = IK_UNREACHABLE
        if result.status == SIM_JOINT_LIMIT:
            status = IK_JOINT_LIMIT
        elif result.status == IK_NOT_CONVERGED and reach_from_base < 0.05:
            status = IK_UNREACHABLE
        reason = result.reason
        if radial < 0.05:
            reason = f"target is too close to the robot base: {reason}"
        return IKResult(status, None, reason, result.pos_error, result.solutions_tried)

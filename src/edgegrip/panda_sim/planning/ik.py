"""Inverse kinematics with explicit validation.

PyBullet's ``calculateInverseKinematics`` returns a candidate, not a guarantee:
limits, convergence and collisions must be checked. The solver validates every
candidate by forward kinematics before exposing it, and never applies a target
itself.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

from ..errors import IKFailure
from ..robot.kinematics import Kinematics, Pose, rotation_distance
from ..robot.loader import PandaRobotConfig


@dataclass
class IKSolution:
    joints: list[float]
    converged: bool
    reachable: bool
    position_error_m: float
    orientation_error_rad: float
    reasons: list[str] = field(default_factory=list)
    elapsed_ms: float = 0.0
    method: str = "calculateInverseKinematics"

    def to_dict(self) -> dict[str, object]:
        return {
            "joints": [round(value, 6) for value in self.joints],
            "converged": self.converged,
            "reachable": self.reachable,
            "position_error_m": round(self.position_error_m, 6),
            "orientation_error_rad": round(self.orientation_error_rad, 6),
            "reasons": list(self.reasons),
            "elapsed_ms": round(self.elapsed_ms, 3),
            "method": self.method,
        }


class IKSolver:
    """Position and pose IK for the Panda's seven arm joints."""

    def __init__(self, manager, robot: PandaRobotConfig, kinematics: Kinematics, config) -> None:
        self.manager = manager
        self.robot = robot
        self.kinematics = kinematics
        self.config = config
        self._rest = list(robot.home_joints)

    @property
    def p(self):
        return self.manager.p

    @property
    def cid(self) -> int:
        return self.manager.client_id

    def set_rest_pose(self, joints) -> None:
        values = [float(value) for value in joints]
        if len(values) != 7:
            raise ValueError("rest pose must contain seven joints")
        self._rest = values

    # ----------------------------------------------------------------- solve
    def solve(
        self,
        position,
        orientation=None,
        *,
        rest=None,
        max_iterations: int = 50,
        damping: float = 0.05,
        position_tolerance: float | None = None,
        orientation_tolerance: float | None = None,
    ) -> IKSolution:
        started = time.perf_counter()
        target = tuple(float(value) for value in position)
        if len(target) != 3 or any(not math.isfinite(value) for value in target):
            raise IKFailure("IK target must be three finite coordinates")
        rest_pose = [float(value) for value in (rest or self._rest)]
        position_tolerance = (
            self.config.position_tolerance_m
            if position_tolerance is None
            else position_tolerance
        )
        orientation_tolerance = (
            self.config.orientation_tolerance_rad
            if orientation_tolerance is None
            else orientation_tolerance
        )
        lower = [spec.lower for spec in (self.robot.joints[i] for i in self.robot.arm_joint_indices)]
        upper = [spec.upper for spec in (self.robot.joints[i] for i in self.robot.arm_joint_indices)]
        ranges = [max(0.01, high - low) for low, high in zip(lower, upper)]
        # Position-only IK holds the current tool orientation fixed by passing
        # it to the solver, but validation scores position only. Passing the
        # identity orientation here can make an otherwise reachable point fail.
        solve_orientation = (
            list(float(value) for value in orientation)
            if orientation is not None
            else list(self.kinematics.get_end_effector_orientation())
        )
        try:
            raw = self.p.calculateInverseKinematics(
                self.robot.body_id,
                self.robot.ee_link_index,
                list(target),
                solve_orientation,
                lower,
                upper,
                ranges,
                rest_pose,
                [damping] * 9,
                int(max_iterations),
                physicsClientId=self.cid,
            )
        except Exception as exc:
            raise IKFailure(f"IK call failed: {exc}") from exc

        joints = [float(value) for value in list(raw)[:7]]
        reasons: list[str] = []
        if len(joints) != 7 or any(not math.isfinite(value) for value in joints):
            return IKSolution(
                joints=joints,
                converged=False,
                reachable=False,
                position_error_m=float("inf"),
                orientation_error_rad=float("inf"),
                reasons=["IK returned a non-finite joint vector"],
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
            )
        for spec, value in zip(
            (self.robot.joints[i] for i in self.robot.arm_joint_indices), joints
        ):
            if not spec.lower - 1e-6 <= value <= spec.upper + 1e-6:
                reasons.append(
                    f"{spec.name}={value:.4f} outside [{spec.lower:.4f}, {spec.upper:.4f}]"
                )
        if reasons:
            return IKSolution(
                joints=joints,
                converged=False,
                reachable=False,
                position_error_m=float("inf"),
                orientation_error_rad=float("inf"),
                reasons=reasons,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
            )

        pose = self.kinematics.forward_kinematics(joints)
        position_error = float(
            math.dist(target, pose.position)
        )
        orientation_error = (
            0.0 if orientation is None else rotation_distance(pose.orientation, orientation)
        )
        if position_error > position_tolerance:
            reasons.append(
                f"position error {position_error * 1000:.1f} mm exceeds "
                f"{position_tolerance * 1000:.1f} mm"
            )
        if orientation is not None and orientation_error > orientation_tolerance:
            reasons.append(
                f"orientation error {math.degrees(orientation_error):.1f} deg exceeds "
                f"{math.degrees(orientation_tolerance):.1f} deg"
            )
        converged = not reasons
        return IKSolution(
            joints=joints,
            converged=converged,
            reachable=converged,
            position_error_m=position_error,
            orientation_error_rad=orientation_error,
            reasons=reasons,
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
        )

    def solve_checked(self, position, orientation=None, **kwargs) -> IKSolution:
        solution = self.solve(position, orientation, **kwargs)
        if not solution.converged:
            raise IKFailure(
                "IK did not converge for "
                f"({position[0]:.3f}, {position[1]:.3f}, {position[2]:.3f}): "
                + "; ".join(solution.reasons)
            )
        return solution

    def reachable(self, position, orientation=None) -> bool:
        try:
            return self.solve(
                position, orientation, max_iterations=40
            ).converged
        except IKFailure:
            return False

    def pose_at(self, joints) -> Pose:
        return self.kinematics.forward_kinematics(joints)

    def state(self) -> dict[str, object]:
        return {
            "method": "pybullet.calculateInverseKinematics",
            "rest_pose": [round(value, 4) for value in self._rest],
            "max_iterations": 50,
            "damping": 0.05,
            "position_tolerance_m": self.config.position_tolerance_m,
            "orientation_tolerance_rad": self.config.orientation_tolerance_rad,
            "validates_limits": True,
            "validates_convergence_by_fk": True,
        }

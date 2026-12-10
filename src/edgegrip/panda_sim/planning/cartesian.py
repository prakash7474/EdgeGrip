"""End-effector Cartesian motion through IK waypoints and joint trajectories.

The robot is never teleported: the target is split into small Cartesian
waypoints, each converted to a joint solution, collision-checked, timed with a
velocity-limited trajectory, and executed by the joint controller.
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass, field

import numpy as np

from ..config import PandaSimConfig
from ..errors import IKFailure, SafetyViolation
from ..robot.joints import JointController, MoveResult
from ..robot.kinematics import Kinematics, Pose, pose_matrix, rotation_distance
from ..robot.workspace import Workspace
from .ik import IKSolver
from .motion_planner import MotionPlanner
from .trajectory import Trajectory, TrajectoryGenerator


def slerp(q1, q2, fraction: float) -> list[float]:
    a = np.asarray(q1, dtype=np.float64)
    b = np.asarray(q2, dtype=np.float64)
    dot = float(np.dot(a, b))
    if dot < 0.0:
        b = -b
        dot = -dot
    dot = min(1.0, max(-1.0, dot))
    if dot > 0.9995:
        result = a + (b - a) * fraction
        result /= np.linalg.norm(result)
        return list(result)
    theta = math.acos(dot)
    sin_theta = math.sin(theta)
    result = (
        math.sin((1.0 - fraction) * theta) / sin_theta * a
        + math.sin(fraction * theta) / sin_theta * b
    )
    return list(result)


@dataclass
class CartesianResult:
    status: str
    message: str = ""
    code: str = ""
    target_position: tuple[float, float, float] | None = None
    target_orientation: tuple[float, float, float, float] | None = None
    waypoints: int = 0
    ik_ms: float = 0.0
    planning_ms: float = 0.0
    position_error_m: float | None = None
    orientation_error_rad: float | None = None
    trajectory: dict[str, object] | None = None
    execution: dict[str, object] | None = None
    final_pose: dict[str, object] | None = None
    joint_path: list[list[float]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status == "COMPLETED"

    def to_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "message": self.message,
            "code": self.code,
            "target_position": list(self.target_position) if self.target_position else None,
            "target_orientation": list(self.target_orientation) if self.target_orientation else None,
            "waypoints": self.waypoints,
            "ik_ms": round(self.ik_ms, 3),
            "planning_ms": round(self.planning_ms, 3),
            "position_error_m": None if self.position_error_m is None else round(self.position_error_m, 5),
            "orientation_error_rad": None if self.orientation_error_rad is None else round(self.orientation_error_rad, 5),
            "trajectory": self.trajectory,
            "execution": self.execution,
            "final_pose": self.final_pose,
        }


class CartesianController:
    def __init__(
        self,
        manager,
        kinematics: Kinematics,
        joints: JointController,
        ik: IKSolver,
        planner: MotionPlanner,
        workspace: Workspace,
        config: PandaSimConfig,
        safety=None,
    ) -> None:
        self.manager = manager
        self.kinematics = kinematics
        self.joints = joints
        self.ik = ik
        self.planner = planner
        self.workspace = workspace
        self.config = config
        self.safety = safety
        self.trajectories = TrajectoryGenerator(config.max_joint_speed_rad_s)

    # --------------------------------------------------------------- targets
    def move_to_pose(
        self,
        position,
        orientation=None,
        *,
        ignore_bodies=(),
        max_step_m: float | None = None,
        timeout_s: float | None = None,
        abort_event: threading.Event | None = None,
        validate_workspace: bool = True,
        include_self_collision: bool = True,
    ) -> CartesianResult:
        started = time.perf_counter()
        target = tuple(float(value) for value in position)
        if len(target) != 3 or any(not math.isfinite(value) for value in target):
            return CartesianResult("REJECTED", "target must be three finite coordinates")
        if orientation is not None:
            orientation = tuple(float(value) for value in orientation)
        if self.safety is not None:
            try:
                self.safety.validate_cartesian_target(target, orientation)
            except SafetyViolation as exc:
                return CartesianResult("SAFETY", str(exc), code=exc.code)
        if validate_workspace:
            reasons = self.workspace.validate_point(target)
            if reasons:
                return CartesianResult("WORKSPACE", "; ".join(reasons))
        ignore = set(int(value) for value in ignore_bodies)
        current = self.kinematics.get_end_effector_pose()
        start_position = current.position
        start_orientation = current.orientation
        if orientation is None:
            orientation = start_orientation
        distance = math.dist(start_position, target)
        step = self.config.max_waypoint_step_m if max_step_m is None else float(max_step_m)
        segments = max(1, int(math.ceil(distance / max(0.002, step))))
        ik_started = time.perf_counter()
        joint_waypoints: list[list[float]] = []
        last = None
        for index in range(segments + 1):
            fraction = index / segments
            waypoint = tuple(
                a + (b - a) * fraction for a, b in zip(start_position, target)
            )
            waypoint_orientation = slerp(start_orientation, orientation, fraction)
            solution = self.ik.solve(
                waypoint,
                waypoint_orientation,
                max_iterations=50,
            )
            if not solution.converged:
                return CartesianResult(
                    "IK_FAILED",
                    f"waypoint {index + 1}/{segments + 1} unreachable: "
                    + "; ".join(solution.reasons),
                    target,
                    orientation,
                    waypoints=index,
                    ik_ms=(time.perf_counter() - ik_started) * 1000.0,
                    planning_ms=(time.perf_counter() - started) * 1000.0,
                )
            if last is None or max(
                abs(a - b) for a, b in zip(solution.joints, last)
            ) > 0.002:
                joint_waypoints.append(solution.joints)
                last = solution.joints
        ik_ms = (time.perf_counter() - ik_started) * 1000.0

        # Re-validate the full path between IK waypoints. Adjacent waypoints are
        # close; the planner interpolates and checks every segment.
        plan = self.planner.plan_waypoints(
            joint_waypoints, ignore_bodies=ignore
        )
        if not plan.ok:
            return CartesianResult(
                "COLLISION" if plan.status == "COLLISION" else "UNREACHABLE",
                "; ".join(plan.reasons) or f"path planner returned {plan.status}",
                target,
                orientation,
                waypoints=len(joint_waypoints),
                ik_ms=ik_ms,
                planning_ms=(time.perf_counter() - started) * 1000.0,
            )
        if not include_self_collision:
            plan.path = joint_waypoints

        trajectory = self.trajectories.joint_trajectory(
            joint_waypoints,
            max_velocity_rad_s=self.config.max_joint_speed_rad_s,
        )
        execution = self.joints.execute_trajectory(
            trajectory, abort_event=abort_event
        )
        final = self.kinematics.get_end_effector_pose()
        position_error = math.dist(target, final.position)
        orientation_error = rotation_distance(orientation, final.orientation)
        status = "COMPLETED"
        message = ""
        if not execution.ok:
            status = execution.status
            message = execution.reason
        elif (
            position_error > self.config.position_tolerance_m * 2
            or orientation_error > self.config.orientation_tolerance_rad * 2
        ):
            status = "NOT_CONVERGED"
            message = (
                f"final error {position_error * 1000:.1f} mm / "
                f"{math.degrees(orientation_error):.1f} deg"
            )
        return CartesianResult(
            status=status,
            message=message,
            target_position=target,
            target_orientation=orientation,
            waypoints=len(joint_waypoints),
            ik_ms=ik_ms,
            planning_ms=(time.perf_counter() - started) * 1000.0,
            position_error_m=position_error,
            orientation_error_rad=orientation_error,
            trajectory=trajectory.to_dict(),
            execution=execution.to_dict(),
            final_pose=final.to_dict(),
            joint_path=plan.path,
        )

    def move_to_position(self, position, **kwargs) -> CartesianResult:
        return self.move_to_pose(position, None, **kwargs)

    def move_relative(self, dx: float, dy: float, dz: float, **kwargs) -> CartesianResult:
        current = self.kinematics.get_end_effector_position()
        return self.move_to_pose(
            (current[0] + dx, current[1] + dy, current[2] + dz), **kwargs
        )

    def move_home(self, *, abort_event=None) -> CartesianResult:
        return self.move_joints(
            self.config.home_joints,
            label="home",
            abort_event=abort_event,
        )

    def move_joints(self, target, *, label: str = "joint", abort_event=None) -> CartesianResult:
        started = time.perf_counter()
        target = [float(value) for value in target]
        if self.safety is not None:
            try:
                self.safety.validate_joint_target(target)
            except SafetyViolation as exc:
                return CartesianResult("SAFETY", str(exc), code=exc.code)
        current = self.kinematics.get_joint_positions()
        plan = self.planner.plan_joint_path(current, target)
        if not plan.ok:
            return CartesianResult(
                plan.status,
                "; ".join(plan.reasons),
                planning_ms=(time.perf_counter() - started) * 1000.0,
            )
        trajectory = self.trajectories.joint_trajectory(plan.path)
        execution = self.joints.execute_trajectory(trajectory, abort_event=abort_event)
        final = self.kinematics.get_end_effector_pose()
        return CartesianResult(
            "COMPLETED" if execution.ok else execution.status,
            execution.reason,
            waypoints=len(plan.path),
            planning_ms=(time.perf_counter() - started) * 1000.0,
            execution=execution.to_dict(),
            trajectory=trajectory.to_dict(),
            final_pose=final.to_dict(),
            joint_path=plan.path,
        )

    # ------------------------------------------------------- named positions
    def move_to_pregrasp(self, position, orientation, **kwargs) -> CartesianResult:
        return self.move_to_pose(position, orientation, **kwargs)

    def move_to_grasp(self, position, orientation, **kwargs) -> CartesianResult:
        return self.move_to_pose(position, orientation, **kwargs)

    def move_to_retreat(self, position, orientation, **kwargs) -> CartesianResult:
        return self.move_to_pose(position, orientation, **kwargs)

    def state(self) -> dict[str, object]:
        return {
            "max_waypoint_step_m": self.config.max_waypoint_step_m,
            "max_joint_speed_rad_s": self.config.max_joint_speed_rad_s,
            "teleports_robot": False,
            "ik_waypoints": True,
            "collision_revalidated": True,
        }

"""Joint-space motion planning with limits, collision checks and timing.

The planner produces explicit waypoints, never a teleport command. Joint
interpolation is bounded by the configured velocity limits and every sampled
pose is checked against joint limits and the workspace collision model.
"""

from __future__ import annotations

import math
import time

from ..config import LabConfig
from ..types import GraspPlan, MotionPlan, Waypoint
from .collision_checker import CollisionChecker
from .kinematics import ArmKinematics

PHASE_HOME = "home"
PHASE_PRE_GRASP = "pre_grasp"
PHASE_APPROACH = "approach"
PHASE_CLOSE = "close_fingers"
PHASE_LIFT = "lift"

PLAN_VALID = "VALID"
PLAN_UNREACHABLE = "UNREACHABLE"
PLAN_COLLISION = "COLLISION"
PLAN_JOINT_LIMIT = "JOINT_LIMIT"
PLAN_NO_GRASP = "NO_VALID_GRASP"


class MotionPlanner:
    def __init__(
        self,
        config: LabConfig,
        kinematics: ArmKinematics,
        collision_checker: CollisionChecker,
    ) -> None:
        self.config = config
        self.kinematics = kinematics
        self.collision_checker = collision_checker
        self.step_seconds = 1.0 / 240.0

    def _steps_for(self, start: tuple[float, ...], end: tuple[float, ...]) -> int:
        required = 1
        for index, (a, b) in enumerate(zip(start, end)):
            limit = self.config.arm.joint_velocity_limits[index]
            delta = abs(b - a)
            required = max(required, math.ceil(delta / (limit * self.step_seconds * 4.0)))
        return min(360, max(2, required))

    def _interpolate(
        self, start: tuple[float, ...], end: tuple[float, ...], steps: int,
    ) -> list[tuple[float, ...]]:
        return [
            tuple(a + (b - a) * (index / steps) for a, b in zip(start, end))
            for index in range(1, steps + 1)
        ]

    def plan_pick(
        self,
        task_id: str,
        grasp_plan: GraspPlan,
        *,
        current_joints: tuple[float, ...] | None = None,
    ) -> MotionPlan:
        started = time.perf_counter()
        plan = MotionPlan(task_id=task_id)
        if grasp_plan.status != "VALID" or grasp_plan.selected is None:
            plan.status = PLAN_NO_GRASP
            plan.reasons = ["no validated grasp is available"]
            plan.planning_ms = (time.perf_counter() - started) * 1000.0
            return plan

        candidate = grasp_plan.selected
        cfg = self.config
        home = tuple(cfg.arm.home_joints)
        start = tuple(current_joints) if current_joints is not None else home

        targets = {
            PHASE_PRE_GRASP: (candidate.grasp_x, candidate.grasp_y, candidate.approach_z),
            PHASE_APPROACH: (candidate.grasp_x, candidate.grasp_y, candidate.grasp_z),
            PHASE_LIFT: (candidate.grasp_x, candidate.grasp_y, candidate.lift_z),
        }
        ik_results = {}
        for phase, (x, y, z) in targets.items():
            ik_results[phase] = self.kinematics.inverse(x, y, z, yaw=candidate.yaw_rad)
        plan.ik_ms = (time.perf_counter() - started) * 1000.0

        unreachable = [
            f"{phase}: {result.reason}"
            for phase, result in ik_results.items() if not result.ok
        ]
        if unreachable:
            plan.status = PLAN_UNREACHABLE
            plan.reasons = unreachable
            plan.planning_ms = (time.perf_counter() - started) * 1000.0
            return plan

        waypoints: list[Waypoint] = [
            Waypoint(PHASE_HOME, start, fingers=cfg.hand.open_position_m, steps=1),
            Waypoint(PHASE_PRE_GRASP, ik_results[PHASE_PRE_GRASP].joints, steps=1),
            Waypoint(
                PHASE_APPROACH, ik_results[PHASE_APPROACH].joints,
                fingers=cfg.hand.open_position_m, steps=1,
            ),
            Waypoint(
                PHASE_CLOSE, ik_results[PHASE_APPROACH].joints,
                fingers=cfg.hand.closed_position_m, steps=1,
            ),
            Waypoint(
                PHASE_LIFT, ik_results[PHASE_LIFT].joints,
                fingers=cfg.hand.closed_position_m, steps=1,
            ),
        ]

        total_steps = 0
        previous = start
        path: list[tuple[float, ...]] = []
        for index, waypoint in enumerate(waypoints):
            steps = self._steps_for(previous, waypoint.joints)
            waypoints[index] = Waypoint(
                waypoint.label, waypoint.joints, waypoint.fingers, steps,
            )
            interpolated = self._interpolate(previous, waypoint.joints, steps)
            sample_stride = max(1, len(interpolated) // 20)
            path.extend(interpolated[::sample_stride])
            path.append(waypoint.joints)
            total_steps += steps
            previous = waypoint.joints

        if total_steps > self.config.max_motion_steps:
            plan.status = PLAN_JOINT_LIMIT
            plan.reasons = [
                f"motion exceeds the maximum movement limit: {total_steps} steps "
                f"> {self.config.max_motion_steps}"
            ]
            plan.planning_ms = (time.perf_counter() - started) * 1000.0
            return plan

        limit_reasons: list[str] = []
        for joints in path:
            allowed, problems = self.kinematics.within_limits(joints)
            if not allowed:
                limit_reasons.extend(problems)
        if limit_reasons:
            plan.status = PLAN_JOINT_LIMIT
            plan.reasons = sorted(set(limit_reasons))
            plan.planning_ms = (time.perf_counter() - started) * 1000.0
            return plan

        report = self.collision_checker.check_path(path)
        plan.collision_checks = report.checks
        if report.collides:
            plan.status = PLAN_COLLISION
            plan.reasons = report.reasons
            plan.waypoints = waypoints
            plan.planning_ms = (time.perf_counter() - started) * 1000.0
            return plan

        for waypoint in waypoints[1:]:
            tip = self.kinematics.tip_position(waypoint.joints)
            if not cfg.workspace.contains(*tip):
                plan.status = PLAN_UNREACHABLE
                plan.reasons = [f"{waypoint.label}: tool tip is outside the workspace"]
                plan.planning_ms = (time.perf_counter() - started) * 1000.0
                return plan

        plan.waypoints = waypoints
        plan.status = PLAN_VALID
        plan.estimated_duration_s = total_steps * self.step_seconds
        plan.planning_ms = (time.perf_counter() - started) * 1000.0
        return plan

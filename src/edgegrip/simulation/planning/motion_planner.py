"""RRT-Connect motion planning in six-dimensional joint space."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

from ..robot.kinematics import RobotKinematics
from .collision_checker import CollisionChecker
from .ik import IKResult, solve_topdown_tip


@dataclass
class MotionPlan:
    status: str
    path: list[tuple[float, ...]] = field(default_factory=list)
    waypoints: list[tuple[float, ...]] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    collision_checks: int = 0
    iterations: int = 0

    @property
    def ok(self) -> bool:
        return self.status == "VALID"

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "waypoints": [[round(v, 5) for v in item] for item in self.waypoints],
            "path_samples": len(self.path),
            "reasons": list(self.reasons),
            "collision_checks": self.collision_checks,
            "iterations": self.iterations,
        }


class RRTConnectPlanner:
    """Bidirectional RRT with straight-line connection and shortcut smoothing."""

    def __init__(
        self,
        kinematics: RobotKinematics,
        collision_checker: CollisionChecker,
        *,
        step_size_rad: float = 0.20,
        max_iterations: int = 1500,
        seed: int = 7,
    ) -> None:
        self.kinematics = kinematics
        self.checker = collision_checker
        self.step_size_rad = step_size_rad
        self.max_iterations = max_iterations
        self.rng = random.Random(seed)
        self.last_collision_checks = 0

    def _nearest(self, tree: dict[tuple[float, ...], tuple[float, ...] | None], sample):
        return min(tree.keys(), key=lambda node: math.dist(node, sample))

    def _steer(self, start, target):
        distance = math.dist(start, target)
        if distance <= self.step_size_rad:
            return tuple(float(v) for v in target)
        scale = self.step_size_rad / distance
        return tuple(a + (b - a) * scale for a, b in zip(start, target))

    def _extend(self, tree, target, limits, lower, upper):
        nearest = self._nearest(tree, target)
        new = self._steer(nearest, target)
        new = tuple(min(upper[i], max(lower[i], new[i])) for i in range(6))
        if math.dist(nearest, new) < 1e-9:
            return "trapped", nearest
        if not self.checker.edge_free(nearest, new):
            self.last_collision_checks += 1
            return "trapped", nearest
        tree[new] = nearest
        status = "reached" if math.dist(new, target) < 1e-6 else "advanced"
        return status, new

    def _connect(self, tree, target, limits, lower, upper):
        status = "advanced"
        current = tuple(float(v) for v in target)
        for _ in range(int(math.ceil(3.0 / self.step_size_rad)) + 2):
            status, node = self._extend(tree, current, limits, lower, upper)
            if status == "trapped":
                return status, node
            if math.dist(node, target) < 1e-6:
                return "reached", node
        return status, node

    def _trace(self, tree, node):
        path = [node]
        while tree[node] is not None:
            node = tree[node]
            path.append(node)
        return list(reversed(path))

    def plan(self, start, goal, *, allow_direct: bool = True) -> MotionPlan:
        start = tuple(float(v) for v in start)
        goal = tuple(float(v) for v in goal)
        plan = MotionPlan(status="INVALID")
        for label, joints in (("start", start), ("goal", goal)):
            valid, problems = self.kinematics.validate_joints(joints)
            if not valid:
                plan.status = "JOINT_LIMIT"
                plan.reasons = [f"{label}: {problem}" for problem in problems]
                return plan
            report = self.checker.check_pose(joints)
            self.last_collision_checks += 1
            if report.collides:
                plan.status = "COLLISION"
                plan.reasons = [f"{label}: {reason}" for reason in report.reasons]
                return plan
        if math.dist(start, goal) < 1e-6:
            plan.status = "VALID"
            plan.path = [start]
            plan.waypoints = [start]
            plan.collision_checks = self.last_collision_checks
            return plan
        if allow_direct and self.checker.edge_free(start, goal):
            self.last_collision_checks += 1
            plan.status = "VALID"
            plan.path = [start, goal]
            plan.waypoints = [start, goal]
            plan.collision_checks = self.last_collision_checks
            return plan

        lower = self.kinematics.lower_limits
        upper = self.kinematics.upper_limits
        tree_a: dict[tuple[float, ...], tuple[float, ...] | None] = {start: None}
        tree_b: dict[tuple[float, ...], tuple[float, ...] | None] = {goal: None}
        swapped = False
        solution: list[tuple[float, ...]] | None = None
        limits = tuple((lo, hi) for lo, hi in zip(lower, upper))
        for iteration in range(1, self.max_iterations + 1):
            sample = tuple(self.rng.uniform(lower[i], upper[i]) for i in range(6))
            status, node_a = self._extend(tree_a, sample, limits, lower, upper)
            if status != "trapped":
                status_b, node_b = self._connect(tree_b, node_a, limits, lower, upper)
                if status_b == "reached":
                    path_a = self._trace(tree_a, node_a)
                    path_b = self._trace(tree_b, node_b)
                    path = path_a + list(reversed(path_b))[1:]
                    if math.dist(path[0], start) > 1e-6:
                        path = list(reversed(path))
                    if math.dist(path[0], goal) < 1e-6:
                        path = list(reversed(path))
                    solution = path
                    plan.iterations = iteration
                    break
            tree_a, tree_b = tree_b, tree_a
            swapped = not swapped
        if solution is None:
            plan.status = "NO_PATH"
            plan.reasons = [f"RRT-Connect found no collision-free path in {self.max_iterations} iterations"]
            plan.iterations = self.max_iterations
            plan.collision_checks = self.last_collision_checks
            return plan

        smoothed = self._shortcut(solution)
        plan.status = "VALID"
        plan.path = smoothed
        plan.waypoints = smoothed
        plan.collision_checks = self.last_collision_checks
        return plan

    def _shortcut(self, path, attempts: int = 40) -> list[tuple[float, ...]]:
        path = list(path)
        for _ in range(attempts):
            if len(path) <= 2:
                break
            i = self.rng.randrange(len(path) - 2)
            j = self.rng.randrange(i + 2, len(path))
            if self.checker.edge_free(path[i], path[j]):
                path = path[: i + 1] + path[j:]
        return path


class CartesianPlanner:
    """Solve Cartesian top-down waypoints and connect them with RRT-Connect."""

    def __init__(
        self,
        kinematics: RobotKinematics,
        collision_checker: CollisionChecker,
        *,
        rrt: RRTConnectPlanner | None = None,
    ) -> None:
        self.kinematics = kinematics
        self.checker = collision_checker
        self.rrt = rrt or RRTConnectPlanner(kinematics, collision_checker)

    def ik_waypoint(self, x: float, y: float, z: float, *, yaw: float = 0.0, seed=None) -> IKResult:
        return solve_topdown_tip(self.kinematics, x, y, z, yaw=yaw, seed=seed)

    def plan_waypoints(
        self,
        start_joints,
        waypoints: list[dict],
        *,
        use_rrt: bool = True,
    ) -> MotionPlan:
        """Plan through Cartesian waypoints ``[{x,y,z,yaw}]``.

        Returns a MotionPlan whose ``waypoints`` are the joint goals in order
        and whose ``path`` is the collision-checked joint path.
        """

        current = tuple(float(v) for v in start_joints)
        joint_goals: list[tuple[float, ...]] = []
        plan = MotionPlan(status="INVALID")
        for index, waypoint in enumerate(waypoints):
            result = solve_topdown_tip(
                self.kinematics,
                waypoint["x"],
                waypoint["y"],
                waypoint["z"],
                yaw=float(waypoint.get("yaw", 0.0)),
                seed=current,
            )
            if not result.ok:
                plan.status = "UNREACHABLE"
                plan.reasons = [f"waypoint {index}: {result.reason}"]
                return plan
            joint_goals.append(result.joints)
            current = result.joints
        combined: list[tuple[float, ...]] = []
        for goal in joint_goals:
            if use_rrt:
                segment = self.rrt.plan(current if combined else start_joints, goal, allow_direct=True)
            else:
                if self.checker.edge_free(tuple(start_joints) if not combined else current, goal):
                    segment = MotionPlan("VALID", [goal], [goal])
                else:
                    segment = MotionPlan("COLLISION", reasons=["straight-line path collides"])
            plan.collision_checks += segment.collision_checks
            if not segment.ok:
                plan.status = segment.status
                plan.reasons = segment.reasons
                return plan
            combined.extend(segment.path if not combined else segment.path[1:])
            current = goal
        plan.status = "VALID"
        plan.waypoints = joint_goals
        plan.path = combined or [tuple(float(v) for v in start_joints)]
        return plan

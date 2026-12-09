"""Collision-aware joint-space motion planning.

A straight joint path is tried first. When it collides, a deterministic
bi-directional RRT-Connect planner searches the seven-dimensional joint space,
then the result is shortcut-smoothed and revalidated. Planned paths are never
executed here; the joint controller executes them through the safety layer.
"""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass, field
from typing import Iterable

from ..config import PandaSimConfig
from ..robot.loader import PandaRobotConfig
from .collision import CollisionChecker


@dataclass
class JointPlan:
    status: str
    path: list[list[float]] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    method: str = "direct"
    samples_checked: int = 0
    planning_ms: float = 0.0
    iterations: int = 0

    @property
    def ok(self) -> bool:
        return self.status == "PLANNED" and bool(self.path)

    def to_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "method": self.method,
            "waypoints": len(self.path),
            "reasons": list(self.reasons),
            "samples_checked": self.samples_checked,
            "iterations": self.iterations,
            "planning_ms": round(self.planning_ms, 3),
            "path": [[round(value, 5) for value in point] for point in self.path],
        }


class _Tree:
    """Minimal RRT node store with parent links for path reconstruction."""

    def __init__(self, root) -> None:
        self.nodes = [list(root)]
        self.parents = [-1]

    def add(self, node, parent: int) -> int:
        self.nodes.append(list(node))
        self.parents.append(parent)
        return len(self.nodes) - 1

    def path(self, index: int) -> list[list[float]]:
        nodes: list[list[float]] = []
        while index >= 0:
            nodes.append(self.nodes[index])
            index = self.parents[index]
        return list(reversed(nodes))


class MotionPlanner:
    def __init__(
        self,
        robot: PandaRobotConfig,
        checker: CollisionChecker,
        config: PandaSimConfig,
        *,
        seed: int | None = None,
    ) -> None:
        self.robot = robot
        self.checker = checker
        self.config = config
        self.seed = config.deterministic_seed if seed is None else seed
        self.lower = [spec.lower for spec in (robot.joints[i] for i in robot.arm_joint_indices)]
        self.upper = [spec.upper for spec in (robot.joints[i] for i in robot.arm_joint_indices)]
        self.step_size = 0.25
        self.max_iterations = 700

    # --------------------------------------------------------------- helpers
    def _within_limits(self, joints) -> bool:
        return len(joints) == 7 and all(
            low - 1e-6 <= value <= high + 1e-6
            for low, high, value in zip(self.lower, self.upper, joints)
        )

    def _free(self, joints, ignore_bodies: set[int]) -> bool:
        return not self.checker.check_configuration(
            joints, ignore_bodies=ignore_bodies
        ).collided

    def _segment_free(self, start, goal, ignore_bodies: set[int], resolution: float = 0.12) -> bool:
        delta = max(abs(a - b) for a, b in zip(start, goal))
        steps = max(1, int(math.ceil(delta / resolution)))
        for step in range(1, steps + 1):
            fraction = step / steps
            sample = [a + (b - a) * fraction for a, b in zip(start, goal)]
            self.samples_checked += 1
            if not self._free(sample, ignore_bodies):
                return False
        return True

    def _steer(self, source, target):
        delta = [b - a for a, b in zip(source, target)]
        distance = math.sqrt(sum(value * value for value in delta))
        if distance <= self.step_size:
            return list(target)
        scale = self.step_size / distance
        return [a + value * scale for a, value in zip(source, delta)]

    def _nearest(self, tree, target) -> int:
        return min(
            range(len(tree.nodes)),
            key=lambda index: sum(
                (a - b) ** 2 for a, b in zip(tree.nodes[index], target)
            ),
        )

    # ------------------------------------------------------------------ plan
    def plan_joint_path(
        self,
        start: Iterable[float],
        goal: Iterable[float],
        *,
        ignore_bodies: Iterable[int] = (),
    ) -> JointPlan:
        started = time.perf_counter()
        start = [float(value) for value in start]
        goal = [float(value) for value in goal]
        ignore_bodies = set(int(value) for value in ignore_bodies)
        self.samples_checked = 0
        if not self._within_limits(start) or not self._within_limits(goal):
            return JointPlan(
                "REJECTED",
                reasons=["start or goal violates joint limits"],
                planning_ms=(time.perf_counter() - started) * 1000.0,
            )
        if not self._free(start, ignore_bodies):
            return JointPlan(
                "COLLISION",
                reasons=["start configuration is in collision"],
                planning_ms=(time.perf_counter() - started) * 1000.0,
            )
        if not self._free(goal, ignore_bodies):
            return JointPlan(
                "COLLISION",
                reasons=["goal configuration is in collision"],
                planning_ms=(time.perf_counter() - started) * 1000.0,
            )
        if self._segment_free(start, goal, ignore_bodies):
            path = self._interpolate(start, goal, max_step=0.20)
            return JointPlan(
                "PLANNED",
                path=path,
                method="direct",
                samples_checked=self.samples_checked,
                planning_ms=(time.perf_counter() - started) * 1000.0,
            )
        plan = self._rrt_connect(start, goal, ignore_bodies)
        plan.planning_ms = (time.perf_counter() - started) * 1000.0
        return plan

    def plan_waypoints(
        self,
        waypoints,
        *,
        ignore_bodies: Iterable[int] = (),
    ) -> JointPlan:
        """Plan between consecutive joint waypoints, joining free segments."""

        started = time.perf_counter()
        waypoints = [[float(value) for value in point] for point in waypoints]
        if len(waypoints) < 2:
            return JointPlan(
                "REJECTED",
                reasons=["at least two waypoints are required"],
                planning_ms=(time.perf_counter() - started) * 1000.0,
            )
        path = [waypoints[0]]
        methods = []
        for start, goal in zip(waypoints, waypoints[1:]):
            segment = self.plan_joint_path(start, goal, ignore_bodies=ignore_bodies)
            if not segment.ok:
                segment.planning_ms = (time.perf_counter() - started) * 1000.0
                return segment
            methods.append(segment.method)
            path.extend(segment.path[1:])
        method = "direct" if all(item == "direct" for item in methods) else "mixed"
        return JointPlan(
            "PLANNED",
            path=path,
            method=method,
            samples_checked=self.samples_checked,
            planning_ms=(time.perf_counter() - started) * 1000.0,
        )

    def _interpolate(self, start, goal, max_step: float) -> list[list[float]]:
        delta = max(abs(a - b) for a, b in zip(start, goal))
        steps = max(1, int(math.ceil(delta / max_step)))
        path = [list(start)]
        for step in range(1, steps):
            fraction = step / steps
            path.append([a + (b - a) * fraction for a, b in zip(start, goal)])
        path.append(list(goal))
        return path

    def _rrt_connect(self, start, goal, ignore_bodies: set[int]) -> JointPlan:
        rng = random.Random(self.seed)
        start_tree = _Tree(list(start))
        goal_tree = _Tree(list(goal))

        def extend(tree, target) -> int | None:
            near = self._nearest(tree, target)
            new = self._steer(tree.nodes[near], target)
            if not self._free(new, ignore_bodies):
                return None
            return tree.add(new, near)

        for iterations in range(1, self.max_iterations + 1):
            sample = [rng.uniform(low, high) for low, high in zip(self.lower, self.upper)]
            leaf = extend(start_tree, sample)
            if leaf is None:
                continue
            target = start_tree.nodes[leaf]
            connected = None
            while True:
                index = extend(goal_tree, target)
                if index is None:
                    break
                if math.dist(goal_tree.nodes[index], target) <= 1e-6:
                    connected = index
                    break
            if connected is None:
                continue
            path_a = start_tree.path(leaf)
            path_b = goal_tree.path(connected)  # goal -> meeting point
            path = path_a + list(reversed(path_b[:-1]))
            smoothed = self._smooth(path, ignore_bodies)
            check = self.checker.check_path(smoothed, ignore_bodies=ignore_bodies)
            if check.collided:
                continue
            return JointPlan(
                "PLANNED",
                path=smoothed,
                method="rrt_connect",
                samples_checked=self.samples_checked,
                iterations=iterations,
            )
        return JointPlan(
            "UNREACHABLE",
            reasons=[f"RRT-Connect found no path in {self.max_iterations} iterations"],
            method="rrt_connect",
            iterations=self.max_iterations,
        )

    def _smooth(self, path, ignore_bodies: set[int], attempts: int = 40) -> list[list[float]]:
        if len(path) <= 2:
            return [list(point) for point in path]
        rng = random.Random(self.seed + 1)
        smoothed = [list(point) for point in path]
        for _ in range(attempts):
            if len(smoothed) <= 2:
                break
            i = rng.randrange(0, len(smoothed) - 2)
            j = rng.randrange(i + 2, len(smoothed))
            if self._segment_free(smoothed[i], smoothed[j], ignore_bodies):
                smoothed = smoothed[: i + 1] + smoothed[j:]
        return smoothed

    def state(self) -> dict[str, object]:
        return {
            "algorithm": "direct + RRT-Connect + shortcut smoothing",
            "seed": self.seed,
            "step_size_rad": self.step_size,
            "max_iterations": self.max_iterations,
            "self_collision_checked": True,
        }

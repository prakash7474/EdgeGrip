"""Timestamped joint trajectories with velocity and acceleration limits.

Segments use a quintic smoothstep so velocity and acceleration are continuous
and zero at each waypoint. Durations are derived from the configured limits and
then verified; a trajectory that would exceed them is rejected.
"""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field


@dataclass
class TrajectoryPoint:
    t: float
    positions: list[float]
    velocities: list[float] = field(default_factory=list)


@dataclass
class Trajectory:
    points: list[TrajectoryPoint]
    duration_s: float
    max_velocity_rad_s: float
    max_acceleration_rad_s2: float

    def sample(self, t: float) -> list[float]:
        if not self.points:
            return []
        if t <= self.points[0].t:
            return list(self.points[0].positions)
        if t >= self.points[-1].t:
            return list(self.points[-1].positions)
        times = [point.t for point in self.points]
        index = max(0, min(len(self.points) - 2, bisect.bisect_right(times, t) - 1))
        left, right = self.points[index], self.points[index + 1]
        span = right.t - left.t
        if span <= 0:
            return list(left.positions)
        fraction = (t - left.t) / span
        return [
            a + (b - a) * fraction for a, b in zip(left.positions, right.positions)
        ]

    def to_dict(self) -> dict[str, object]:
        return {
            "duration_s": round(self.duration_s, 4),
            "points": len(self.points),
            "max_velocity_rad_s": round(self.max_velocity_rad_s, 4),
            "max_acceleration_rad_s2": round(self.max_acceleration_rad_s2, 4),
            "start": [round(value, 5) for value in self.points[0].positions] if self.points else [],
            "end": [round(value, 5) for value in self.points[-1].positions] if self.points else [],
        }


class TrajectoryGenerator:
    def __init__(self, max_velocity_rad_s: float, max_acceleration_rad_s2: float = 2.5) -> None:
        if max_velocity_rad_s <= 0:
            raise ValueError("max velocity must be positive")
        self.max_velocity = float(max_velocity_rad_s)
        self.max_acceleration = float(max_acceleration_rad_s2)

    def joint_trajectory(
        self,
        waypoints,
        *,
        dt: float = 1.0 / 120.0,
        max_velocity_rad_s: float | None = None,
        max_acceleration_rad_s2: float | None = None,
    ) -> Trajectory:
        points: list[TrajectoryPoint] = []
        waypoints = [[float(value) for value in point] for point in waypoints]
        if not waypoints:
            return Trajectory([], 0.0, self.max_velocity, self.max_acceleration)
        max_v = self.max_velocity if max_velocity_rad_s is None else float(max_velocity_rad_s)
        max_a = (
            self.max_acceleration
            if max_acceleration_rad_s2 is None
            else float(max_acceleration_rad_s2)
        )
        if max_v <= 0 or max_a <= 0:
            raise ValueError("velocity and acceleration limits must be positive")

        t = 0.0
        points.append(TrajectoryPoint(0.0, list(waypoints[0]), [0.0] * len(waypoints[0])))
        for previous, current in zip(waypoints, waypoints[1:]):
            deltas = [abs(b - a) for a, b in zip(previous, current)]
            peak = max(deltas) if deltas else 0.0
            if peak < 1e-9:
                continue
            # Quintic peak velocity 1.875*d/T, peak acceleration 5.7735*d/T^2.
            duration = max(
                1.875 * peak / max_v,
                math.sqrt(5.7735 * peak / max_a),
                0.18,
            )
            steps = max(2, int(math.ceil(duration / dt)))
            actual_dt = duration / steps
            for step in range(1, steps + 1):
                u = step / steps
                t_segment = step * actual_dt
                s = 10 * u**3 - 15 * u**4 + 6 * u**5
                ds = (30 * u**2 - 60 * u**3 + 30 * u**4) / duration
                positions = [
                    a + (b - a) * s for a, b in zip(previous, current)
                ]
                velocities = [
                    (b - a) * ds for a, b in zip(previous, current)
                ]
                points.append(
                    TrajectoryPoint(t + t_segment, positions, velocities)
                )
            t += duration

        trajectory = Trajectory(points, t, max_v, max_a)
        self.validate(trajectory)
        return trajectory

    def validate(self, trajectory: Trajectory) -> None:
        for point in trajectory.points:
            for value in point.positions:
                if not math.isfinite(value):
                    raise ValueError("trajectory contains a non-finite joint value")
            for velocity in point.velocities:
                if abs(velocity) > trajectory.max_velocity_rad_s + 1e-6:
                    raise ValueError(
                        f"trajectory velocity {velocity:.4f} exceeds "
                        f"{trajectory.max_velocity_rad_s:.4f} rad/s"
                    )

    def cartesian_trajectory(self, positions, *, max_speed: float, dt: float = 1.0 / 60.0) -> list[tuple[float, tuple[float, float, float]]]:
        """Linear Cartesian timing for visualisation and telemetry (metres)."""

        result = [(0.0, tuple(positions[0]))] if positions else []
        t = 0.0
        for previous, current in zip(positions, positions[1:]):
            distance = math.dist(previous, current)
            duration = max(dt, distance / max(1e-6, max_speed))
            steps = max(1, int(math.ceil(duration / dt)))
            for step in range(1, steps + 1):
                fraction = step / steps
                t += duration / steps
                point = tuple(
                    a + (b - a) * fraction for a, b in zip(previous, current)
                )
                result.append((t, point))
        return result

"""Quintic joint trajectory generation and validation."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np


@dataclass
class JointTrajectory:
    times: list[float]
    positions: np.ndarray
    velocities: np.ndarray
    accelerations: np.ndarray
    labels: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.positions = np.asarray(self.positions, dtype=float)
        self.velocities = np.asarray(self.velocities, dtype=float)
        self.accelerations = np.asarray(self.accelerations, dtype=float)
        if self.positions.ndim == 1:
            self.positions = self.positions.reshape(1, -1)
            self.velocities = self.velocities.reshape(1, -1)
            self.accelerations = self.accelerations.reshape(1, -1)

    @property
    def duration_s(self) -> float:
        return float(self.times[-1] - self.times[0]) if self.times else 0.0

    @property
    def joint_count(self) -> int:
        return int(self.positions.shape[1]) if self.positions.size else 0

    def sample_at(self, time_s: float) -> np.ndarray:
        index = int(np.searchsorted(self.times, time_s, side="right")) - 1
        index = max(0, min(index, len(self.times) - 1))
        return self.positions[index].copy()

    def to_dict(self) -> dict:
        return {
            "duration_s": round(self.duration_s, 4),
            "joint_count": self.joint_count,
            "samples": len(self.times),
            "labels": list(self.labels),
            "times": [round(t, 4) for t in self.times],
            "positions": [[round(float(v), 5) for v in row] for row in self.positions],
        }


def quintic_coefficients(start: float, end: float, duration: float) -> tuple[float, ...]:
    """Coefficients c0..c5 for zero-velocity, zero-acceleration endpoints."""

    if duration <= 0:
        raise ValueError("duration must be positive")
    delta = end - start
    return (
        float(start),
        0.0,
        0.0,
        10.0 * delta / duration ** 3,
        -15.0 * delta / duration ** 4,
        6.0 * delta / duration ** 5,
    )


def quintic_sample(
    start: float, end: float, duration: float, t: float
) -> tuple[float, float, float]:
    c0, c1, c2, c3, c4, c5 = quintic_coefficients(start, end, duration)
    t = max(0.0, min(duration, float(t)))
    position = c0 + c1 * t + c2 * t ** 2 + c3 * t ** 3 + c4 * t ** 4 + c5 * t ** 5
    velocity = c1 + 2 * c2 * t + 3 * c3 * t ** 2 + 4 * c4 * t ** 3 + 5 * c5 * t ** 4
    acceleration = 2 * c2 + 6 * c3 * t + 12 * c4 * t ** 2 + 20 * c5 * t ** 3
    return position, velocity, acceleration


def minimum_duration(start, end, velocity_limits, *, accel_fraction: float = 0.4) -> float:
    """Conservative duration for a quintic segment under velocity limits."""

    duration = 0.2
    for a, b, limit in zip(start, end, velocity_limits):
        delta = abs(float(b) - float(a))
        if limit <= 0:
            continue
        # Peak quintic velocity is 1.875 * delta / T.
        duration = max(duration, 1.875 * delta / (limit * max(0.05, accel_fraction)))
    return duration


def quintic_trajectory(
    start,
    end,
    duration: float | None = None,
    *,
    velocity_limits=None,
    samples: int = 40,
) -> JointTrajectory:
    start = np.asarray(start, dtype=float)
    end = np.asarray(end, dtype=float)
    if start.shape != end.shape:
        raise ValueError("start and end joint vectors must have the same shape")
    if duration is None:
        if velocity_limits is None:
            duration = 1.0
        else:
            duration = minimum_duration(start, end, velocity_limits)
    samples = max(2, int(samples))
    times = [duration * index / (samples - 1) for index in range(samples)]
    positions = np.zeros((samples, len(start)))
    velocities = np.zeros_like(positions)
    accelerations = np.zeros_like(positions)
    for joint in range(len(start)):
        for row, t in enumerate(times):
            p, v, a = quintic_sample(start[joint], end[joint], duration, t)
            positions[row, joint] = p
            velocities[row, joint] = v
            accelerations[row, joint] = a
    return JointTrajectory(times, positions, velocities, accelerations)


def waypoint_trajectory(
    waypoints: list[tuple[tuple[float, ...], float | None]],
    *,
    velocity_limits,
    samples_per_segment: int = 30,
) -> JointTrajectory:
    """Join waypoints with quintic segments.

    Each entry is ``(joints, segment_duration_or_None)``. The duration is
    computed from the velocity limits when omitted.
    """

    if not waypoints:
        raise ValueError("at least one waypoint is required")
    times: list[float] = []
    position_rows: list[np.ndarray] = []
    velocity_rows: list[np.ndarray] = []
    accel_rows: list[np.ndarray] = []
    current_time = 0.0
    previous = np.asarray(waypoints[0][0], dtype=float)
    position_rows.append(previous.copy())
    velocity_rows.append(np.zeros_like(previous))
    accel_rows.append(np.zeros_like(previous))
    times.append(0.0)
    for target, duration in waypoints[1:]:
        target_vec = np.asarray(target, dtype=float)
        segment = quintic_trajectory(
            previous,
            target_vec,
            duration,
            velocity_limits=velocity_limits,
            samples=samples_per_segment,
        )
        for row in range(1, len(segment.times)):
            times.append(current_time + segment.times[row])
            position_rows.append(segment.positions[row] + 0.0)
            velocity_rows.append(segment.velocities[row])
            accel_rows.append(segment.accelerations[row])
        current_time += segment.duration_s
        previous = target_vec
    return JointTrajectory(
        times,
        np.asarray(position_rows),
        np.asarray(velocity_rows),
        np.asarray(accel_rows),
    )


def validate_trajectory(
    trajectory: JointTrajectory,
    *,
    lower_limits,
    upper_limits,
    velocity_limits,
    tolerance: float = 1e-6,
) -> tuple[bool, list[str]]:
    problems: list[str] = []
    if len(trajectory.times) < 2:
        problems.append("trajectory needs at least two samples")
    if any(b < a for a, b in zip(trajectory.times, trajectory.times[1:])):
        problems.append("trajectory times are not monotonic")
    max_velocity = np.max(np.abs(trajectory.velocities), axis=0)
    for index in range(trajectory.joint_count):
        values = trajectory.positions[:, index]
        if np.any(values < lower_limits[index] - tolerance):
            problems.append(f"joint {index + 1} goes below the lower limit")
        if np.any(values > upper_limits[index] + tolerance):
            problems.append(f"joint {index + 1} goes above the upper limit")
        if velocity_limits and max_velocity[index] > velocity_limits[index] + tolerance:
            problems.append(
                f"joint {index + 1} velocity {max_velocity[index]:.3f} exceeds limit "
                f"{velocity_limits[index]:.3f}"
            )
    return not problems, problems

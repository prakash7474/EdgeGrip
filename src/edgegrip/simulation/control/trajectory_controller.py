"""Execute a quintic joint trajectory on the joint controller."""

from __future__ import annotations

from dataclasses import dataclass

from ..planning.trajectory import JointTrajectory, validate_trajectory
from ..safety.emergency_stop import EmergencyStop
from .joint_controller import JointController


@dataclass
class TrajectoryExecutionResult:
    status: str
    samples_executed: int = 0
    max_tracking_error_rad: float = 0.0
    final_error_rad: float = 0.0
    detail: str = ""

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "samples_executed": self.samples_executed,
            "max_tracking_error_rad": round(self.max_tracking_error_rad, 5),
            "final_error_rad": round(self.final_error_rad, 5),
            "detail": self.detail,
        }


class TrajectoryController:
    def __init__(
        self,
        controller: JointController,
        trajectory: JointTrajectory,
        emergency_stop: EmergencyStop | None = None,
        world=None,
        *,
        substeps_per_sample: int = 1,
        tolerance_rad: float = 0.05,
    ) -> None:
        self.controller = controller
        self.trajectory = trajectory
        self.emergency_stop = emergency_stop or EmergencyStop()
        self.world = world
        self.substeps_per_sample = max(1, int(substeps_per_sample))
        self.tolerance_rad = float(tolerance_rad)

    def validate(self) -> tuple[bool, list[str]]:
        limits = self.controller.limits()
        return validate_trajectory(
            self.trajectory,
            lower_limits=limits.lower,
            upper_limits=limits.upper,
            velocity_limits=limits.velocity,
        )

    def execute(self) -> TrajectoryExecutionResult:
        valid, problems = self.validate()
        if not valid:
            return TrajectoryExecutionResult(
                status="INVALID_TRAJECTORY",
                detail="; ".join(problems),
            )
        executed = 0
        max_error = 0.0
        final_error = 0.0
        for sample in self.trajectory.positions:
            try:
                self.emergency_stop.check()
            except Exception as exc:
                return TrajectoryExecutionResult(
                    status="EMERGENCY_STOP",
                    samples_executed=executed,
                    max_tracking_error_rad=max_error,
                    detail=getattr(exc, "reason", str(exc)),
                )
            target = tuple(float(v) for v in sample)
            self.controller.command(target)
            if self.world is not None and getattr(self.world, "connected", False):
                self.world.step(self.substeps_per_sample)
            actual = self.controller.joint_positions()
            error = max(abs(a - b) for a, b in zip(actual, target))
            max_error = max(max_error, error)
            final_error = error
            executed += 1
        status = "COMPLETED" if final_error <= self.tolerance_rad else "TRACKING_ERROR"
        return TrajectoryExecutionResult(
            status=status,
            samples_executed=executed,
            max_tracking_error_rad=max_error,
            final_error_rad=final_error,
            detail=(
                "trajectory executed"
                if status == "COMPLETED"
                else f"final tracking error {final_error:.4f} rad exceeds {self.tolerance_rad:.4f} rad"
            ),
        )

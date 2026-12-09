"""Joint-space control for the Panda arm.

Position control is the default and the only mode used by pick-and-place.
Velocity and torque modes are explicit alternatives; they are never mixed in
the same movement. Every target is range-checked against the discovered URDF
limits before a motor command is written.
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Iterable

from ..config import PandaSimConfig
from ..errors import SafetyViolation
from .loader import PandaRobotConfig

EPS = 1e-6


@dataclass
class JointState:
    name: str
    index: int
    position: float
    velocity: float
    applied_torque: float
    target: float
    lower: float
    upper: float
    max_velocity: float
    max_force: float

    def to_dict(self) -> dict[str, float | str]:
        return {
            "name": self.name,
            "index": self.index,
            "position_rad": round(self.position, 6),
            "position_deg": round(math.degrees(self.position), 3),
            "velocity_rad_s": round(self.velocity, 6),
            "applied_torque_nm": round(self.applied_torque, 5),
            "target_rad": round(self.target, 6),
            "lower_rad": round(self.lower, 6),
            "upper_rad": round(self.upper, 6),
            "max_velocity_rad_s": round(self.max_velocity, 5),
            "max_force_nm": round(self.max_force, 4),
        }


@dataclass
class MoveResult:
    status: str
    final_error: float
    elapsed_s: float
    steps: int
    reason: str = ""
    joints: list[float] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status == "COMPLETED"

    def to_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "final_error_rad": round(self.final_error, 6),
            "elapsed_s": round(self.elapsed_s, 4),
            "steps": self.steps,
            "reason": self.reason,
            "joints": [round(value, 6) for value in self.joints],
        }


class JointController:
    """Position/velocity/torque control over the seven arm joints."""

    def __init__(self, manager, robot: PandaRobotConfig, config: PandaSimConfig) -> None:
        self.manager = manager
        self.robot = robot
        self.config = config
        self._targets = list(robot.home_joints)
        self._torque_mode = False
        self._lock = threading.RLock()

    # ------------------------------------------------------------- read-back
    def read(self) -> list[JointState]:
        p, cid = self.manager.p, self.manager.client_id
        states: list[JointState] = []
        for index in self.robot.arm_joint_indices:
            spec = self.robot.joints[index]
            position, velocity, _, torque = p.getJointState(
                self.robot.body_id, index, physicsClientId=cid
            )
            states.append(
                JointState(
                    name=spec.name,
                    index=index,
                    position=float(position),
                    velocity=float(velocity),
                    applied_torque=float(torque),
                    target=float(self._targets[len(states)]),
                    lower=spec.lower,
                    upper=spec.upper,
                    max_velocity=spec.max_velocity,
                    max_force=spec.max_force,
                )
            )
        return states

    def positions(self) -> list[float]:
        return [state.position for state in self.read()]

    def velocities(self) -> list[float]:
        return [state.velocity for state in self.read()]

    # ------------------------------------------------------------ validation
    def validate_targets(self, targets: Iterable[float]) -> list[float]:
        values = [float(value) for value in targets]
        if len(values) != 7:
            raise SafetyViolation(
                f"expected 7 joint targets, got {len(values)}", code="JOINT_COUNT"
            )
        for spec, value in zip(
            (self.robot.joints[index] for index in self.robot.arm_joint_indices), values
        ):
            if math.isnan(value) or math.isinf(value):
                raise SafetyViolation(
                    f"{spec.name} target is not finite", code="JOINT_NAN"
                )
            if not spec.lower - EPS <= value <= spec.upper + EPS:
                raise SafetyViolation(
                    f"{spec.name} target {value:.4f} outside limits "
                    f"[{spec.lower:.4f}, {spec.upper:.4f}]",
                    code="JOINT_LIMIT",
                )
        return values

    def within_limits(self, targets: Iterable[float], tolerance: float = 0.0) -> list[str]:
        reasons = []
        for spec, value in zip(
            (self.robot.joints[index] for index in self.robot.arm_joint_indices),
            targets,
        ):
            if value < spec.lower - tolerance or value > spec.upper + tolerance:
                reasons.append(
                    f"{spec.name}={value:.4f} outside [{spec.lower:.4f}, {spec.upper:.4f}]"
                )
        return reasons

    # -------------------------------------------------------------- commands
    def _motor(self, index: int, position: float, *, force_scale: float = 1.0) -> None:
        p, cid = self.manager.p, self.manager.client_id
        spec = self.robot.joints[index]
        velocity = min(
            spec.max_velocity * self.config.joint_velocity_scale,
            self.config.max_joint_speed_rad_s,
        )
        p.setJointMotorControl2(
            self.robot.body_id,
            index,
            p.POSITION_CONTROL,
            targetPosition=float(position),
            force=spec.max_force * self.config.arm_force_scale * force_scale,
            maxVelocity=max(0.02, velocity),
            positionGain=self.config.position_gain,
            velocityGain=self.config.velocity_gain,
            physicsClientId=cid,
        )
        self._torque_mode = False

    def set_position(self, targets: Iterable[float], *, force_scale: float = 1.0) -> list[float]:
        values = self.validate_targets(targets)
        with self._lock:
            for index, value in zip(self.robot.arm_joint_indices, values):
                self._motor(index, value, force_scale=force_scale)
            self._targets = list(values)
        return values

    def set_velocity(self, velocities: Iterable[float], *, force_scale: float = 0.4) -> list[float]:
        values = [float(value) for value in velocities]
        if len(values) != 7:
            raise SafetyViolation("expected 7 joint velocities", code="JOINT_COUNT")
        with self._lock:
            for spec_index, value in zip(self.robot.arm_joint_indices, values):
                spec = self.robot.joints[spec_index]
                limit = min(spec.max_velocity, self.config.max_joint_speed_rad_s)
                clipped = max(-limit, min(limit, value))
                self.manager.p.setJointMotorControl2(
                    self.robot.body_id,
                    spec_index,
                    self.manager.p.VELOCITY_CONTROL,
                    targetVelocity=clipped,
                    force=spec.max_force * force_scale * self.config.arm_force_scale,
                    physicsClientId=self.manager.client_id,
                )
            self._torque_mode = False
        return values

    def enable_torque_mode(self) -> None:
        """Switch the arm joints to external torque control.

        Velocity motors are first given zero force so torque commands are not
        fought by the default motor model.
        """

        p, cid = self.manager.p, self.manager.client_id
        with self._lock:
            for index in self.robot.arm_joint_indices:
                p.setJointMotorControl2(
                    self.robot.body_id, index, p.VELOCITY_CONTROL, force=0,
                    physicsClientId=cid,
                )
            self._torque_mode = True

    def set_torque(self, torques: Iterable[float]) -> list[float]:
        values = [float(value) for value in torques]
        if len(values) != 7:
            raise SafetyViolation("expected 7 joint torques", code="JOINT_COUNT")
        limit = self.config.torque_mode_force
        clipped = [max(-limit, min(limit, value)) for value in values]
        if not self._torque_mode:
            self.enable_torque_mode()
        p, cid = self.manager.p, self.manager.client_id
        with self._lock:
            for index, torque in zip(self.robot.arm_joint_indices, clipped):
                p.setJointMotorControl2(
                    self.robot.body_id, index, p.TORQUE_CONTROL, force=torque,
                    physicsClientId=cid,
                )
        return clipped

    # -------------------------------------------------------------- movement
    def move_to(
        self,
        targets: Iterable[float],
        *,
        tolerance: float | None = None,
        timeout_s: float | None = None,
        abort_event: threading.Event | None = None,
        on_step: Callable[[], None] | None = None,
        force_scale: float = 1.0,
    ) -> MoveResult:
        """Drive to a target and wait for convergence (closed loop)."""

        values = self.set_position(targets, force_scale=force_scale)
        tolerance = self.config.joint_tolerance_rad if tolerance is None else tolerance
        timeout_s = self.config.motion_timeout_s if timeout_s is None else timeout_s
        start = time.perf_counter()
        steps = 0
        max_steps = max(1, int(timeout_s / self.config.time_step))
        error = float("inf")
        status = "TIMEOUT"
        reason = f"joint target not reached within {timeout_s:.1f}s"
        with self._lock:
            while steps < max_steps:
                if abort_event is not None and abort_event.is_set():
                    status = "ABORTED"
                    reason = "movement cancelled"
                    break
                self.manager.step(1)
                steps += 1
                current = self.positions()
                differences = [a - b for a, b in zip(values, current)]
                error = max(abs(value) for value in differences) if differences else 0.0
                if on_step is not None:
                    on_step()
                if self.manager.paused:
                    continue
                if error <= tolerance:
                    status = "COMPLETED"
                    reason = ""
                    break
                if steps % 240 == 0 and abort_event is not None and abort_event.is_set():
                    status = "ABORTED"
                    reason = "movement cancelled"
                    break
        return MoveResult(
            status=status,
            final_error=error,
            elapsed_s=time.perf_counter() - start,
            steps=steps,
            reason=reason,
            joints=self.positions(),
        )

    def hold(self) -> None:
        """Re-send the current targets (used after a reset or a mode switch)."""

        self.set_position(self._targets)

    def execute_trajectory(
        self,
        trajectory,
        *,
        abort_event: threading.Event | None = None,
        on_step: Callable[[], None] | None = None,
    ) -> MoveResult:
        """Execute a timestamped joint trajectory by sampling it every tick."""

        duration = float(getattr(trajectory, "duration_s", 0.0))
        if duration <= 0:
            return MoveResult("REJECTED", 0.0, 0.0, 0, "empty trajectory")
        start = time.perf_counter()
        steps = 0
        status = "COMPLETED"
        reason = ""
        total_steps = max(1, int(duration / self.config.time_step))
        with self._lock:
            for step in range(total_steps):
                if abort_event is not None and abort_event.is_set():
                    status = "ABORTED"
                    reason = "trajectory cancelled"
                    break
                t = step * self.config.time_step
                self.set_position(trajectory.sample(t))
                self.manager.step(1)
                steps += 1
                if on_step is not None:
                    on_step()
            if status == "COMPLETED":
                final = trajectory.sample(duration)
                self.set_position(final)
                self.manager.step(max(1, int(0.1 / self.config.time_step)))
                steps += max(1, int(0.1 / self.config.time_step))
                current = self.positions()
                error = max(abs(a - b) for a, b in zip(final, current))
                if error > self.config.joint_tolerance_rad * 2:
                    status = "TIMEOUT"
                    reason = f"trajectory endpoint error {error:.4f} rad"
            else:
                current = self.positions()
                error = max(
                    abs(a - b) for a, b in zip(trajectory.sample(steps * self.config.time_step), current)
                )
        return MoveResult(
            status=status,
            final_error=error,
            elapsed_s=time.perf_counter() - start,
            steps=steps,
            reason=reason,
            joints=list(current),
        )

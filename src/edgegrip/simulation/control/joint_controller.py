"""Six-joint position controller with feedback."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..robot.joints import JointState, JointLimits, make_joint_states
from ..robot.kinematics import RobotKinematics


@dataclass
class JointController:
    kinematics: RobotKinematics
    world: object | None = None
    body_id: int = -1
    joint_indices: tuple[int, ...] = ()
    target: tuple[float, ...] = field(default_factory=tuple)
    _positions: tuple[float, ...] = field(default_factory=tuple)
    _velocities: tuple[float, ...] = field(default_factory=tuple)
    position_gain: float = 0.3
    velocity_gain: float = 1.0

    def __post_init__(self) -> None:
        if not self.target:
            self.target = tuple(0.0 for _ in self.kinematics.joint_names)
        if not self._positions:
            self._positions = tuple(self.target)
        if not self._velocities:
            self._velocities = tuple(0.0 for _ in self.target)

    @property
    def joint_names(self) -> tuple[str, ...]:
        return self.kinematics.joint_names

    def limits(self) -> JointLimits:
        return JointLimits(
            lower=self.kinematics.lower_limits,
            upper=self.kinematics.upper_limits,
            velocity=self.kinematics.velocity_limits,
            effort=self.kinematics.effort_limits,
        )

    def command(self, joints) -> tuple[float, ...]:
        values = tuple(float(v) for v in joints)
        valid, problems = self.kinematics.validate_joints(values)
        if not valid:
            raise ValueError("; ".join(problems))
        self.target = values
        if self.world is not None and getattr(self.world, "connected", False) and self.body_id >= 0:
            self.world.set_motors(
                self.body_id,
                list(self.joint_indices),
                values,
                list(self.kinematics.effort_limits),
                list(self.kinematics.velocity_limits),
            )
        else:
            self._positions = values
        return values

    def feedback(self) -> list[JointState]:
        if (
            self.world is not None
            and getattr(self.world, "connected", False)
            and self.body_id >= 0
        ):
            states = self.world.get_state(self.body_id, self.joint_indices)
            positions = [float(item[0]) for item in states]
            velocities = [float(item[1]) for item in states]
            torques = [float(item[3]) for item in states]
            self._positions = tuple(positions)
            self._velocities = tuple(velocities)
            return make_joint_states(self.joint_names, positions, velocities, torques)
        return make_joint_states(
            self.joint_names,
            self._positions,
            self._velocities,
            [0.0] * len(self._positions),
        )

    def joint_positions(self) -> tuple[float, ...]:
        return tuple(state.position for state in self.feedback())

    def end_effector(self) -> dict:
        forward = self.kinematics.forward(self.joint_positions())
        return forward.to_dict()

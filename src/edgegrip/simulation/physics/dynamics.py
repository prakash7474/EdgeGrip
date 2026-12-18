"""Physics dynamics configuration for links and joints."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class JointDynamics:
    damping: float
    friction: float
    max_force: float
    max_velocity: float


def apply_link_dynamics(world, body_id: int, joint_info: list[dict], dynamics: list[JointDynamics]) -> None:
    """Apply damping, friction and motor limits to the loaded arm."""

    if not world.connected:
        return
    for info, settings in zip(joint_info, dynamics):
        index = info["index"]
        if info["type"] != 0:  # revolute in PyBullet is JOINT_REVOLUTE == 0
            continue
        world.change_dynamics(
            body_id,
            index,
            jointDamping=settings.damping,
            lateralFriction=settings.friction,
        )
        # Motors are configured on each command; remove default velocity motors.
        world.p.setJointMotorControl2(
            body_id,
            index,
            world.p.VELOCITY_CONTROL,
            targetVelocity=0.0,
            force=0.0,
            physicsClientId=world.client_id,
        )


def angular_momentum_estimate(inertia, angular_velocity) -> float:
    return sum(a * b for a, b in zip(inertia, angular_velocity))

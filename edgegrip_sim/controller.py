"""Low-level controller for the prototype gripper and virtual XYZ positioning stage."""
from __future__ import annotations


class GripperController:
    """Controls a two-finger proxy gripper; not a controller for real hardware."""

    def __init__(self, world, body_id: int, joints: dict[str, int]):
        self.world = world
        self.body_id = body_id
        self.joints = joints

    def command_fingers(self, target: float) -> None:
        cfg, p, cid = self.world.config, self.world.p, self.world.client_id
        if not 0.0 <= target <= 0.060:
            raise ValueError("Finger slide target must be between 0.0 and 0.060 metres")
        for name in ("left_finger_slide", "right_finger_slide"):
            p.setJointMotorControl2(
                self.body_id, self.joints[name], p.POSITION_CONTROL,
                targetPosition=target,
                force=cfg.gripper_force,
                maxVelocity=cfg.gripper_max_velocity,
                positionGain=0.25,
                velocityGain=1.0,
                physicsClientId=cid,
            )

    def open(self, steps: int = 180) -> None:
        self.command_fingers(self.world.config.gripper_open_position)
        self.world.step(steps)

    def close(self, steps: int | None = None) -> None:
        if steps is None:
            steps = self.world.config.close_duration_steps
        self.command_fingers(self.world.config.gripper_close_position)
        self.world.step(steps)

    def finger_positions(self) -> dict[str, float]:
        p, cid = self.world.p, self.world.client_id
        return {
            name: float(p.getJointState(self.body_id, index, physicsClientId=cid)[0])
            for name, index in self.joints.items()
        }


class VirtualXYZStage:
    """Kinematic positioning fixture used until the actual arm is modelled.

    The stage interpolates the end-effector base pose. It is a test fixture,
    not a dynamic robot arm and not evidence of real-arm kinematics.
    """

    def __init__(self, world, gripper_id: int):
        self.world = world
        self.gripper_id = gripper_id
        self.position = [0.0, 0.0, world.config.gripper_initial_z]

    def move_to(self, x: float, y: float, z: float, steps: int = 120) -> None:
        cfg = self.world.config
        # Conservative prototype workspace bounds; change after measuring the real mechanism.
        if not (-0.30 <= x <= 0.30 and -0.20 <= y <= 0.20 and 0.08 <= z <= 0.40):
            raise ValueError("Requested pose is outside the prototype simulation workspace")
        target = [float(x), float(y), float(z)]
        start = self.position.copy()
        p, cid = self.world.p, self.world.client_id
        for i in range(1, max(1, steps) + 1):
            alpha = i / max(1, steps)
            current = [a + (b - a) * alpha for a, b in zip(start, target)]
            p.resetBasePositionAndOrientation(
                self.gripper_id, current, [0, 0, 0, 1], physicsClientId=cid,
            )
            self.world.step(1)
        self.position = target

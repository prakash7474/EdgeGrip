"""Three independently controlled adaptive fingers."""

from __future__ import annotations

from .base import GripperBase


class AdaptiveThreeFingerGripper(GripperBase):
    tool_name = "three_finger"
    finger_count = 3
    min_opening_m = 0.0
    max_opening_m = 0.085
    open_angle_rad = -0.65
    closed_angle_rad = 0.15

    def __init__(self, config=None) -> None:
        super().__init__(config)
        from ..config import GRIPPER_URDFS

        self.urdf_path = GRIPPER_URDFS["three_finger"]
        self.max_opening_m = self.config.three_finger_max_opening_m
        self.min_opening_m = self.config.three_finger_min_opening_m
        self.state.max_opening_m = self.max_opening_m
        self.state.min_opening_m = self.min_opening_m
        self.state.opening_m = self.max_opening_m
        self.state.target_opening_m = self.max_opening_m

    @property
    def command_force(self) -> float:
        return float(self.config.three_finger_force_n)

    def angle_for_opening(self, opening_m: float) -> float:
        fraction = max(0.0, min(1.0, opening_m / max(self.max_opening_m, 1e-6)))
        return self.closed_angle_rad + fraction * (self.open_angle_rad - self.closed_angle_rad)

    def targets_for_opening(self, opening_m: float) -> list[float]:
        angle = self.angle_for_opening(opening_m)
        return [angle, angle, angle]

    def opening_from_positions(self, positions) -> float:
        if not positions:
            return self.state.opening_m
        angle = sum(float(v) for v in positions) / len(positions)
        span = self.open_angle_rad - self.closed_angle_rad
        fraction = max(0.0, min(1.0, (angle - self.closed_angle_rad) / span))
        return fraction * self.max_opening_m

    def command_independent(self, targets: list[float]) -> dict:
        """Command each finger independently, clamping to joint limits."""

        clamped = [
            max(self.open_angle_rad, min(self.closed_angle_rad, float(value)))
            for value in targets[:3]
        ]
        while len(clamped) < 3:
            clamped.append(self.closed_angle_rad)
        self.state.finger_positions = clamped
        if self.world is not None and self.world.connected and self.state.body_id >= 0:
            self.world.set_motors(
                self.state.body_id,
                list(self.joint_indices),
                clamped,
                [self.command_force] * len(clamped),
            )
        return self.state.to_dict()

    def adaptive_close(self, target_bodies, *, step_angle: float = 0.05) -> dict:
        """Close each finger until it detects contact, independently."""

        angles = list(self.state.finger_positions or [self.open_angle_rad] * 3)
        for index in range(3):
            while angles[index] < self.closed_angle_rad - 1e-9:
                angles[index] = min(self.closed_angle_rad, angles[index] + step_angle)
                targets = list(angles)
                self.command_independent(targets)
                if self.world is not None and self.world.connected:
                    self.world.step(4)
                    self.update_contacts(target_bodies)
                    if (
                        index < len(self.state.contacts_per_finger)
                        and self.state.contacts_per_finger[index] > 0
                    ):
                        break
        self.state.target_opening_m = self.opening_from_positions(angles)
        return self.state.to_dict()

    def validate_grasp(self, contacts_per_finger: list[int]) -> bool:
        # At least two of three fingers must touch the object.
        return sum(1 for value in contacts_per_finger[:3] if value > 0) >= 2

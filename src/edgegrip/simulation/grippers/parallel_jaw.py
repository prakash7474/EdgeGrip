"""Two-finger parallel-jaw gripper with synchronized movement."""

from __future__ import annotations

from .base import GripperBase


class ParallelJawGripper(GripperBase):
    tool_name = "parallel"
    finger_count = 2
    min_opening_m = 0.0
    max_opening_m = 0.085

    def __init__(self, config=None) -> None:
        super().__init__(config)
        self.urdf_path = self._urdf()
        self.max_opening_m = self.config.parallel_max_opening_m
        self.min_opening_m = self.config.parallel_min_opening_m
        self.state.max_opening_m = self.max_opening_m
        self.state.min_opening_m = self.min_opening_m
        self.state.opening_m = self.max_opening_m
        self.state.target_opening_m = self.max_opening_m
        self.__post_init_config()

    def _urdf(self):
        from ..config import GRIPPER_URDFS

        return GRIPPER_URDFS["parallel"]

    def __post_init_config(self) -> None:
        from ..config import GripperConfig

        cfg = self.config or GripperConfig()
        self.max_opening_m = cfg.parallel_max_opening_m
        self.min_opening_m = cfg.parallel_min_opening_m
        self.state.max_opening_m = self.max_opening_m
        self.state.min_opening_m = self.min_opening_m
        self.state.opening_m = self.max_opening_m
        self.state.target_opening_m = self.max_opening_m

    @property
    def command_force(self) -> float:
        return float(self.config.parallel_force_n)

    def targets_for_opening(self, opening_m: float) -> list[float]:
        travel = max(1e-6, self.max_opening_m / 2.0)
        half = max(0.0, min(travel, opening_m / 2.0))
        return [half, -half]

    def opening_from_positions(self, positions) -> float:
        if len(positions) < 2:
            return self.state.opening_m
        return max(0.0, abs(float(positions[0])) + abs(float(positions[1])))

    def validate_grasp(self, contacts_per_finger: list[int]) -> bool:
        # Parallel jaw grasps require both opposing fingers in contact.
        return len(contacts_per_finger) >= 2 and all(value > 0 for value in contacts_per_finger[:2])


class ParallelJawGripperConfigMixin:
    pass

"""Configuration for the EdgeGrip PyBullet prototype simulator."""
from dataclasses import dataclass


@dataclass(frozen=True)
class SimulationConfig:
    time_step: float = 1.0 / 240.0
    gravity: float = -9.81
    table_top_z: float = 0.025
    table_half_extents: tuple[float, float, float] = (0.40, 0.30, 0.025)
    initial_object_xy: tuple[float, float] = (-0.035, 0.0)
    gripper_initial_z: float = 0.25
    gripper_open_position: float = 0.0
    gripper_close_position: float = 0.055
    gripper_force: float = 45.0
    gripper_max_velocity: float = 0.12
    approach_duration_steps: int = 120
    close_duration_steps: int = 480
    lift_height: float = 0.08
    lift_duration_steps: int = 240
    gui_sleep: bool = True
    lateral_friction: float = 1.8
    spinning_friction: float = 0.02
    rolling_friction: float = 0.02

    @property
    def object_start_z(self) -> float:
        # The screwdriver handle radius is 18 mm; it rests on the table.
        return self.table_top_z + 0.018

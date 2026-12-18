"""Gripper base interface shared by both interchangeable tools."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from ..config import GripperConfig
from ..robot.kinematics import matrix_to_quaternion, quaternion_to_matrix, rotation_rpy


@dataclass
class GripperState:
    tool_name: str
    attached: bool = False
    opening_m: float = 0.0
    target_opening_m: float = 0.0
    min_opening_m: float = 0.0
    max_opening_m: float = 0.085
    finger_count: int = 2
    finger_positions: list[float] = field(default_factory=list)
    contacts_per_finger: list[int] = field(default_factory=list)
    finger_contacts: int = 0
    grasp_valid: bool = False
    body_id: int = -1

    def to_dict(self) -> dict:
        return {
            "tool_name": self.tool_name,
            "attached": self.attached,
            "opening_m": round(self.opening_m, 5),
            "target_opening_m": round(self.target_opening_m, 5),
            "min_opening_m": round(self.min_opening_m, 5),
            "max_opening_m": round(self.max_opening_m, 5),
            "finger_count": self.finger_count,
            "finger_positions": [round(v, 5) for v in self.finger_positions],
            "contacts_per_finger": list(self.contacts_per_finger),
            "finger_contacts": self.finger_contacts,
            "grasp_valid": self.grasp_valid,
            "body_id": self.body_id,
        }


class GripperBase:
    tool_name = "base"
    urdf_path: Path | None = None
    finger_count = 2
    joint_indices = (0, 1)

    def __init__(self, config: GripperConfig | None = None) -> None:
        self.config = config or GripperConfig()
        self.state = GripperState(
            tool_name=self.tool_name,
            finger_count=self.finger_count,
            min_opening_m=self.min_opening_m,
            max_opening_m=self.max_opening_m,
            opening_m=self.max_opening_m,
            target_opening_m=self.max_opening_m,
            finger_positions=[0.0] * self.finger_count,
            contacts_per_finger=[0] * self.finger_count,
        )
        self.world = None
        self.arm_body_id = -1
        self.constraint_id = -1

    # limits implemented by subclasses
    min_opening_m = 0.0
    max_opening_m = 0.085

    def clamp_opening(self, opening_m: float) -> float:
        return max(self.min_opening_m, min(self.max_opening_m, float(opening_m)))

    def targets_for_opening(self, opening_m: float) -> list[float]:
        raise NotImplementedError

    def opening_from_positions(self, positions) -> float:
        raise NotImplementedError

    def load(self, world, position, orientation) -> int:
        if self.urdf_path is None:
            raise ValueError(f"{self.tool_name} has no URDF")
        self.world = world
        self.state.body_id = world.load_urdf(
            self.urdf_path,
            base_position=position,
            base_orientation=orientation,
            fixed_base=False,
        )
        info = world.joint_info(self.state.body_id)
        movable = [item["index"] for item in info if item["type"] in (0, 1)]
        self.joint_indices = tuple(movable[: self.finger_count])
        self.state.attached = True
        return self.state.body_id

    def bind_arm(self, arm_body_id: int, constraint_id: int) -> None:
        self.arm_body_id = int(arm_body_id)
        self.constraint_id = int(constraint_id)
        self.state.attached = True

    def command(self, opening_m: float) -> dict:
        target = self.clamp_opening(opening_m)
        self.state.target_opening_m = target
        targets = self.targets_for_opening(target)
        self.state.finger_positions = list(targets)
        if self.world is not None and self.world.connected and self.state.body_id >= 0:
            self.world.set_motors(
                self.state.body_id,
                list(self.joint_indices),
                targets,
                [self.command_force] * len(targets),
            )
        return self.state.to_dict()

    @property
    def command_force(self) -> float:
        return 20.0

    def synchronize(self) -> None:
        if self.world is None or not self.world.connected or self.state.body_id < 0:
            self.state.opening_m = self.state.target_opening_m
            return
        states = self.world.get_state(self.state.body_id, self.joint_indices)
        positions = [float(item[0]) for item in states]
        if positions:
            self.state.finger_positions = positions
            self.state.opening_m = self.opening_from_positions(positions)

    def update_contacts(self, target_bodies) -> int:
        count = 0
        contacts: list[int] = []
        for link in self.joint_indices:
            per_finger = 0
            if self.world is not None and self.world.connected and self.state.body_id >= 0:
                for target in target_bodies:
                    points = self.world.contact_points(
                        self.state.body_id, int(target), link_a=link
                    )
                    per_finger += len(points)
            contacts.append(per_finger)
            count += per_finger
        self.state.contacts_per_finger = contacts
        self.state.finger_contacts = count
        self.state.grasp_valid = self.validate_grasp(contacts)
        return count

    def validate_grasp(self, contacts_per_finger: list[int]) -> bool:
        return sum(1 for value in contacts_per_finger if value > 0) >= min(2, self.finger_count)

    def set_contact_state(self, contacts_per_finger: list[int]) -> None:
        """Test hook to report contacts without a physics engine."""

        self.state.contacts_per_finger = list(contacts_per_finger)
        self.state.finger_contacts = sum(contacts_per_finger)
        self.state.grasp_valid = self.validate_grasp(self.state.contacts_per_finger)

    def detach(self) -> None:
        if self.world is not None and self.world.connected:
            if self.constraint_id >= 0:
                self.world.remove_constraint(self.constraint_id)
            if self.state.body_id >= 0:
                self.world.remove_body(self.state.body_id)
        self.constraint_id = -1
        self.state.body_id = -1
        self.state.attached = False


def quaternion_from_matrix(matrix: np.ndarray) -> tuple[float, float, float, float]:
    return matrix_to_quaternion(matrix)


def tool_mount_orientation(flange_rotation: np.ndarray) -> tuple[float, float, float, float]:
    """Orient the gripper so its local -Z (finger axis) matches flange +X."""

    rotate = rotation_rpy(0.0, -math.pi / 2.0, 0.0)
    return matrix_to_quaternion(flange_rotation @ rotate)


__all__ = [
    "GripperBase",
    "GripperState",
    "quaternion_from_matrix",
    "tool_mount_orientation",
    "quaternion_to_matrix",
]

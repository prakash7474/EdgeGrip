"""Simulated tool changer with a common mounting interface."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from ..config import GRIPPER_URDFS, GripperConfig
from ..robot.kinematics import RobotKinematics, matrix_to_quaternion
from .adaptive_three_finger import AdaptiveThreeFingerGripper
from .base import GripperBase, tool_mount_orientation
from .parallel_jaw import ParallelJawGripper


class ToolChangerError(RuntimeError):
    """Raised for invalid tool attachment or state."""


@dataclass
class ToolChanger:
    kinematics: RobotKinematics
    config: GripperConfig = field(default_factory=GripperConfig)
    world: object | None = None
    arm_body_id: int = -1
    flange_link_index: int = -1
    gripper: GripperBase | None = None
    tool_name: str | None = None
    attachment_valid: bool = False
    events: list[dict] = field(default_factory=list)

    @property
    def available_tools(self) -> tuple[str, ...]:
        return tuple(GRIPPER_URDFS.keys())

    @property
    def attached(self) -> bool:
        return self.gripper is not None and self.tool_name is not None and self.attachment_valid

    def _log(self, kind: str, detail: str) -> None:
        self.events.append({"kind": kind, "detail": detail})
        if len(self.events) > 50:
            self.events = self.events[-50:]

    def _create_gripper(self, tool_name: str) -> GripperBase:
        if tool_name == "parallel":
            return ParallelJawGripper(self.config)
        if tool_name == "three_finger":
            return AdaptiveThreeFingerGripper(self.config)
        raise ToolChangerError(
            f"unknown tool {tool_name!r}; available tools: {list(self.available_tools)}"
        )

    def attach(self, tool_name: str, joints: tuple[float, ...] | None = None) -> dict:
        if tool_name not in self.available_tools:
            raise ToolChangerError(
                f"unknown tool {tool_name!r}; available tools: {list(self.available_tools)}"
            )
        if joints is None:
            joints = tuple(
                (low + high) / 2.0
                for low, high in zip(self.kinematics.lower_limits, self.kinematics.upper_limits)
            )
            joints = (0.0, -0.8, 2.0, 0.0, 0.4, 0.0)
        forward = self.kinematics.forward(joints)
        flange_pos = tuple(float(v) for v in forward.flange[:3, 3])
        flange_rot = forward.flange[:3, :3]
        orientation = matrix_to_quaternion(flange_rot @ _rotation_y(-math.pi / 2.0))
        self.detach(reason="tool change")
        gripper = self._create_gripper(tool_name)
        if self.world is not None and getattr(self.world, "connected", False):
            body_id = gripper.load(self.world, flange_pos, orientation)
            mount_quat = list(matrix_to_quaternion(_rotation_y(-math.pi / 2.0)))
            constraint = self.world.create_constraint(
                self.arm_body_id,
                self.flange_link_index,
                body_id,
                parent_frame_position=(0.0195, 0.0, 0.0),
                child_frame_position=(0.0, 0.0, 0.008),
                parentFrameOrientation=mount_quat,
                childFrameOrientation=[0.0, 0.0, 0.0, 1.0],
            )
            # Disable self-collision between the arm links and the mounted gripper
            # so the tool flange and gripper base do not fight each other.
            p = getattr(self.world, "p", None)
            client_id = getattr(self.world, "client_id", -1)
            if p is not None and client_id >= 0:
                arm_links = [-1, *range(p.getNumJoints(self.arm_body_id, physicsClientId=client_id))]
                grip_links = [-1, *range(p.getNumJoints(body_id, physicsClientId=client_id))]
                for arm_link in arm_links:
                    for grip_link in grip_links:
                        p.setCollisionFilterPair(
                            self.arm_body_id,
                            body_id,
                            arm_link,
                            grip_link,
                            0,
                            physicsClientId=client_id,
                        )
            gripper.bind_arm(self.arm_body_id, constraint)
        else:
            gripper.state.attached = True
            gripper.state.body_id = -1
        self.gripper = gripper
        self.tool_name = tool_name
        self.attachment_valid = self._validate_attachment()
        self._log("attach", tool_name)
        return self.status()

    def _validate_attachment(self) -> bool:
        if self.gripper is None or self.tool_name is None:
            return False
        if self.world is not None and getattr(self.world, "connected", False):
            return (
                self.gripper.state.body_id >= 0
                and self.gripper.constraint_id >= 0
                and self.gripper.world is self.world
            )
        return self.gripper.state.attached

    def detach(self, reason: str = "operator detach") -> dict:
        if self.gripper is not None:
            self.gripper.detach()
            self._log("detach", f"{self.tool_name}: {reason}")
        self.gripper = None
        self.tool_name = None
        self.attachment_valid = False
        return self.status()

    def opening_command(self, opening_m: float) -> dict:
        if not self.attached or self.gripper is None:
            raise ToolChangerError("attach a gripper before commanding it")
        return self.gripper.command(opening_m)

    def adaptive_close(self, target_bodies) -> dict:
        if not self.attached or self.gripper is None:
            raise ToolChangerError("attach a gripper before commanding it")
        if isinstance(self.gripper, AdaptiveThreeFingerGripper):
            return self.gripper.adaptive_close(target_bodies)
        return self.gripper.command(0.0)

    def synchronize(self) -> None:
        if self.gripper is not None:
            self.gripper.synchronize()

    def update_contacts(self, target_bodies) -> int:
        if self.gripper is None:
            return 0
        return self.gripper.update_contacts(target_bodies)

    def check_attachment_collision(self, environment_bodies=()) -> list[str]:
        """Collision check after attachment against workcell bodies."""

        problems: list[str] = []
        if self.gripper is None or self.gripper.state.body_id < 0:
            return problems
        if self.world is None or not getattr(self.world, "connected", False):
            return problems
        for body in environment_bodies:
            points = self.world.contact_points(self.gripper.state.body_id, int(body))
            if points:
                problems.append(f"attached tool contacts environment body {body}")
        return problems

    def status(self) -> dict:
        return {
            "attached": self.attached,
            "tool_name": self.tool_name,
            "available_tools": list(self.available_tools),
            "attachment_valid": self.attachment_valid,
            "gripper": self.gripper.state.to_dict() if self.gripper else None,
            "events": list(self.events[-10:]),
        }


def _rotation_y(angle: float) -> np.ndarray:
    c, s = math.cos(angle), math.sin(angle)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]], dtype=float)

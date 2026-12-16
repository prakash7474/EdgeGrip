"""High-level gripper opening/closing controller."""

from __future__ import annotations

from ..grippers.tool_changer import ToolChanger, ToolChangerError


class GripperController:
    def __init__(self, tool_changer: ToolChanger) -> None:
        self.tool_changer = tool_changer

    def attach(self, tool_name: str, joints=None) -> dict:
        return self.tool_changer.attach(tool_name, joints=joints)

    def detach(self, reason: str = "operator detach") -> dict:
        return self.tool_changer.detach(reason=reason)

    def open(self) -> dict:
        gripper = self.tool_changer.gripper
        if gripper is None or not self.tool_changer.attached:
            raise ToolChangerError("attach a gripper before commanding it")
        return self.tool_changer.opening_command(gripper.max_opening_m)

    def close(self) -> dict:
        gripper = self.tool_changer.gripper
        if gripper is None or not self.tool_changer.attached:
            raise ToolChangerError("attach a gripper before commanding it")
        return self.tool_changer.opening_command(gripper.min_opening_m)

    def set_opening(self, opening_m: float) -> dict:
        return self.tool_changer.opening_command(opening_m)

    def contacts(self, target_bodies=()) -> int:
        return self.tool_changer.update_contacts(target_bodies)

    def status(self) -> dict:
        return self.tool_changer.status()

"""Deterministic in-process stand-in for the PyBullet simulator.

It exists so the dashboard, the API contract and the full task pipeline can be
tested without a physics engine. It is **not** a physics simulation and is
labelled ``backend=mock, physics=false`` everywhere. Object poses are its own
fixture, never perception input: detections come from a separate perception
adapter and are mapped through the camera calibration.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .calibration import TableCalibration, pinhole_homography
from .config import LabConfig, ToolPlacement, default_scene
from .motion.kinematics import ArmKinematics
from .tools import TOOL_CATALOG
from .types import BackendKind, utc_now


@dataclass
class MockObject:
    name: str
    label: str
    x: float
    y: float
    z: float
    yaw_rad: float
    length_m: float
    width_m: float
    height_m: float
    attached: bool = False

    def to_dict(self) -> dict:
        return {
            "object": self.name,
            "label": self.label,
            "position": {"x": self.x, "y": self.y, "z": self.z},
            "yaw_deg": round(math.degrees(self.yaw_rad), 2),
            "attached": self.attached,
        }


@dataclass
class MockBackend:
    config: LabConfig
    placements: tuple[ToolPlacement, ...] = field(default_factory=default_scene)
    objects: list[MockObject] = field(default_factory=list)
    joints: tuple[float, ...] = field(default_factory=tuple)
    finger_opening: float = 0.075
    contacts: int = 0
    connected: bool = False
    fail_grasp: bool = False
    tool_name: str = "parallel"
    tool_attached: bool = True
    opening_m: float = 0.085
    command_log: list[dict] = field(default_factory=list)
    name: str = BackendKind.MOCK.value
    physics: bool = False
    ground_truth: bool = True

    def __post_init__(self) -> None:
        self.kinematics = ArmKinematics(self.config.arm)
        self.calibration = pinhole_homography(self.config.camera)
        self.joints = tuple(self.config.arm.home_joints)
        self.tool_name = self.config.default_tool
        if not self.objects:
            self.objects = [self._make_object(placement) for placement in self.placements]

    # ------------------------------------------------------------------ setup
    def _make_object(self, placement: ToolPlacement) -> MockObject:
        spec = TOOL_CATALOG[placement.name]
        return MockObject(
            name=spec.name,
            label=spec.label,
            x=placement.x,
            y=placement.y,
            z=self.config.table_top_z + spec.height_m / 2.0,
            yaw_rad=math.radians(placement.yaw_deg),
            length_m=spec.length_m,
            width_m=spec.width_m,
            height_m=spec.height_m,
        )

    def connect(self) -> None:
        self.connected = True

    def close(self) -> None:
        self.connected = False

    def reset(self) -> None:
        self.objects = [self._make_object(placement) for placement in self.placements]
        self.joints = tuple(self.config.arm.home_joints)
        self.tool_name = self.config.default_tool
        self.tool_attached = True
        self.opening_m = self.config.hand.max_opening_m
        self.finger_opening = self.config.hand.open_position_m
        self.contacts = 0
        self.connected = True
        self.command_log.append({"action": "reset", "timestamp": utc_now()})

    # --------------------------------------------------------------- commands
    def get_joint_positions(self) -> tuple[float, ...]:
        return tuple(self.joints)

    def command_joints(self, joints: tuple[float, ...]) -> None:
        if len(joints) != 6:
            raise ValueError("the six-axis arm expects six joint values")
        allowed, problems = self.kinematics.within_limits(tuple(float(v) for v in joints))
        if not allowed:
            raise ValueError("; ".join(problems))
        self.joints = tuple(float(value) for value in joints)
        self.command_log.append({"action": "joints", "joints": list(self.joints)})

    def command_fingers(self, opening_m: float) -> None:
        if not self.tool_attached:
            raise RuntimeError("attach a gripper before commanding it")
        self.finger_opening = float(opening_m)
        self.opening_m = float(opening_m)
        self.command_log.append({"action": "fingers", "opening_m": self.finger_opening})
        if self.finger_opening > self.config.hand.max_opening_m * 0.6:
            if self.contacts:
                self._detach()
            return
        self._attempt_grasp()

    def set_tool(self, tool_name: str) -> dict:
        if tool_name not in self.config.supported_tools:
            raise ValueError(f"unknown tool {tool_name!r}")
        if self.tool_attached and self.contacts:
            self._detach()
        self.tool_name = tool_name
        self.tool_attached = True
        self.opening_m = self.config.hand.max_opening_m
        self.command_log.append({"action": "attach_tool", "tool": tool_name})
        return self.tool_status()

    def detach_tool(self) -> dict:
        if self.tool_attached and self.contacts:
            self._detach()
        self.tool_attached = False
        self.command_log.append({"action": "detach_tool", "tool": self.tool_name})
        return self.tool_status()

    def tool_status(self) -> dict:
        return {
            "attached": self.tool_attached,
            "tool_name": self.tool_name if self.tool_attached else None,
            "available_tools": list(self.config.supported_tools),
            "attachment_valid": self.tool_attached,
            "gripper": {
                "tool_name": self.tool_name,
                "attached": self.tool_attached,
                "opening_m": self.opening_m,
                "max_opening_m": self.config.hand.max_opening_m,
                "min_opening_m": self.config.hand.min_opening_m,
                "finger_count": self.config.hand.finger_count if self.tool_name == "three_finger" else 2,
                "finger_contacts": self.contacts,
                "grasp_valid": self.contacts > 0,
            },
        }

    def end_effector_pose(self) -> dict:
        return self.kinematics.end_effector_pose(self.joints)

    def joint_states(self) -> list[dict]:
        return [
            {
                "name": name,
                "index": index,
                "position": round(float(value), 5),
                "position_deg": round(math.degrees(float(value)), 2),
                "velocity": 0.0,
                "applied_torque": 0.0,
            }
            for index, (name, value) in enumerate(zip(self.config.arm.joint_names, self.joints))
        ]

    def _attempt_grasp(self) -> None:
        if not self.tool_attached:
            self.contacts = 0
            return
        tip = self.kinematics.tip_position(self.joints)
        target = min(self.objects, key=lambda item: self._axis_distance(item, tip))
        distance = self._axis_distance(target, tip)
        # A grasp closes around the tool's handle line, not its bounding-box
        # centre, so contact is evaluated against the major axis segment.
        within_reach = distance <= 0.035 and abs(target.z - tip[2]) <= 0.05
        spec = TOOL_CATALOG[target.name]
        can_hold = spec.grasp_width_m + 0.012 <= self.config.hand.max_opening_m
        if self.fail_grasp or not within_reach or not can_hold:
            self.contacts = 0
            return
        self.contacts = self.config.hand.finger_count
        target.attached = True

    def _axis_distance(self, item: MockObject, point: tuple[float, float, float]) -> float:
        """Distance from the tool tip to the object's major-axis segment."""

        half = item.length_m * 0.45
        ax, ay = math.cos(item.yaw_rad), math.sin(item.yaw_rad)
        dx, dy = point[0] - item.x, point[1] - item.y
        t = max(-half, min(half, dx * ax + dy * ay))
        nearest_x, nearest_y = item.x + ax * t, item.y + ay * t
        return math.hypot(nearest_x - point[0], nearest_y - point[1])

    def _detach(self) -> None:
        for item in self.objects:
            item.attached = False
        self.contacts = 0

    def step(self, steps: int = 1) -> None:
        tip = self.kinematics.tip_position(self.joints)
        for item in self.objects:
            if item.attached:
                item.x = tip[0]
                item.y = tip[1]
                item.z = tip[2] - self.config.nominal_height_m * 0.25

    def finger_contacts(self) -> int:
        return self.contacts

    def object_height_near(self, x: float, y: float, tolerance_m: float = 0.06) -> float | None:
        candidates = [
            item for item in self.objects
            if math.hypot(item.x - x, item.y - y) <= tolerance_m
        ]
        if not candidates:
            return None
        nearest = min(candidates, key=lambda item: math.hypot(item.x - x, item.y - y))
        return nearest.z

    # --------------------------------------------------------------- rendering
    def render_frame(self):
        """Draw a simple labelled simulation frame with Pillow (no physics)."""

        from PIL import Image, ImageDraw

        width, height = self.config.camera.width, self.config.camera.height
        image = Image.new("RGB", (width, height), (16, 24, 32))
        draw = ImageDraw.Draw(image)
        table = self.config.table_half_extents
        corners_table = [
            (-table[0], -table[1]), (table[0], -table[1]),
            (table[0], table[1]), (-table[0], table[1]),
        ]
        corners_px = [self.calibration.table_point_to_image(x, y) for x, y in corners_table]
        draw.polygon(corners_px, fill=(96, 70, 44), outline=(150, 120, 80))

        for item in self.objects:
            spec = TOOL_CATALOG[item.name]
            half_l, half_w = item.length_m / 2.0, item.width_m / 2.0
            cos, sin = math.cos(item.yaw_rad), math.sin(item.yaw_rad)
            local = [(-half_l, -half_w), (half_l, -half_w), (half_l, half_w), (-half_l, half_w)]
            points = [
                self.calibration.table_point_to_image(
                    item.x + dx * cos - dy * sin, item.y + dx * sin + dy * cos
                )
                for dx, dy in local
            ]
            fill = tuple(int(channel * 255) for channel in spec.parts[0].color[:3]) if spec.parts else (150, 150, 150)
            draw.polygon(points, fill=fill, outline=(230, 230, 230))
            if item.attached:
                draw.ellipse(
                    (points[0][0] - 4, points[0][1] - 4, points[0][0] + 4, points[0][1] + 4),
                    fill=(110, 230, 160),
                )

        for _, start, end in self.kinematics.link_segments(self.joints):
            start_px = self.calibration.table_point_to_image(start[0], start[1])
            end_px = self.calibration.table_point_to_image(end[0], end[1])
            draw.line([start_px, end_px], fill=(150, 200, 240), width=6)
        draw.text((10, 10), "MOCK SIMULATION - NOT A PHYSICS RESULT", fill=(255, 211, 77))
        return image

    @property
    def calibration_matrix(self) -> TableCalibration:
        return self.calibration

    def scene(self) -> dict:
        return {
            "backend": self.name,
            "physics": self.physics,
            "ground_truth": True,
            "evaluation_only": True,
            "objects": [item.to_dict() for item in self.objects],
            "joints": list(self.joints),
        }

    def status(self) -> dict:
        return {
            "backend": self.name,
            "physics": self.physics,
            "connected": self.connected,
            "ground_truth_available": self.ground_truth,
            "labels": {
                "backend": "MOCK SIMULATION",
                "physics": "no rigid-body physics",
                "ground_truth": "evaluation only",
            },
        }

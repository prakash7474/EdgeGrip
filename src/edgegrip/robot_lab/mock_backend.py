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
from .cameras import camera_for_view, normalize_view_name
from .config import LabConfig, ToolPlacement, default_scene
from .motion.kinematics import ArmKinematics
from .tools import TOOL_CATALOG
from .types import BackendKind, utc_now

_BOX_FACES = (
    ((0, 1, 3, 2), 0.80),
    ((4, 5, 7, 6), 1.05),
    ((0, 1, 5, 4), 0.92),
    ((2, 3, 7, 6), 0.92),
    ((0, 2, 6, 4), 0.86),
    ((1, 3, 7, 5), 0.98),
)
_TOP_FACE = (((1, 3, 7, 5), 0.98),)
_ARM_ORANGE = (238, 120, 24)
_ARM_LIGHT = (232, 235, 239)
_ARM_OUTLINE = (150, 154, 160)
_GRIPPER_DARK = (32, 36, 42)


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
        self.command_log.append(
            {"action": "fingers", "opening_m": self.finger_opening}
        )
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
                "finger_count": (
                    self.config.hand.finger_count
                    if self.tool_name == "three_finger"
                    else 2
                ),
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
            for index, (name, value) in enumerate(
                zip(self.config.arm.joint_names, self.joints)
            )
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
    def camera(
        self,
        view: str = "overview",
        *,
        zoom: float = 1.0,
        orbit_yaw_deg: float = 0.0,
        orbit_pitch_deg: float = 0.0,
    ):
        return camera_for_view(
            self.config,
            normalize_view_name(view),
            joints=self.joints,
            zoom=zoom,
            orbit_yaw_deg=orbit_yaw_deg,
            orbit_pitch_deg=orbit_pitch_deg,
        )

    def set_pose(self, name: str) -> tuple[float, ...]:
        poses = self.config.arm.named_poses
        if name not in poses:
            raise ValueError(
                f"unknown pose {name!r}; choose one of {sorted(poses)}"
            )
        self.command_joints(tuple(poses[name]))
        return self.joints

    @staticmethod
    def _shade(color: tuple[int, int, int], factor: float) -> tuple[int, int, int]:
        return tuple(max(0, min(255, int(channel * factor))) for channel in color)

    def _draw_box(
        self,
        draw,
        pose,
        center: tuple[float, float, float],
        half: tuple[float, float, float],
        color: tuple[int, int, int],
    ) -> None:
        cx, cy, cz = center
        hx, hy, hz = half
        corners = [
            (cx + sx * hx, cy + sy * hy, cz + sz * hz)
            for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)
        ]
        top_only = abs(float(pose.forward[2])) > 0.9
        faces = _TOP_FACE if top_only else _BOX_FACES
        projected = []
        for face, shade in faces:
            points = [pose.project(corners[index]) for index in face]
            if any(point is None for point in points):
                continue
            depth = sum(point[2] for point in points) / len(points)
            screen = [(point[0], point[1]) for point in points]
            projected.append((depth, shade, screen))
        projected.sort(key=lambda item: item[0], reverse=True)
        for _, shade, screen in projected:
            fill = self._shade(color, shade)
            outline = self._shade(color, 0.75)
            draw.polygon(screen, fill=fill, outline=outline)

    def _draw_workcell(self, draw, pose) -> None:
        top = self.config.table_top_z
        table_hx, table_hy = self.config.table_half_extents
        self._draw_box(
            draw, pose,
            (0.0, 0.0, top - 0.015), (table_hx, table_hy, 0.015),
            (178, 182, 188),
        )
        tray_x, tray_y = self.config.tray_center
        tray_hx, tray_hy = self.config.tray_half_extents
        self._draw_box(
            draw, pose,
            (tray_x, tray_y, top + 0.001), (tray_hx, tray_hy, 0.003),
            (198, 201, 206),
        )
        ped_x, ped_y = self.config.pedestal_center
        ped_hx, ped_hy = self.config.pedestal_half_extents
        column_h = top - 0.03
        self._draw_box(
            draw, pose,
            (ped_x, ped_y, column_h / 2.0),
            (max(0.04, ped_hx - 0.03), max(0.04, ped_hy - 0.03), column_h / 2.0),
            (86, 92, 100),
        )
        self._draw_box(
            draw, pose,
            (ped_x, ped_y, top - 0.015), (ped_hx, ped_hy, 0.015),
            (100, 106, 114),
        )
        for obstacle in self.config.obstacles:
            self._draw_box(
                draw, pose,
                (obstacle.x, obstacle.y, obstacle.z_center),
                (obstacle.half_x, obstacle.half_y, obstacle.half_z),
                (92, 98, 108),
            )

    def _draw_tool(self, draw, pose, item: MockObject) -> None:
        spec = TOOL_CATALOG[item.name]
        top = self.config.table_top_z
        cos, sin = math.cos(item.yaw_rad), math.sin(item.yaw_rad)
        for part in spec.parts:
            px, py, pz = part.origin
            ox = item.x + px * cos - py * sin
            oy = item.y + px * sin + py * cos
            oz = top + spec.height_m * 0.5 + pz
            part_color = tuple(int(channel * 255) for channel in part.color[:3])
            if part.kind == "box":
                sx, sy, sz = part.size
                half = (
                    max(sx, 0.006) / 2.0,
                    max(sy, 0.006) / 2.0,
                    max(sz, 0.006) / 2.0,
                )
                self._draw_box(draw, pose, (ox, oy, oz), half, part_color)
            elif part.kind == "cylinder":
                radius = max(0.008, float(part.size[0]))
                length = max(0.02, float(part.size[1]))
                half = (
                    (length / 2.0, radius, radius)
                    if abs(part.rpy[1]) > 0.5
                    else (radius, radius, length / 2.0)
                )
                self._draw_box(draw, pose, (ox, oy, oz), half, part_color)
        if item.attached:
            point = pose.project((item.x, item.y, top + item.height_m + 0.02))
            if point is not None:
                draw.ellipse(
                    (point[0] - 5, point[1] - 5, point[0] + 5, point[1] + 5),
                    fill=(110, 230, 160),
                )

    def _draw_arm(self, draw, pose) -> None:
        focal = pose.focal_px
        segments = list(self.kinematics.link_segments(self.joints))
        for name, start, end in segments:
            p0 = pose.project(start)
            p1 = pose.project(end)
            if p0 is None or p1 is None:
                continue
            depth = max(0.2, (p0[2] + p1[2]) / 2.0)
            thickness = 0.045 if name == "hand" else 0.052
            line_width = max(4, int(focal * thickness / depth))
            draw.line(
                [(p0[0], p0[1]), (p1[0], p1[1])],
                fill=_ARM_OUTLINE, width=line_width + 4,
            )
            draw.line(
                [(p0[0], p0[1]), (p1[0], p1[1])],
                fill=_ARM_LIGHT, width=line_width,
            )
            for point in (p0, p1):
                radius = max(4, int(focal * 0.034 / max(0.2, point[2])))
                draw.ellipse(
                    (
                        point[0] - radius, point[1] - radius,
                        point[0] + radius, point[1] + radius,
                    ),
                    fill=_ARM_ORANGE,
                )
        hand = next((end for name, _, end in segments if name == "hand"), None)
        if hand is not None:
            projected_hand = pose.project(hand)
            if projected_hand is not None:
                radius = max(
                    4, int(focal * 0.035 / max(0.2, projected_hand[2]))
                )
                draw.ellipse(
                    (
                        projected_hand[0] - radius,
                        projected_hand[1] - radius,
                        projected_hand[0] + radius,
                        projected_hand[1] + radius,
                    ),
                    fill=_GRIPPER_DARK,
                )

    def render_frame(
        self,
        view: str = "overview",
        *,
        zoom: float = 1.0,
        orbit_yaw_deg: float = 0.0,
        orbit_pitch_deg: float = 0.0,
    ):
        """Draw a simple view-projected simulation frame with Pillow (no physics)."""

        from PIL import Image, ImageDraw

        width, height = self.config.camera.width, self.config.camera.height
        pose = self.camera(
            view,
            zoom=zoom,
            orbit_yaw_deg=orbit_yaw_deg,
            orbit_pitch_deg=orbit_pitch_deg,
        )
        image = Image.new("RGB", (width, height), (166, 171, 178))
        draw = ImageDraw.Draw(image)
        self._draw_workcell(draw, pose)
        for item in self.objects:
            self._draw_tool(draw, pose, item)
        self._draw_arm(draw, pose)
        draw.text(
            (10, 10),
            "MOCK SIMULATION - NOT A PHYSICS RESULT",
            fill=(44, 48, 56),
        )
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

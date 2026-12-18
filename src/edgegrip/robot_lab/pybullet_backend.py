"""PyBullet backend for the Robot Lab using EdgeGrip Simulation V2.

The backend wraps :class:`edgegrip.simulation.engine.SimulationEngine` so the
6-DOF arm, workcell, tool changer, sensors, controllers and planners all come
from the single authoritative simulation package. PyBullet is optional: when
the package is missing or blocked, the engine falls back to the mock backend.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .backend import BackendUnavailable
from .calibration import pinhole_homography
from .config import ASSETS_DIR, LabConfig, ToolPlacement, default_scene
from .tools import TOOL_CATALOG

ARM_JOINT_NAMES = (
    "J1_base",
    "J2_shoulder",
    "J3_elbow",
    "J4_wrist_roll",
    "J5_wrist_pitch",
    "J6_wrist_yaw",
)
FINGER_JOINT_NAMES = ("left_jaw_joint", "right_jaw_joint")


@dataclass
class PyBulletBackend:
    config: LabConfig
    placements: tuple[ToolPlacement, ...] = field(default_factory=default_scene)
    name: str = "pybullet"
    physics: bool = True
    ground_truth: bool = True
    engine: object | None = None
    client_id: int = -1
    arm_joints: dict[str, int] = field(default_factory=dict)
    tool_bodies: dict[str, int] = field(default_factory=dict)
    attached_body: int = -1
    _last_joints: tuple[float, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        self.calibration = pinhole_homography(self.config.camera)
        self._last_joints = tuple(self.config.arm.home_joints)

    # ------------------------------------------------------------------ setup
    def connect(self) -> None:
        if self.engine is not None and getattr(self.engine, "started", False):
            self.client_id = getattr(self.engine.world, "client_id", -1)
            return
        try:
            import pybullet  # noqa: F401
        except Exception as exc:
            raise BackendUnavailable(f"pybullet is not usable: {exc}") from exc
        try:
            from edgegrip.simulation.config import (
                CameraConfig,
                PhysicsConfig,
                SimulationConfig,
                load_robot_spec,
            )
            from edgegrip.simulation.engine import SimulationEngine

            sim_config = SimulationConfig(
                robot=load_robot_spec(),
                physics=PhysicsConfig(gui=self.config.gui),
                camera=CameraConfig(
                    width=self.config.camera.width,
                    height=self.config.camera.height,
                    fov_deg=self.config.camera.fov_deg,
                    eye=self.config.camera.eye,
                    target=self.config.camera.target,
                    up=self.config.camera.up,
                ),
                base_position=(
                    self.config.arm.base_x,
                    self.config.arm.base_y,
                    self.config.arm.base_z,
                ),
                default_tool=self.config.default_tool,
                table_top_z=self.config.table_top_z,
                table_half_extents=self.config.table_half_extents,
                tool_tip_offset_m=self.config.arm.tool_length_m,
            )
            engine = SimulationEngine(sim_config, gui=self.config.gui)
            engine.start()
        except Exception as exc:
            raise BackendUnavailable(f"PyBullet Simulation V2 failed to start: {exc}") from exc
        self.engine = engine
        self.client_id = engine.world.client_id
        self.arm_joints = {
            name: int(index)
            for name, index in zip(ARM_JOINT_NAMES, engine.arm_joint_indices)
        }
        self._build_tools()
        try:
            self.command_joints(tuple(self.config.arm.home_joints))
        except Exception:
            pass

    def _build_tools(self) -> None:
        engine = self.engine
        self.tool_bodies.clear()
        for placement in self.placements:
            spec = TOOL_CATALOG[placement.name]
            path = ASSETS_DIR / "tools" / f"{spec.name}.urdf"
            body = engine.add_urdf_object(
                spec.name,
                path,
                position=[
                    placement.x,
                    placement.y,
                    self.config.table_top_z + spec.height_m / 2.0,
                ],
                yaw=math.radians(placement.yaw_deg),
                mass=spec.mass_kg,
                friction=1.8,
                label=spec.label,
            )
            self.tool_bodies[spec.name] = int(body)

    def close(self) -> None:
        if self.engine is not None:
            try:
                self.engine.close()
            except Exception:
                pass
        self.engine = None
        self.client_id = -1

    def reset(self) -> None:
        if self.engine is not None:
            self.engine.reset()
            self._build_tools()
            self.attached_body = -1
            self._last_joints = tuple(self.config.arm.home_joints)
            try:
                self.command_joints(self._last_joints)
            except Exception:
                pass

    # --------------------------------------------------------------- commands
    def get_joint_positions(self) -> tuple[float, ...]:
        if self.engine is None or not self.engine.started:
            return self._last_joints
        positions = tuple(float(v) for v in self.engine.joint_positions())
        self._last_joints = positions
        return positions

    def command_joints(self, joints: tuple[float, ...]) -> None:
        if self.engine is None or not self.engine.started:
            raise BackendUnavailable("PyBullet backend is not connected")
        values = tuple(float(v) for v in joints)
        self.engine.command_joints(values)
        self._last_joints = values

    def command_fingers(self, opening_m: float) -> None:
        if self.engine is None or not self.engine.started:
            raise BackendUnavailable("PyBullet backend is not connected")
        tool = self.engine.tool_changer
        if not tool.attached:
            raise RuntimeError("attach a gripper before commanding it")
        self.engine.gripper_command(float(opening_m), steps=30)
        if opening_m > self.config.hand.max_opening_m * 0.6:
            if self.attached_body >= 0:
                self.engine._release_object(self.attached_body)
                self.attached_body = -1
            return
        contacts = self.engine.tool_changer.update_contacts(list(self.tool_bodies.values()))
        gripper = tool.gripper
        if contacts > 0 and gripper is not None and gripper.state.grasp_valid and self.attached_body < 0:
            tip = self.engine.end_effector_pose()["tool_tip"]
            candidates = []
            for name, body in self.tool_bodies.items():
                position, _ = self.engine.world.body_pose(body)
                candidates.append((math.hypot(position[0] - tip["x"], position[1] - tip["y"]), body, name))
            if candidates:
                _, body, name = min(candidates)
                constraint = self.engine._attach_object(body)
                if constraint is not None:
                    self.attached_body = body
                    entry = self.engine.urdf_objects.get(name)
                    if entry is not None:
                        entry["attached"] = True
                    self.engine.world.step(4)

    def set_tool(self, tool_name: str) -> dict:
        if self.engine is None or not self.engine.started:
            raise BackendUnavailable("PyBullet backend is not connected")
        if self.attached_body >= 0:
            self.engine._release_object(self.attached_body)
            self.attached_body = -1
        self.engine.select_tool(tool_name)
        return self.tool_status()

    def detach_tool(self) -> dict:
        if self.engine is None or not self.engine.started:
            raise BackendUnavailable("PyBullet backend is not connected")
        if self.attached_body >= 0:
            self.engine._release_object(self.attached_body)
            self.attached_body = -1
        self.engine.detach_tool()
        return self.tool_status()

    def tool_status(self) -> dict:
        if self.engine is None or not self.engine.started:
            return {
                "attached": False,
                "tool_name": None,
                "available_tools": list(self.config.supported_tools),
                "attachment_valid": False,
                "gripper": None,
            }
        return self.engine.tool_changer.status()

    def end_effector_pose(self) -> dict:
        if self.engine is None or not self.engine.started:
            from .motion.kinematics import ArmKinematics

            return ArmKinematics(self.config.arm).end_effector_pose(self._last_joints)
        return self.engine.end_effector_pose()

    def joint_states(self) -> list[dict]:
        if self.engine is None or not self.engine.started:
            return []
        return self.engine.joint_states()

    def step(self, steps: int = 1) -> None:
        if self.engine is None or not self.engine.started:
            return
        self.engine.step(steps)

    def finger_contacts(self) -> int:
        if self.engine is None or not self.engine.started:
            return 0
        return self.engine.tool_changer.update_contacts(list(self.tool_bodies.values()))

    def object_height_near(self, x: float, y: float, tolerance_m: float = 0.06) -> float | None:
        if self.engine is None or not self.engine.started:
            return None
        return self.engine.object_height_near(x, y, tolerance_m)

    # --------------------------------------------------------------- rendering
    def render_frame(self):
        from PIL import Image

        if self.engine is None or not self.engine.started:
            raise BackendUnavailable("PyBullet backend is not connected")
        frame = self.engine.capture_rgb()
        return Image.fromarray(frame["rgb"], mode="RGB")

    def scene(self) -> dict:
        objects = []
        if self.engine is not None and self.engine.started:
            for name, body in self.tool_bodies.items():
                position, orientation = self.engine.world.body_pose(body)
                euler = self.engine.world.p.getEulerFromQuaternion(orientation)
                objects.append({
                    "object": name,
                    "label": TOOL_CATALOG[name].label,
                    "position": {"x": position[0], "y": position[1], "z": position[2]},
                    "yaw_deg": math.degrees(euler[2]),
                    "attached": body == self.attached_body,
                })
        return {
            "backend": self.name,
            "physics": self.physics,
            "ground_truth": True,
            "evaluation_only": True,
            "robot": self.engine.config.robot.name if self.engine is not None else None,
            "objects": objects,
            "joints": list(self.get_joint_positions()),
        }

    def status(self) -> dict:
        connected = bool(
            self.engine is not None and getattr(self.engine, "started", False)
        )
        return {
            "backend": self.name,
            "physics": self.physics,
            "connected": connected,
            "ground_truth_available": True,
            "robot_model": "EdgeGrip Industrial Arm V2",
            "joint_count": 6,
            "labels": {
                "backend": "PYBULLET SIMULATION V2",
                "physics": "rigid-body physics",
                "ground_truth": "evaluation only",
            },
        }

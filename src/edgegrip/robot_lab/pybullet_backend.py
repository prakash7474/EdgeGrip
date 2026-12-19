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
from .cameras import (
    DEFAULT_VIEW,
    camera_for_view,
    normalize_view_name,
)
from .config import ASSETS_DIR, LabConfig, ToolPlacement, default_scene
from .tools import TOOL_CATALOG

RENDER_WIDTH = 960
RENDER_HEIGHT = 720
LIGHT_DIRECTION = (0.4, -0.3, 1.0)

ARM_JOINT_NAMES = (
    "J1_base",
    "J2_shoulder",
    "J3_elbow",
    "J4_wrist_roll",
    "J5_wrist_pitch",
    "J6_wrist_yaw",
)
FINGER_JOINT_NAMES = ("left_jaw_joint", "right_jaw_joint")


def _buffer_array(value, dtype, shape):
    """Decode a PyBullet image buffer or nested list into an array."""

    import numpy as np

    if isinstance(value, (bytes, bytearray)):
        array = np.frombuffer(value, dtype=dtype)
    else:
        array = np.asarray(value, dtype=dtype)
    return array.reshape(shape).copy()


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
    last_view: str = DEFAULT_VIEW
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
                pedestal_center=self.config.pedestal_center,
                pedestal_half_extents=self.config.pedestal_half_extents,
                tray_center=self.config.tray_center,
                tray_half_extents=self.config.tray_half_extents,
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
            self.set_pose(self.config.arm.default_pose_name)
        except Exception:
            self.command_joints(tuple(self.config.arm.home_joints))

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

    def _started(self) -> bool:
        return bool(self.engine is not None and getattr(self.engine, "started", False))

    def _require_engine(self):
        engine = self.engine
        if engine is None or not getattr(engine, "started", False):
            raise BackendUnavailable("PyBullet backend is not connected")
        return engine

    def close(self) -> None:
        if self.engine is not None:
            try:
                self.engine.close()
            except Exception:
                self.engine = None
        self.engine = None
        self.client_id = -1

    def reset(self) -> None:
        if self.engine is not None:
            self.engine.reset()
            self._build_tools()
            self.attached_body = -1
            try:
                self.set_pose(self.config.arm.default_pose_name)
            except Exception:
                self._last_joints = tuple(self.config.arm.home_joints)

    # --------------------------------------------------------------- commands
    def get_joint_positions(self) -> tuple[float, ...]:
        if not self._started():
            return self._last_joints
        positions = tuple(float(v) for v in self.engine.joint_positions())
        self._last_joints = positions
        return positions

    def command_joints(self, joints: tuple[float, ...]) -> None:
        engine = self._require_engine()
        values = tuple(float(v) for v in joints)
        engine.command_joints(values)
        self._last_joints = values

    def set_pose(self, name: str) -> tuple[float, ...]:
        """Apply a named pose immediately (home or ready)."""

        poses = self.config.arm.named_poses
        if name not in poses:
            raise ValueError(
                f"unknown pose {name!r}; choose one of {sorted(poses)}"
            )
        joints = tuple(float(v) for v in poses[name])
        if not self._started():
            self._last_joints = joints
            return joints
        engine = self._require_engine()
        p = engine.world.p
        client_id = engine.world.client_id
        for joint_index, value in zip(engine.arm_joint_indices, joints):
            p.resetJointState(
                engine.arm_body_id,
                int(joint_index),
                float(value),
                physicsClientId=client_id,
            )
        engine.command_joints(joints)
        self._sync_gripper_to_flange(joints)
        self._last_joints = tuple(float(v) for v in engine.joint_positions())
        return self._last_joints

    def _sync_gripper_to_flange(self, joints: tuple[float, ...]) -> None:
        """Place the attached gripper at the flange after a teleport pose."""

        engine = self.engine
        if engine is None:
            return
        gripper = engine.tool_changer.gripper
        if gripper is None or gripper.state.body_id < 0:
            return
        try:
            from edgegrip.simulation.grippers.base import tool_mount_orientation

            fk = engine.kinematics.forward(tuple(joints)).flange
            engine.world.p.resetBasePositionAndOrientation(
                int(gripper.state.body_id),
                tuple(float(v) for v in fk[:3, 3]),
                tool_mount_orientation(fk[:3, :3]),
                physicsClientId=engine.world.client_id,
            )
        except Exception:
            # The visual pose sync is best-effort; the next physics step owns
            # the constraint-driven gripper pose.
            pass

    def _release_attached_body(self) -> None:
        if self.engine is not None and self.attached_body >= 0:
            self.engine._release_object(self.attached_body)
        self.attached_body = -1

    def _nearest_tool(self, point) -> tuple[str, int] | None:
        if self.engine is None or not self.tool_bodies:
            return None
        candidates = []
        for name, body in self.tool_bodies.items():
            position, _ = self.engine.world.body_pose(body)
            distance = math.hypot(
                position[0] - point["x"], position[1] - point["y"]
            )
            candidates.append((distance, name, body))
        _, name, body = min(candidates)
        return name, body

    def command_fingers(self, opening_m: float) -> None:
        engine = self._require_engine()
        tool = engine.tool_changer
        if not tool.attached:
            raise RuntimeError("attach a gripper before commanding it")
        closing = opening_m <= self.config.hand.max_opening_m * 0.6
        engine.gripper_command(float(opening_m), steps=90 if closing else 30)
        if not closing:
            self._release_attached_body()
            return
        contacts = tool.update_contacts(list(self.tool_bodies.values()))
        gripper = tool.gripper
        if (
            contacts <= 0
            or gripper is None
            or not gripper.state.grasp_valid
            or self.attached_body >= 0
        ):
            return
        ee = engine.end_effector_pose()
        raw_tip = ee.get("tool_tip") or ee.get("tip_position") or ee.get("position")
        if isinstance(raw_tip, dict):
            tip = raw_tip
        else:
            tip = {
                "x": float(raw_tip[0]),
                "y": float(raw_tip[1]),
                "z": float(raw_tip[2]),
            }
        nearest = self._nearest_tool(tip)
        if nearest is None:
            return
        name, body = nearest
        constr = engine._attach_object(body)
        if constr is not None:
            self.attached_body = body
            entry = engine.urdf_objects.get(name)
            if entry is not None:
                entry["attached"] = True
            engine.world.step(4)

    def set_tool(self, tool_name: str) -> dict:
        engine = self._require_engine()
        self._release_attached_body()
        engine.select_tool(tool_name)
        return self.tool_status()

    def detach_tool(self) -> dict:
        engine = self._require_engine()
        self._release_attached_body()
        engine.detach_tool()
        return self.tool_status()

    def tool_status(self) -> dict:
        if not self._started():
            return {
                "attached": False,
                "tool_name": None,
                "available_tools": list(self.config.supported_tools),
                "attachment_valid": False,
                "gripper": None,
            }
        return self.engine.tool_changer.status()

    def end_effector_pose(self) -> dict:
        if not self._started():
            from .motion.kinematics import ArmKinematics

            return ArmKinematics(self.config.arm).end_effector_pose(
                self._last_joints
            )
        return self.engine.end_effector_pose()

    def joint_states(self) -> list[dict]:
        if not self._started():
            return []
        return self.engine.joint_states()

    def step(self, steps: int = 1) -> None:
        if not self._started():
            return
        self.engine.step(steps)

    def finger_contacts(self) -> int:
        if not self._started():
            return 0
        return self.engine.tool_changer.update_contacts(
            list(self.tool_bodies.values())
        )

    def object_height_near(
        self, x: float, y: float, tolerance_m: float = 0.06
    ) -> float | None:
        if not self._started():
            return None
        return self.engine.object_height_near(x, y, tolerance_m)

    # --------------------------------------------------------------- rendering
    def camera(
        self,
        view: str = DEFAULT_VIEW,
        *,
        zoom: float = 1.0,
        orbit_yaw_deg: float = 0.0,
        orbit_pitch_deg: float = 0.0,
    ):
        """Return the active camera pose, matrices and projection helper."""

        joints = self._current_joints_for_render()
        return camera_for_view(
            self.config,
            normalize_view_name(view),
            joints=joints,
            zoom=zoom,
            orbit_yaw_deg=orbit_yaw_deg,
            orbit_pitch_deg=orbit_pitch_deg,
        )

    def _current_joints_for_render(self) -> tuple[float, ...]:
        if self._started():
            try:
                return tuple(float(v) for v in self.engine.joint_positions())
            except Exception:
                pass
        return tuple(self._last_joints)

    def segmentation_body_map(self) -> dict[str, int]:
        """Body ids used to decode the rendered segmentation mask."""

        mapping: dict[str, int] = {}
        if not self._started():
            return mapping
        engine = self._require_engine()
        if engine.arm_body_id >= 0:
            mapping["arm"] = int(engine.arm_body_id)
        world = engine.world
        workcell = engine.workcell
        if getattr(world, "floor_body_id", -1) >= 0:
            mapping["floor"] = int(world.floor_body_id)
        if workcell.table_body_id >= 0:
            mapping["table"] = int(workcell.table_body_id)
        if workcell.tray_body_id >= 0:
            mapping["tray"] = int(workcell.tray_body_id)
        for index, body in enumerate(workcell.pedestal_body_ids):
            mapping[f"pedestal_{index}"] = int(body)
        for name, body in self.tool_bodies.items():
            mapping[name] = int(body)
        gripper = engine.tool_changer.gripper
        if gripper is not None and gripper.state.body_id >= 0:
            mapping["gripper"] = int(gripper.state.body_id)
        return mapping

    def render_capture(
        self,
        view: str = DEFAULT_VIEW,
        *,
        zoom: float = 1.0,
        orbit_yaw_deg: float = 0.0,
        orbit_pitch_deg: float = 0.0,
    ) -> dict:
        """Render RGB and segmentation at 960x720, then downscale to 640x480.

        The same camera view/projection matrices are returned for overlay and
        detection box projection.
        """

        from PIL import Image
        import numpy as np

        engine = self._require_engine()
        resolved_view = normalize_view_name(view)
        pose = self.camera(
            resolved_view,
            zoom=zoom,
            orbit_yaw_deg=orbit_yaw_deg,
            orbit_pitch_deg=orbit_pitch_deg,
        )
        self.last_view = resolved_view
        p = engine.world.p
        client_id = engine.world.client_id
        image = p.getCameraImage(
            RENDER_WIDTH,
            RENDER_HEIGHT,
            pose.view_matrix(),
            pose.projection_matrix(),
            shadow=1,
            lightDirection=list(LIGHT_DIRECTION),
            lightAmbientCoeff=0.45,
            lightDiffuseCoeff=0.72,
            lightSpecularCoeff=0.32,
            flags=p.ER_SEGMENTATION_MASK_OBJECT_AND_LINKINDEX,
            renderer=p.ER_TINY_RENDERER,
            physicsClientId=client_id,
        )
        rgba_array = _buffer_array(
            image[2], np.uint8, (RENDER_HEIGHT, RENDER_WIDTH, 4)
        )
        seg_array = _buffer_array(
            image[4], np.int32, (RENDER_HEIGHT, RENDER_WIDTH)
        )
        high = Image.fromarray(rgba_array[:, :, :3].copy(), mode="RGB")
        width, height = pose.width, pose.height
        output_size = (width, height)
        render_size = (RENDER_WIDTH, RENDER_HEIGHT)
        if output_size == render_size:
            image_out = high
            seg_out = seg_array
        else:
            image_out = high.resize(output_size, Image.Resampling.LANCZOS)
            seg_img = Image.fromarray(seg_array, mode="I").resize(
                output_size, Image.Resampling.NEAREST
            )
            seg_out = np.asarray(seg_img, dtype=np.int32)
        return {
            "image": image_out,
            "rgb": np.asarray(image_out.convert("RGB"), dtype=np.uint8),
            "segmentation": seg_out,
            "camera": pose,
            "view_matrix": pose.view_matrix(),
            "projection_matrix": pose.projection_matrix(),
            "view": resolved_view,
            "body_map": self.segmentation_body_map(),
            "render_size": render_size,
            "output_size": output_size,
        }

    def render_frame(
        self,
        view: str = DEFAULT_VIEW,
        *,
        zoom: float = 1.0,
        orbit_yaw_deg: float = 0.0,
        orbit_pitch_deg: float = 0.0,
    ):
        capture = self.render_capture(
            view,
            zoom=zoom,
            orbit_yaw_deg=orbit_yaw_deg,
            orbit_pitch_deg=orbit_pitch_deg,
        )
        return capture["image"]

    def scene(self) -> dict:
        objects = []
        if self._started():
            engine = self._require_engine()
            for name, body in self.tool_bodies.items():
                position, orientation = engine.world.body_pose(body)
                euler = engine.world.p.getEulerFromQuaternion(orientation)
                objects.append({
                    "object": name,
                    "label": TOOL_CATALOG[name].label,
                    "position": {
                        "x": position[0],
                        "y": position[1],
                        "z": position[2],
                    },
                    "yaw_deg": math.degrees(euler[2]),
                    "attached": body == self.attached_body,
                })
        robot = None
        if self._started():
            robot = self._require_engine().config.robot.name
        return {
            "backend": self.name,
            "physics": self.physics,
            "ground_truth": True,
            "evaluation_only": True,
            "robot": robot,
            "objects": objects,
            "joints": list(self.get_joint_positions()),
        }

    def status(self) -> dict:
        connected = self._started()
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

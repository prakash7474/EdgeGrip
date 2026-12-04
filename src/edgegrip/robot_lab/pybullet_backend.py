"""Optional PyBullet backend for the Robot Lab.

Every call is simulation-only. The backend loads the 4-DOF arm, the
three-finger hand and the catalog tools, drives joints with position motors and
renders the scene camera. It is deliberately optional: if PyBullet is missing
or blocked, the engine falls back to the mock backend and reports why.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

from .backend import BackendUnavailable
from .calibration import pinhole_homography
from .config import ASSETS_DIR, LabConfig, ToolPlacement, default_scene
from .tools import TOOL_CATALOG

ARM_URDF = ASSETS_DIR / "edgegrip_lab_arm.urdf"
ARM_JOINT_NAMES = ("base_yaw", "shoulder_pitch", "elbow_pitch", "wrist_pitch")
FINGER_JOINT_NAMES = ("finger_0_slide", "finger_1_slide", "finger_2_slide")


@dataclass
class PyBulletBackend:
    config: LabConfig
    placements: tuple[ToolPlacement, ...] = field(default_factory=default_scene)
    name: str = "pybullet"
    physics: bool = True
    ground_truth: bool = True
    p: object | None = None
    client_id: int = -1
    arm_id: int = -1
    arm_joints: dict[str, int] = field(default_factory=dict)
    tool_bodies: dict[str, int] = field(default_factory=dict)
    _last_joints: tuple[float, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        self.calibration = pinhole_homography(self.config.camera)
        self._last_joints = tuple(self.config.arm.home_joints)

    # ------------------------------------------------------------------ setup
    def connect(self) -> None:
        if self.client_id >= 0 and self.p is not None and self.p.isConnected(self.client_id):
            return
        try:
            import pybullet as p
            import pybullet_data
        except Exception as exc:
            raise BackendUnavailable(f"pybullet is not usable: {exc}") from exc

        self.p = p
        mode = p.GUI if self.config.gui else p.DIRECT
        self.client_id = p.connect(mode)
        if self.client_id < 0:
            raise BackendUnavailable("PyBullet could not start a physics client")
        p.setAdditionalSearchPath(pybullet_data.getDataPath(), physicsClientId=self.client_id)
        p.setGravity(0, 0, -9.81, physicsClientId=self.client_id)
        p.setTimeStep(1.0 / 240.0, physicsClientId=self.client_id)
        p.setPhysicsEngineParameter(
            numSolverIterations=80,
            deterministicOverlappingPairs=1,
            physicsClientId=self.client_id,
        )
        self._build_scene()
        if self.config.gui:
            p.resetDebugVisualizerCamera(
                0.9, 50, -38, [0.05, 0.0, self.config.table_top_z + 0.08],
                physicsClientId=self.client_id,
            )

    def _build_scene(self) -> None:
        p, cid, cfg = self.p, self.client_id, self.config
        p.loadURDF("plane.urdf", [0, 0, 0], physicsClientId=cid)

        half_x, half_y = cfg.table_half_extents
        thickness = 0.03
        top = cfg.table_top_z
        collision = p.createCollisionShape(
            p.GEOM_BOX, halfExtents=[half_x, half_y, thickness / 2], physicsClientId=cid,
        )
        visual = p.createVisualShape(
            p.GEOM_BOX, halfExtents=[half_x, half_y, thickness / 2],
            rgbaColor=[0.42, 0.31, 0.21, 1.0], physicsClientId=cid,
        )
        p.createMultiBody(
            baseMass=0, baseCollisionShapeIndex=collision, baseVisualShapeIndex=visual,
            basePosition=[0, 0, top - thickness / 2], physicsClientId=cid,
        )

        for obstacle in cfg.obstacles:
            shape = p.createCollisionShape(
                p.GEOM_BOX,
                halfExtents=[obstacle.half_x, obstacle.half_y, obstacle.half_z],
                physicsClientId=cid,
            )
            visual = p.createVisualShape(
                p.GEOM_BOX,
                halfExtents=[obstacle.half_x, obstacle.half_y, obstacle.half_z],
                rgbaColor=[0.30, 0.34, 0.38, 1.0], physicsClientId=cid,
            )
            p.createMultiBody(
                baseMass=0, baseCollisionShapeIndex=shape, baseVisualShapeIndex=visual,
                basePosition=[obstacle.x, obstacle.y, obstacle.z_center],
                physicsClientId=cid,
            )

        self.arm_id = p.loadURDF(
            str(ARM_URDF),
            basePosition=[cfg.arm.base_x, cfg.arm.base_y, cfg.arm.base_z],
            useFixedBase=True,
            flags=p.URDF_USE_INERTIA_FROM_FILE,
            physicsClientId=cid,
        )
        self.arm_joints = {}
        for index in range(p.getNumJoints(self.arm_id, physicsClientId=cid)):
            info = p.getJointInfo(self.arm_id, index, physicsClientId=cid)
            self.arm_joints[info[1].decode("utf-8")] = index
        missing = [
            name for name in ARM_JOINT_NAMES + FINGER_JOINT_NAMES
            if name not in self.arm_joints
        ]
        if missing:
            raise BackendUnavailable(f"arm URDF is missing joints: {missing}")

        for name, index in self.arm_joints.items():
            is_arm = name in ARM_JOINT_NAMES
            limit = cfg.arm.joint_velocity_limits[ARM_JOINT_NAMES.index(name)] if is_arm else 0.10
            p.setJointMotorControl2(
                self.arm_id, index, p.POSITION_CONTROL,
                targetPosition=0.0, force=120.0 if is_arm else 25.0,
                maxVelocity=limit, physicsClientId=cid,
            )
            p.changeDynamics(
                self.arm_id, index, lateralFriction=1.4, spinningFriction=0.05,
                restitution=0.0, physicsClientId=cid,
            )

        for placement in self.placements:
            spec = TOOL_CATALOG[placement.name]
            path = ASSETS_DIR / "tools" / f"{spec.name}.urdf"
            body = p.loadURDF(
                str(path),
                basePosition=[placement.x, placement.y, cfg.table_top_z + spec.height_m / 2.0],
                baseOrientation=p.getQuaternionFromEuler([0, 0, math.radians(placement.yaw_deg)]),
                useFixedBase=False,
                flags=p.URDF_USE_INERTIA_FROM_FILE,
                physicsClientId=cid,
            )
            p.changeDynamics(
                body, -1, mass=spec.mass_kg, lateralFriction=1.8,
                spinningFriction=0.02, rollingFriction=0.02, restitution=0.0,
                physicsClientId=cid,
            )
            self.tool_bodies[spec.name] = body

    def close(self) -> None:
        if self.p is not None and self.client_id >= 0 and self.p.isConnected(self.client_id):
            self.p.disconnect(physicsClientId=self.client_id)
        self.client_id = -1

    def reset(self) -> None:
        self.close()
        self.tool_bodies.clear()
        self.arm_joints.clear()
        self._last_joints = tuple(self.config.arm.home_joints)
        self.connect()

    # --------------------------------------------------------------- commands
    def get_joint_positions(self) -> tuple[float, ...]:
        if self.p is None or self.client_id < 0:
            return self._last_joints
        return tuple(
            float(self.p.getJointState(
                self.arm_id, self.arm_joints[name], physicsClientId=self.client_id,
            )[0])
            for name in ARM_JOINT_NAMES
        )

    def command_joints(self, joints: tuple[float, ...]) -> None:
        p, cid = self.p, self.client_id
        if p is None or cid < 0:
            raise BackendUnavailable("PyBullet backend is not connected")
        for index, name in enumerate(ARM_JOINT_NAMES):
            p.setJointMotorControl2(
                self.arm_id, self.arm_joints[name], p.POSITION_CONTROL,
                targetPosition=float(joints[index]),
                force=[120, 120, 100, 40][index],
                maxVelocity=self.config.arm.joint_velocity_limits[index],
                positionGain=0.35, velocityGain=1.0, physicsClientId=cid,
            )
        self._last_joints = tuple(float(value) for value in joints)

    def command_fingers(self, opening_m: float) -> None:
        p, cid = self.p, self.client_id
        if p is None or cid < 0:
            raise BackendUnavailable("PyBullet backend is not connected")
        # Prismatic fingers start fully open at radial 45 mm; closing by
        # (45 - opening/2) leaves the requested gap between the pads.
        retraction = max(0.0, min(0.042, 0.045 - max(0.0, opening_m) / 2.0))
        for name in FINGER_JOINT_NAMES:
            p.setJointMotorControl2(
                self.arm_id, self.arm_joints[name], p.POSITION_CONTROL,
                targetPosition=retraction, force=self.config.hand.finger_force_n,
                physicsClientId=cid,
            )

    def step(self, steps: int = 1) -> None:
        if self.p is None or self.client_id < 0:
            return
        for _ in range(max(1, steps)):
            self.p.stepSimulation(physicsClientId=self.client_id)
            if self.config.gui:
                time.sleep(1.0 / 240.0)

    def finger_contacts(self) -> int:
        if self.p is None or self.client_id < 0:
            return 0
        contacts = 0
        for name in FINGER_JOINT_NAMES:
            link = self.arm_joints[name]
            for body in self.tool_bodies.values():
                points = self.p.getContactPoints(
                    bodyA=self.arm_id, bodyB=body, linkIndexA=link,
                    physicsClientId=self.client_id,
                )
                if points:
                    contacts += 1
        return contacts

    def object_height_near(self, x: float, y: float, tolerance_m: float = 0.06) -> float | None:
        if self.p is None or self.client_id < 0:
            return None
        best = None
        best_distance = tolerance_m
        for body in self.tool_bodies.values():
            position, _ = self.p.getBasePositionAndOrientation(
                body, physicsClientId=self.client_id,
            )
            distance = math.hypot(position[0] - x, position[1] - y)
            if distance <= best_distance:
                best_distance = distance
                best = float(position[2])
        return best

    # --------------------------------------------------------------- rendering
    def render_frame(self):
        from PIL import Image

        if self.p is None or self.client_id < 0:
            raise BackendUnavailable("PyBullet backend is not connected")
        camera = self.config.camera
        view = self.p.computeViewMatrix(camera.eye, camera.target, camera.up)
        projection = self.p.computeProjectionMatrixFOV(
            fov=camera.fov_deg,
            aspect=camera.width / camera.height,
            nearVal=0.05,
            farVal=4.0,
        )
        _, _, rgba, _, _ = self.p.getCameraImage(
            camera.width, camera.height, view, projection,
            renderer=self.p.ER_TINY_RENDERER,
            physicsClientId=self.client_id,
        )
        if isinstance(rgba, (bytes, bytearray)):
            image = Image.frombytes("RGBA", (camera.width, camera.height), bytes(rgba))
        else:
            import numpy as np

            array = np.reshape(rgba, (camera.height, camera.width, 4)).astype("uint8")
            image = Image.fromarray(array, mode="RGBA")
        return image.convert("RGB")

    def scene(self) -> dict:
        objects = []
        if self.p is not None and self.client_id >= 0:
            for name, body in self.tool_bodies.items():
                position, orientation = self.p.getBasePositionAndOrientation(
                    body, physicsClientId=self.client_id,
                )
                euler = self.p.getEulerFromQuaternion(orientation)
                objects.append({
                    "object": name,
                    "label": TOOL_CATALOG[name].label,
                    "position": {"x": position[0], "y": position[1], "z": position[2]},
                    "yaw_deg": math.degrees(euler[2]),
                    "attached": False,
                })
        return {
            "backend": self.name,
            "physics": self.physics,
            "ground_truth": True,
            "evaluation_only": True,
            "objects": objects,
            "joints": list(self.get_joint_positions()),
        }

    def status(self) -> dict:
        return {
            "backend": self.name,
            "physics": self.physics,
            "connected": bool(self.p is not None and self.client_id >= 0),
            "ground_truth_available": True,
            "labels": {
                "backend": "PYBULLET SIMULATION",
                "physics": "rigid-body physics",
                "ground_truth": "evaluation only",
            },
        }

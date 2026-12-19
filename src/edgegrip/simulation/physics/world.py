"""PyBullet world lifecycle wrapper.

PyBullet is imported lazily so the rest of the package can be imported and
tested on machines where the physics library is unavailable or blocked.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..config import PhysicsConfig, SimulationConfigError


@dataclass
class PhysicsWorld:
    config: PhysicsConfig = field(default_factory=PhysicsConfig)
    client_id: int = -1
    floor_body_id: int = -1
    _pybullet: object | None = None

    @property
    def connected(self) -> bool:
        return self._pybullet is not None and self.client_id >= 0

    @property
    def p(self):
        if self._pybullet is None:
            raise SimulationConfigError("physics world is not connected")
        return self._pybullet

    def connect(self) -> int:
        if self.connected:
            return self.client_id
        try:
            import pybullet as p
            import pybullet_data
        except Exception as exc:
            raise SimulationConfigError(f"pybullet is not usable: {exc}") from exc
        self._pybullet = p
        self.client_id = p.connect(p.GUI if self.config.gui else p.DIRECT)
        if self.client_id < 0:
            self.client_id = -1
            raise SimulationConfigError("PyBullet could not start a physics client")
        p.setAdditionalSearchPath(pybullet_data.getDataPath(), physicsClientId=self.client_id)
        p.setTimeStep(self.config.time_step_s, physicsClientId=self.client_id)
        p.setGravity(*self.config.gravity, physicsClientId=self.client_id)
        p.setPhysicsEngineParameter(
            numSolverIterations=self.config.solver_iterations,
            enableConeFriction=1,
            physicsClientId=self.client_id,
        )
        # Light neutral floor with the same top surface (z = 0) as plane.urdf.
        self.floor_body_id = self.add_box(
            (8.0, 8.0, 0.05),
            (0.0, 0.0, -0.05),
            mass=0.0,
            color=(0.58, 0.61, 0.65, 1.0),
            friction=0.8,
        )
        return self.client_id

    def disconnect(self) -> None:
        if self.connected:
            try:
                self._pybullet.disconnect(physicsClientId=self.client_id)
            except Exception:
                pass
        self.client_id = -1
        self._pybullet = None

    close = disconnect

    def step(self, steps: int = 1) -> None:
        if not self.connected:
            return
        for _ in range(max(1, int(steps))):
            self.p.stepSimulation(physicsClientId=self.client_id)

    def load_urdf(
        self,
        path,
        *,
        base_position=(0.0, 0.0, 0.0),
        base_orientation=(0.0, 0.0, 0.0, 1.0),
        fixed_base: bool = False,
        flags: int | None = None,
    ) -> int:
        if not self.connected:
            raise SimulationConfigError("physics world is not connected")
        if flags is None:
            flags = self.p.URDF_USE_INERTIA_FROM_FILE
        return self.p.loadURDF(
            str(path),
            basePosition=list(base_position),
            baseOrientation=list(base_orientation),
            useFixedBase=fixed_base,
            flags=flags,
            physicsClientId=self.client_id,
        )

    def add_box(
        self,
        half_extents,
        position,
        *,
        mass: float = 0.0,
        color=(0.5, 0.5, 0.5, 1.0),
        friction: float = 0.8,
        restitution: float = 0.0,
        orientation=(0.0, 0.0, 0.0, 1.0),
    ) -> int:
        p = self.p
        collision = p.createCollisionShape(
            p.GEOM_BOX, halfExtents=list(half_extents), physicsClientId=self.client_id
        )
        visual = p.createVisualShape(
            p.GEOM_BOX,
            halfExtents=list(half_extents),
            rgbaColor=list(color),
            physicsClientId=self.client_id,
        )
        body = p.createMultiBody(
            mass,
            collision,
            visual,
            basePosition=list(position),
            baseOrientation=list(orientation),
            physicsClientId=self.client_id,
        )
        p.changeDynamics(
            body,
            -1,
            lateralFriction=friction,
            restitution=restitution,
            physicsClientId=self.client_id,
        )
        return body

    def add_cylinder(
        self,
        radius: float,
        height: float,
        position,
        *,
        mass: float = 0.0,
        color=(0.6, 0.2, 0.2, 1.0),
        friction: float = 0.8,
    ) -> int:
        p = self.p
        collision = p.createCollisionShape(
            p.GEOM_CYLINDER, radius=radius, height=height, physicsClientId=self.client_id
        )
        visual = p.createVisualShape(
            p.GEOM_CYLINDER,
            radius=radius,
            length=height,
            rgbaColor=list(color),
            physicsClientId=self.client_id,
        )
        body = p.createMultiBody(
            mass, collision, visual, basePosition=list(position), physicsClientId=self.client_id
        )
        p.changeDynamics(
            body, -1, lateralFriction=friction, physicsClientId=self.client_id
        )
        return body

    def joint_info(self, body_id: int) -> list[dict]:
        p = self.p
        result: list[dict] = []
        for index in range(p.getNumJoints(body_id, physicsClientId=self.client_id)):
            info = p.getJointInfo(body_id, index, physicsClientId=self.client_id)
            result.append(
                {
                    "index": index,
                    "name": info[1].decode("utf-8"),
                    "type": info[2],
                    "lower": info[8],
                    "upper": info[9],
                    "max_force": info[10],
                    "max_velocity": info[11],
                    "link_name": info[12].decode("utf-8"),
                    "parent_index": info[16],
                }
            )
        return result

    def get_state(self, body_id: int, joint_indices) -> list[tuple]:
        if not self.connected:
            return []
        return self.p.getJointStates(
            body_id, list(joint_indices), physicsClientId=self.client_id
        )

    def set_motors(self, body_id: int, joint_indices, targets, forces, velocities=None) -> None:
        p = self.p
        kwargs = {
            "targetPositions": [float(v) for v in targets],
            "forces": [float(v) for v in forces],
            "physicsClientId": self.client_id,
        }
        p.setJointMotorControlArray(body_id, list(joint_indices), p.POSITION_CONTROL, **kwargs)

    def link_state(self, body_id: int, link_index: int) -> tuple[tuple[float, ...], tuple[float, ...]]:
        state = self.p.getLinkState(
            body_id, link_index, computeForwardKinematics=True, physicsClientId=self.client_id
        )
        return tuple(state[4]), tuple(state[5])

    def body_pose(self, body_id: int) -> tuple[tuple[float, ...], tuple[float, ...]]:
        return self.p.getBasePositionAndOrientation(body_id, physicsClientId=self.client_id)

    def contact_points(self, body_a: int, body_b: int | None = None, *, link_a: int | None = None, link_b: int | None = None) -> list:
        if not self.connected:
            return []
        kwargs = {"bodyA": body_a, "physicsClientId": self.client_id}
        if body_b is not None:
            kwargs["bodyB"] = body_b
        if link_a is not None:
            kwargs["linkIndexA"] = link_a
        if link_b is not None:
            kwargs["linkIndexB"] = link_b
        return list(self.p.getContactPoints(**kwargs))

    def change_dynamics(self, body_id: int, link_index: int = -1, **kwargs) -> None:
        if not self.connected:
            return
        self.p.changeDynamics(body_id, link_index, physicsClientId=self.client_id, **kwargs)

    def apply_external_force(self, body_id: int, link_index: int, force, position=None) -> None:
        if not self.connected:
            return
        kwargs = {"forceObject": force, "physicsClientId": self.client_id}
        if position is not None:
            kwargs["positionObject"] = position
        self.p.applyExternalForce(body_id, link_index, **kwargs)

    def remove_body(self, body_id: int) -> None:
        if self.connected:
            self.p.removeBody(body_id, physicsClientId=self.client_id)

    def create_constraint(
        self,
        parent_body,
        parent_link,
        child_body,
        *,
        parent_frame_position=(0.0, 0.0, 0.0),
        child_frame_position=(0.0, 0.0, 0.0),
        **kwargs,
    ) -> int:
        return self.p.createConstraint(
            parent_body,
            parent_link,
            child_body,
            -1,
            self.p.JOINT_FIXED,
            [0, 0, 0],
            list(parent_frame_position),
            list(child_frame_position),
            **kwargs,
            physicsClientId=self.client_id,
        )

    def remove_constraint(self, constraint_id: int) -> None:
        if self.connected and constraint_id >= 0:
            self.p.removeConstraint(constraint_id, physicsClientId=self.client_id)

    def camera_image(
        self,
        width,
        height,
        view_matrix,
        projection_matrix,
        *,
        shadow: bool = True,
        light_direction=(0.4, -0.3, 1.0),
        flags: int | None = None,
    ):
        kwargs = {
            "renderer": self.p.ER_TINY_RENDERER,
            "shadow": 1 if shadow else 0,
            "lightDirection": list(light_direction),
            "physicsClientId": self.client_id,
        }
        if flags is not None:
            kwargs["flags"] = flags
        return self.p.getCameraImage(
            width,
            height,
            view_matrix,
            projection_matrix,
            **kwargs,
        )

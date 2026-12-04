"""Build and manage a small PyBullet workbench scene."""
from __future__ import annotations

import time
from typing import Optional

from .config import SimulationConfig


class SimulationWorld:
    def __init__(self, gui: bool = True, config: Optional[SimulationConfig] = None):
        try:
            import pybullet as p
            import pybullet_data
        except ImportError as exc:  # pragma: no cover - depends on optional extra
            raise RuntimeError(
                "PyBullet is not installed. Run: pip install -r requirements-simulation.txt"
            ) from exc

        self.p = p
        self.pybullet_data = pybullet_data
        self.gui = gui
        self.config = config or SimulationConfig()
        self.client_id = p.connect(p.GUI if gui else p.DIRECT)
        if self.client_id < 0:
            raise RuntimeError("Could not connect to the PyBullet physics server")
        p.setAdditionalSearchPath(pybullet_data.getDataPath(), physicsClientId=self.client_id)
        p.setGravity(0, 0, self.config.gravity, physicsClientId=self.client_id)
        p.setTimeStep(self.config.time_step, physicsClientId=self.client_id)
        p.setPhysicsEngineParameter(
            fixedTimeStep=self.config.time_step,
            numSolverIterations=100,
            deterministicOverlappingPairs=1,
            physicsClientId=self.client_id,
        )
        self._create_table()
        self._configure_camera()

    def _create_table(self) -> None:
        p, cid, cfg = self.p, self.client_id, self.config
        # A plane under the table prevents stray objects falling indefinitely.
        p.loadURDF("plane.urdf", [0, 0, -0.026], physicsClientId=cid)
        collision = p.createCollisionShape(p.GEOM_BOX, halfExtents=cfg.table_half_extents, physicsClientId=cid)
        visual = p.createVisualShape(
            p.GEOM_BOX, halfExtents=cfg.table_half_extents,
            rgbaColor=[0.52, 0.36, 0.22, 1], physicsClientId=cid,
        )
        p.createMultiBody(
            baseMass=0, baseCollisionShapeIndex=collision, baseVisualShapeIndex=visual,
            basePosition=[0, 0, 0], physicsClientId=cid,
        )

    def _configure_camera(self) -> None:
        if self.gui:
            self.p.resetDebugVisualizerCamera(
                cameraDistance=0.75, cameraYaw=45, cameraPitch=-42,
                cameraTargetPosition=[0, 0, 0.10], physicsClientId=self.client_id,
            )

    def step(self, steps: int = 1) -> None:
        for _ in range(steps):
            self.p.stepSimulation(physicsClientId=self.client_id)
            if self.gui and self.config.gui_sleep:
                time.sleep(self.config.time_step)

    def close(self) -> None:
        if self.p.isConnected(self.client_id):
            self.p.disconnect(physicsClientId=self.client_id)

    def __enter__(self) -> "SimulationWorld":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

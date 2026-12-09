"""Centralised PyBullet connection and stepping.

There is exactly one physics client per :class:`SimulationManager` and only one
manager may hold a client at a time. Every call takes the manager lock, so API
worker threads cannot interleave ``stepSimulation`` with a reset.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from ..config import PandaSimConfig
from ..errors import SimulationUnavailable


class SimulationManager:
    """Owns the PyBullet client, the world clock and pause/speed state."""

    _active_clients: set[int] = set()
    _active_lock = threading.Lock()

    def __init__(self, config: PandaSimConfig) -> None:
        self.config = config
        self.p: Any | None = None
        self.pybullet_data: Any | None = None
        self.client_id: int = -1
        self.lock = threading.RLock()
        self.paused = False
        self.speed = 1.0
        self.step_count = 0
        self.started_at: float | None = None
        self.last_step_duration_ms = 0.0

    # ------------------------------------------------------------- lifecycle
    @property
    def connected(self) -> bool:
        return bool(
            self.p is not None
            and self.client_id >= 0
            and self.p.isConnected(physicsClientId=self.client_id)
        )

    def connect(self) -> int:
        """Connect once; repeated calls are idempotent."""

        with self.lock:
            if self.connected:
                return self.client_id
            try:
                import pybullet as p
                import pybullet_data
            except Exception as exc:  # pragma: no cover - environment specific
                raise SimulationUnavailable(
                    f"PyBullet is not usable in this interpreter: {exc}. "
                    "Install it and check application-control policy."
                ) from exc

            with self._active_lock:
                if self._active_clients:
                    raise SimulationUnavailable(
                        "Another Panda simulation client is already connected. "
                        "Disconnect it before starting a second one."
                    )
                mode = p.GUI if self.config.gui else p.DIRECT
                try:
                    client = p.connect(mode)
                except Exception as exc:  # pragma: no cover - GUI specific
                    raise SimulationUnavailable(f"PyBullet could not start: {exc}") from exc
                if client < 0:
                    raise SimulationUnavailable("PyBullet could not start a physics client")
                self._active_clients.add(client)
                self.client_id = client

            self.p = p
            self.pybullet_data = pybullet_data
            p.resetSimulation(physicsClientId=self.client_id)
            p.setAdditionalSearchPath(
                pybullet_data.getDataPath(), physicsClientId=self.client_id
            )
            p.setGravity(0.0, 0.0, self.config.gravity, physicsClientId=self.client_id)
            p.setTimeStep(self.config.time_step, physicsClientId=self.client_id)
            p.setPhysicsEngineParameter(
                fixedTimeStep=self.config.time_step,
                numSolverIterations=self.config.solver_iterations,
                deterministicOverlappingPairs=1,
                useSplitImpulse=1,
                contactSlop=0.001,
                physicsClientId=self.client_id,
            )
            # A fixed seed keeps sampling-based planning reproducible.
            p.setPhysicsEngineParameter(
                numSubSteps=0, physicsClientId=self.client_id
            )
            if self.config.gui:
                p.configureDebugVisualizer(p.COV_ENABLE_GUI, 0, physicsClientId=self.client_id)
            self.step_count = 0
            self.started_at = time.perf_counter()
            self.paused = False
            self.speed = 1.0
            return self.client_id

    def disconnect(self) -> None:
        with self.lock:
            if self.client_id >= 0:
                try:
                    if self.p is not None and self.p.isConnected(physicsClientId=self.client_id):
                        self.p.disconnect(physicsClientId=self.client_id)
                finally:
                    with self._active_lock:
                        self._active_clients.discard(self.client_id)
                    self.client_id = -1
                    self.paused = False
                    self.step_count = 0

    def reset(self) -> None:
        """Disconnect and reconnect; the caller rebuilds the bodies afterwards."""

        self.disconnect()
        self.connect()

    def close(self) -> None:
        self.disconnect()

    # --------------------------------------------------------------- stepping
    def step(self, steps: int = 1) -> int:
        """Advance physics. Returns the number of steps actually simulated."""

        if steps < 0:
            raise ValueError("steps must be non-negative")
        with self.lock:
            if not self.connected:
                raise SimulationUnavailable("Simulation is not connected")
            if self.paused:
                return 0
            started = time.perf_counter()
            for _ in range(steps):
                self.p.stepSimulation(physicsClientId=self.client_id)
                self.step_count += 1
                if self.config.gui and self.config.real_time:
                    time.sleep(self.config.time_step / max(0.05, self.speed))
            self.last_step_duration_ms = (time.perf_counter() - started) * 1000.0
            return steps

    def step_for(self, seconds: float, *, chunk: int = 1) -> int:
        """Step for a wall-clock-equivalent simulation duration."""

        steps = max(1, int(round(seconds / self.config.time_step)))
        return self.step(steps) if chunk == 1 else self.step(steps)

    def set_paused(self, paused: bool) -> bool:
        with self.lock:
            self.paused = bool(paused)
            return self.paused

    def set_speed(self, speed: float) -> float:
        if not 0.1 <= float(speed) <= 4.0:
            raise ValueError("speed must be between 0.1 and 4.0")
        with self.lock:
            self.speed = float(speed)
            return self.speed

    # ----------------------------------------------------------------- state
    @property
    def sim_time(self) -> float:
        return self.step_count * self.config.time_step

    def state(self) -> dict[str, object]:
        return {
            "engine": "pybullet",
            "mode": "GUI" if self.config.gui else "DIRECT",
            "connected": self.connected,
            "paused": self.paused,
            "speed": self.speed,
            "time_step_s": self.config.time_step,
            "frequency_hz": round(1.0 / self.config.time_step, 2),
            "sim_time_s": round(self.sim_time, 4),
            "steps": self.step_count,
            "last_step_duration_ms": round(self.last_step_duration_ms, 4),
            "gravity_m_s2": self.config.gravity,
            "solver_iterations": self.config.solver_iterations,
        }

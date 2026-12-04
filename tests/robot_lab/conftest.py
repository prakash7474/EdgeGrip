"""Shared fixtures for Robot Lab tests.

Everything here is offline: no model download, no PyBullet, no network. Mock
perception is explicitly labelled and the mock backend is used as the simulated
robot.
"""

from __future__ import annotations

import threading
import time

import pytest

from edgegrip.robot_lab.calibration import TableCalibration, pinhole_homography
from edgegrip.robot_lab.config import LabConfig
from edgegrip.robot_lab.engine import RobotLabEngine
from edgegrip.robot_lab.mock_backend import MockBackend
from edgegrip.robot_lab.perception import MockPerceptionAdapter
from edgegrip.robot_lab.types import AutonomyMode, BoundingBox


@pytest.fixture()
def config() -> LabConfig:
    return LabConfig()


@pytest.fixture()
def calibration(config: LabConfig) -> TableCalibration:
    return pinhole_homography(config.camera)


def scripted_box(
    calibration: TableCalibration, x: float, y: float, *, half: int = 14,
) -> BoundingBox:
    """Pixel box around a table point, for deterministic mock detections."""

    u, v = calibration.table_point_to_image(x, y)
    return BoundingBox(
        max(0, int(round(u)) - half),
        max(0, int(round(v)) - half),
        max(2, int(round(u)) + half),
        max(2, int(round(v)) + half),
    )


def detection(
    calibration: TableCalibration,
    label: str,
    x: float,
    y: float,
    *,
    confidence: float = 0.9,
    half: int = 14,
) -> dict:
    return {
        "label": label,
        "confidence": confidence,
        "box": scripted_box(calibration, x, y, half=half),
    }


def make_engine(
    config: LabConfig | None = None,
    *,
    detections: list[dict] | None = None,
    backend=None,
    perception=None,
) -> RobotLabEngine:
    resolved_config = config or LabConfig()
    resolved_calibration = pinhole_homography(resolved_config.camera)
    resolved_perception = perception
    if resolved_perception is None and detections is not None:
        resolved_perception = MockPerceptionAdapter(
            resolved_config, resolved_calibration, scripted=detections,
        )
    return RobotLabEngine(
        resolved_config,
        backend=backend,
        perception=resolved_perception,
        calibration=resolved_calibration,
    )


def make_scripted_engine(config, detections) -> tuple[RobotLabEngine, MockPerceptionAdapter]:
    resolved = config or LabConfig()
    resolved_calibration = pinhole_homography(resolved.camera)
    adapter = MockPerceptionAdapter(resolved, resolved_calibration, scripted=detections)
    engine = RobotLabEngine(
        resolved, perception=adapter, calibration=resolved_calibration,
    )
    return engine, adapter


def prepare_task(engine: RobotLabEngine, instruction: str):
    """Infer, select and plan one task in AUTO_SIMULATION mode."""

    engine.set_mode(AutonomyMode.AUTO_SIMULATION)
    engine.infer()
    task = engine.create_task(instruction)
    if task.state.value == "OBJECT_SELECTED":
        task = engine.plan_task(task.task_id)
    return task


class SlowMockBackend(MockBackend):
    """Mock backend that steps slowly so an emergency stop can interrupt it."""

    def __init__(self, config: LabConfig) -> None:
        super().__init__(config)
        self.started = threading.Event()
        self.step_count = 0
        self.step_delay_s = 0.002

    def step(self, steps: int = 1) -> None:
        super().step(steps)
        self.step_count += steps
        if self.step_count >= 8:
            self.started.set()
        time.sleep(self.step_delay_s)


@pytest.fixture()
def auto_engine() -> RobotLabEngine:
    engine = make_engine()
    engine.set_mode(AutonomyMode.AUTO_SIMULATION)
    engine.infer()
    return engine

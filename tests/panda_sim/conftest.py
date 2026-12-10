"""Deterministic headless fixtures for the Panda simulation tests."""

from __future__ import annotations

import dataclasses

import pytest

try:  # PyBullet is optional and can be blocked by an OS policy.
    import pybullet  # noqa: F401
    import pybullet_data  # noqa: F401
except Exception as exc:  # pragma: no cover - environment specific
    pytest.skip(f"PyBullet is not usable: {exc}", allow_module_level=True)

from edgegrip.panda_sim.config import PandaSimConfig
from edgegrip.panda_sim.engine import PandaSimEngine


def make_config(tmp_path) -> PandaSimConfig:
    return dataclasses.replace(
        PandaSimConfig(),
        gui=False,
        max_joint_speed_rad_s=2.0,
        motion_timeout_s=8.0,
        task_timeout_s=60.0,
        perception_backend="color",
        event_log_path=tmp_path / "panda_events.jsonl",
    )


@pytest.fixture
def engine(tmp_path):
    sim = PandaSimEngine(make_config(tmp_path))
    sim.start()
    try:
        yield sim
    finally:
        sim.stop()


@pytest.fixture
def scene(engine):
    """Three demo objects, spawned and settled."""
    engine.spawn_object(
        "cube", position=(0.45, -0.08, 0.42), mass=0.10,
        color=(0.85, 0.22, 0.18, 1.0), name="red_cube",
    )
    engine.spawn_object(
        "cylinder", position=(0.52, 0.10, 0.44), size=(0.02, 0.08), mass=0.12,
        color=(0.20, 0.35, 0.90, 1.0), name="blue_cylinder",
    )
    engine.spawn_object(
        "small_box", position=(0.38, 0.14, 0.415), size=(0.015, 0.015, 0.015),
        mass=0.06, color=(0.85, 0.62, 0.15, 1.0), name="small_box",
    )
    engine.manager.step(120)
    return engine

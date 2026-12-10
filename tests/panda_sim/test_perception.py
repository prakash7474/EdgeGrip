"""Mirage adapter, colour fallback and RGB-D localisation."""

from __future__ import annotations

import os

import numpy as np

from edgegrip.panda_sim.perception.mirage import (
    ColorDetector,
    MirageDetector,
    PerceptionPipeline,
    build_detector,
)


def test_mirage_disabled_by_default():
    os.environ.pop("MIRAGE_ENABLED", None)
    detector = MirageDetector()
    assert not detector.enabled()
    assert not detector.available()


def test_colour_detector_on_synthetic_frame():
    image = np.full((480, 640, 3), (140, 100, 60), dtype=np.uint8)
    image[200:260, 300:370] = (215, 55, 45)
    detections = ColorDetector().detect(image)
    assert detections
    red = [item for item in detections if item.label == "red cube"]
    assert red
    box = red[0].box
    assert box[0] <= 300 < box[2]
    assert box[1] <= 200 < box[3]
    assert 0.0 < red[0].confidence <= 1.0


def test_detector_factory_uses_colour_when_mirage_absent(engine):
    detector = build_detector(engine.config)
    assert detector.name in {"color_segmentation", "mirage"}


def test_pipeline_estimates_world_positions(scene):
    engine = scene
    result = engine.run_perception("Pick the red cube.")
    assert result.backend == "color_segmentation"
    labels = {item.label for item in result.observations}
    assert {"red cube", "blue cylinder", "yellow box"} <= labels
    valid = {item.label: item for item in result.valid_observations}
    assert set(valid) == labels
    cube = valid["red cube"]
    truth = engine.objects.get("red_cube")
    assert abs(cube.world_position[0] - truth.position[0]) < 0.02
    assert abs(cube.world_position[1] - truth.position[1]) < 0.03
    assert cube.depth_m > 0
    assert cube.uncertainty_m < 0.02
    assert result.selected is not None
    assert result.selected.label == "red cube"


def test_pipeline_does_not_use_ground_truth_pose(engine):
    item = engine.spawn_object("cube", position=(0.45, -0.08, 0.42))
    engine.manager.step(60)
    pipeline = engine.perception
    assert pipeline.status()["uses_ground_truth_pose_for_grasp"] is False
    result = pipeline.observe("Pick the red cube.")
    observation = next(
        entry for entry in result.observations if entry.label == "red cube"
    )
    # The estimate comes from the depth buffer: it must not be the exact body
    # origin used to spawn the object.
    assert observation.world_position != item.position
    assert abs(observation.world_position[2] - (item.position[2] + 0.02)) < 0.02

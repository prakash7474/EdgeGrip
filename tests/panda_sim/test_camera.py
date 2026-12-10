"""RGB-D capture, metric depth conversion and pixel-to-world accuracy."""

from __future__ import annotations

import math

import numpy as np

from edgegrip.panda_sim.perception.depth import estimate_surface
from edgegrip.panda_sim.simulation.camera import (
    depth_buffer_to_metric,
    projection_intrinsics,
    unproject,
)


def test_capture_shapes(engine):
    frame = engine.capture()
    assert frame.rgb.shape == (480, 640, 3)
    assert frame.depth_m.shape == (480, 640)
    assert frame.segmentation.shape == (480, 640)
    assert frame.rgb.dtype == np.uint8
    assert frame.depth_m.dtype == np.float32


def test_metric_depth_conversion():
    near, far = 0.05, 3.0
    assert math.isclose(float(depth_buffer_to_metric(0.0, near, far)), near, abs_tol=1e-6)
    assert float(depth_buffer_to_metric(1.0, near, far)) == 0.0
    values = depth_buffer_to_metric(np.linspace(0.1, 0.9, 9), near, far)
    assert np.all(values > 0)
    assert np.all(np.diff(values) > 0)


def test_intrinsics_and_roundtrip(engine):
    frame = engine.capture()
    intrinsics = projection_intrinsics(frame.projection_matrix, frame.width, frame.height)
    assert math.isclose(intrinsics["cx"], frame.width / 2, abs_tol=1.0)
    assert math.isclose(intrinsics["cy"], frame.height / 2, abs_tol=1.0)
    depth = 1.0
    point = unproject(
        np.array([[frame.width / 2, frame.height / 2]]),
        np.array([depth]),
        frame.intrinsics,
        frame.world_from_camera,
    )[0]
    expected = np.asarray(frame.camera_eye) + depth * np.asarray(
        [
            frame.camera_target[0] - frame.camera_eye[0],
            frame.camera_target[1] - frame.camera_eye[1],
            frame.camera_target[2] - frame.camera_eye[2],
        ]
    ) / np.linalg.norm(
        np.asarray(frame.camera_target) - np.asarray(frame.camera_eye)
    )
    assert np.linalg.norm(point - expected) < 1e-5


def test_pixel_to_world_matches_known_object(engine):
    cube = engine.spawn_object("cube", position=(0.45, -0.08, 0.42))
    engine.manager.step(60)
    frame = engine.capture()
    mask = frame.segmentation == cube.body_id
    ys, xs = np.nonzero(mask)
    assert len(xs) > 100
    box = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)
    surface = estimate_surface(frame, box, mask=mask)
    assert surface is not None
    assert math.dist(surface.position[:2], cube.position[:2]) < 0.025
    # The estimate is the visible top surface, so it sits above the centre.
    assert 0.0 < surface.position[2] - cube.position[2] < 0.04
    assert surface.depth.reliable
    assert surface.depth.uncertainty_m < 0.02

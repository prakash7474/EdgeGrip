"""TC-RL perception tests: multi-tool detection, filtering, tracking, losses."""

from __future__ import annotations

import pytest

from edgegrip.robot_lab.calibration import CalibrationError, TableCalibration
from edgegrip.robot_lab.types import BoundingBox

from .conftest import detection, make_engine, make_scripted_engine


def test_tc_rl_01_detects_multiple_tools_with_unique_inventory_ids():
    engine = make_engine()
    payload = engine.infer()

    objects = payload["inventory"]["objects"]
    labels = {obj["label"] for obj in objects}
    assert {"screwdriver", "wrench", "hammer", "pliers"} <= labels
    assert len(objects) == 6
    track_ids = [obj["track_id"] for obj in objects]
    assert len(set(track_ids)) == len(track_ids)
    assert all(obj["confidence"] > 0 for obj in objects)
    assert payload["perception"]["labels"]["perception"].startswith("MOCK PERCEPTION")
    assert payload["inventory"]["source"] == "mock"


def test_tc_rl_02_empty_scene_produces_no_detections(config, calibration):
    engine = make_engine(config, detections=[])
    payload = engine.infer()

    assert payload["perception"]["detections"] == []
    assert payload["inventory"]["objects"] == []
    assert payload["inventory"]["object_count"] == 0


def test_tc_rl_03_low_confidence_detections_are_rejected(config, calibration):
    engine = make_engine(
        config,
        detections=[detection(calibration, "screwdriver", 0.0, 0.04, confidence=0.10)],
    )
    payload = engine.infer()

    assert payload["inventory"]["objects"] == []
    excluded = payload["inventory"]["excluded"]
    assert excluded and excluded[0]["reason"] == "below_confidence_threshold"
    assert excluded[0]["threshold"] == config.confidence_threshold


def test_tc_rl_04_tracking_preserves_ids_across_small_movements(config, calibration):
    engine, adapter = make_scripted_engine(
        config, [detection(calibration, "screwdriver", 0.005, 0.045)],
    )
    first = engine.infer()["inventory"]["objects"][0]
    original = first["bounding_box"]

    adapter.scripted = [{
        "label": "screwdriver",
        "confidence": 0.9,
        "box": BoundingBox(original["x1"] + 9, original["y1"] + 3,
                           original["x2"] + 9, original["y2"] + 3),
    }]
    second = engine.infer()["inventory"]["objects"][0]

    assert second["track_id"] == first["track_id"]
    assert second["object_id"] == "det-001"


def test_tc_rl_28_lost_objects_keep_identity_until_marked_lost(config, calibration):
    engine, adapter = make_scripted_engine(
        config, [detection(calibration, "screwdriver", 0.0, 0.04)],
    )
    track_id = engine.infer()["inventory"]["objects"][0]["track_id"]

    adapter.scripted = []
    for _ in range(config.tracker_max_missing_frames + 1):
        engine.infer()

    lost = engine.inventory.get(track_id)
    assert lost is not None
    assert lost.state.value == "lost"
    assert lost.rejection_reason in {"lost_while_reserved", None}


def test_tc_rl_29_planar_calibration_round_trips_and_rejects_degenerate_data(config):
    from edgegrip.robot_lab.calibration import pinhole_homography

    calibration = pinhole_homography(config.camera)
    for x, y in [(0.0, 0.0), (0.2, -0.15), (-0.1, 0.2)]:
        u, v = calibration.table_point_to_image(x, y)
        back_x, back_y = calibration.image_point_to_table(u, v)
        assert abs(back_x - x) < 1e-6
        assert abs(back_y - y) < 1e-6

    image_points = [(100, 100), (400, 100), (400, 400), (100, 400)]
    table_points = [(0.0, 0.0), (0.4, 0.0), (0.4, 0.3), (0.0, 0.3)]
    fitted = TableCalibration.from_correspondences(image_points, table_points)
    assert fitted.image_point_to_table(100, 100) == pytest.approx((0.0, 0.0))

    with pytest.raises(CalibrationError):
        TableCalibration.from_correspondences(image_points[:3], table_points[:3])
    with pytest.raises(CalibrationError):
        TableCalibration.from_correspondences(
            [(0, 0), (1, 1), (2, 2), (3, 3)], [(0, 0), (1, 1), (2, 2), (3, 3)],
        )


def test_tc_rl_31_fixture_positions_are_inside_the_workspace(config):
    engine = make_engine(config)
    objects = engine.infer()["inventory"]["objects"]
    reachable = [obj for obj in objects if obj["reachable"]]
    assert len(reachable) >= 4
    for obj in objects:
        assert config.workspace.contains_xy(obj["location"]["x"], obj["location"]["y"])

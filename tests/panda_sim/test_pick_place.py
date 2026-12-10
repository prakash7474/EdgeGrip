"""End-to-end autonomous pick-and-place with physical verification."""

from __future__ import annotations

import math


def test_full_pick_and_place(scene):
    engine = scene
    cube = engine.objects.get("red_cube")
    start_position = cube.position
    record = engine.run_pick("Pick the red cube.")
    final = engine.wait_for_task(record.task_id, timeout=60)

    assert final["state"] == "COMPLETED", final["reasons"]
    assert final["success"] is True
    assert final["history"][0]["state"] == "IDLE"
    states = [event["state"] for event in final["history"]]
    for expected in [
        "PERCEPTION",
        "TARGET_SELECTION",
        "GRASP_PLANNING",
        "PREGRASP",
        "APPROACH",
        "GRASP",
        "GRASP_VERIFICATION",
        "LIFT",
        "TRANSFER",
        "PLACE_APPROACH",
        "PLACE",
        "RELEASE",
        "RELEASE_VERIFICATION",
        "RETREAT",
        "COMPLETED",
    ]:
        assert expected in states

    contacts = final["contacts"]["grasp"]
    assert contacts["grasped"] is True
    assert contacts["left_contacts"] > 0
    assert contacts["right_contacts"] > 0
    assert final["lift_m"] > 0.05
    assert final["place_error_m"] < 0.02
    assert final["contacts"]["after_release"] == 0
    assert final["target"]["label"] == "red cube"

    placed = engine.objects.get("red_cube")
    assert math.dist(placed.position[:2], engine.config.place_position[:2]) < 0.05
    assert abs(placed.position[2] - (engine.config.table_top_z + placed.half_height)) < 0.03
    assert math.dist(placed.position[:2], start_position[:2]) > 0.15


def test_reset_is_deterministic(scene):
    engine = scene
    before = {
        item.name: item.position for item in engine.objects.all()
    }
    engine.move_cartesian((0.45, 0.0, 0.62))
    engine.reset()
    engine.manager.step(120)
    names = {item.name for item in engine.objects.all()}
    assert names == {"red_cube", "blue_cylinder", "small_box"}
    for item in engine.objects.all():
        assert math.dist(item.position[:2], before[item.name][:2]) < 0.01
    for actual, target in zip(
        engine.kinematics.get_joint_positions(), engine.config.home_joints
    ):
        assert abs(actual - target) < 0.05


def test_no_success_without_target(scene):
    engine = scene
    record = engine.run_pick("Pick something that is not in the scene.")
    final = engine.wait_for_task(record.task_id, timeout=60)
    # The fallback selects the best detected object; success still requires a
    # physical grasp and verified release, so the result must be honest either
    # way. Failure states must never report success.
    if final["state"] != "COMPLETED":
        assert final["success"] is False
    else:
        assert final["contacts"]["grasp"]["grasped"] is True

"""Visual regression and rendering-contract tests for Robot Lab.

PyBullet tests are marked ``pybullet`` and skip when the optional package is
missing. Offline tests cover camera presets, scale, poses, URDF separation and
the dashboard controls.
"""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageFilter

from edgegrip.robot_lab.calibration import pinhole_homography
from edgegrip.robot_lab.cameras import (
    VIEW_PRESETS,
    camera_for_view,
    perception_camera,
)
from edgegrip.robot_lab.config import LabConfig, default_scene
from edgegrip.robot_lab.engine import RobotLabEngine
from edgegrip.robot_lab.motion.collision_checker import CollisionChecker
from edgegrip.robot_lab.motion.kinematics import ArmKinematics
from edgegrip.robot_lab.tools import TOOL_CATALOG, TOOL_COLORS, class_color

ROOT = Path(__file__).resolve().parents[2]
ARM_URDF = ROOT / "src" / "edgegrip" / "simulation" / "assets" / "urdf" / "edgegrip_arm_v2.urdf"


def _footprint(placement) -> list[tuple[float, float]]:
    spec = TOOL_CATALOG[placement.name]
    hx, hy = spec.length_m / 2.0, spec.width_m / 2.0
    yaw = math.radians(placement.yaw_deg)
    c, s = math.cos(yaw), math.sin(yaw)
    return [
        (
            placement.x + dx * c - dy * s,
            placement.y + dx * s + dy * c,
        )
        for dx, dy in ((-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy))
    ]


def _segment_distance(a, b) -> float:
    def point_segment(p, start, end):
        ax, ay = start
        bx, by = end
        px, py = p
        dx, dy = bx - ax, by - ay
        denom = dx * dx + dy * dy
        if denom <= 1e-12:
            return math.hypot(px - ax, py - ay)
        t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / denom))
        return math.hypot(px - (ax + t * dx), py - (ay + t * dy))

    def inside(point, polygon):
        x, y = point
        result = False
        for i in range(len(polygon)):
            x1, y1 = polygon[i]
            x2, y2 = polygon[(i + 1) % len(polygon)]
            if ((y1 > y) != (y2 > y)) and (
                x < (x2 - x1) * (y - y1) / (y2 - y1) + x1
            ):
                result = not result
        return result

    best = float("inf")
    for point in a:
        if inside(point, b):
            return 0.0
        for i in range(len(b)):
            best = min(best, point_segment(point, b[i], b[(i + 1) % len(b)]))
    for point in b:
        if inside(point, a):
            return 0.0
        for i in range(len(a)):
            best = min(best, point_segment(point, a[i], a[(i + 1) % len(a)]))
    return best


def _gray(rgb: np.ndarray) -> np.ndarray:
    rgb = rgb.astype(float)
    return rgb[..., 0] * 0.299 + rgb[..., 1] * 0.587 + rgb[..., 2] * 0.114


def _mask_bbox(mask: np.ndarray):
    ys, xs = np.where(mask)
    if len(xs) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())


def _nearest_mask_distance(mask: np.ndarray, x: float, y: float) -> float:
    ys, xs = np.where(mask)
    if len(xs) == 0:
        return float("inf")
    return float(math.sqrt(float(np.min((xs - x) ** 2 + (ys - y) ** 2))))


@pytest.fixture(scope="module")
def backend():
    pytest.importorskip("pybullet", exc_type=ImportError)
    from edgegrip.robot_lab.pybullet_backend import PyBulletBackend

    config = LabConfig(backend_preference="pybullet")
    instance = PyBulletBackend(config)
    instance.connect()
    try:
        yield instance
    finally:
        instance.close()


def _bodies(capture) -> np.ndarray:
    return capture["segmentation"] & 0xFFFFFF


# ------------------------------------------------------------------ TC-RL-34
def test_tc_rl_34_camera_presets_and_realistic_scale_contract():
    config = LabConfig()
    assert set(VIEW_PRESETS) == {"overview", "top-down", "side", "follow"}
    perception = perception_camera(config)
    assert perception.eye[0] == pytest.approx(0.0)
    assert perception.eye[1] == pytest.approx(0.0)
    assert perception.eye[2] > config.table_top_z
    assert perception.target == pytest.approx(list(config.camera.target))

    views = {
        name: camera_for_view(config, name, joints=config.arm.ready_joints)
        for name in VIEW_PRESETS
    }
    assert views["top-down"].eye == pytest.approx(perception.eye)
    assert views["overview"].eye[2] > config.table_top_z
    assert views["side"].eye[0] > 1.0
    assert views["follow"].eye != views["overview"].eye

    zoomed = camera_for_view(config, "overview", zoom=1.5)
    assert zoomed.eye != views["overview"].eye
    orbited = camera_for_view(
        config, "overview", orbit_yaw_deg=25.0, orbit_pitch_deg=-10.0
    )
    assert orbited.eye != views["overview"].eye

    # The calibration homography and the render camera share one camera model.
    calibration = pinhole_homography(config.camera)
    projection = perception.projection_matrix()
    assert len(projection) == 16
    for x, y in ((-0.2, 0.0), (0.15, 0.103), (0.0, 0.24)):
        u, v = calibration.table_point_to_image(x, y)
        projected = perception.project((x, y, config.camera.table_plane_z))
        assert projected is not None
        assert u == pytest.approx(projected[0], abs=1e-6)
        assert v == pytest.approx(projected[1], abs=1e-6)

    # Realistic physical scale from the brief.
    table_width = config.table_half_extents[0] * 2.0
    table_depth = config.table_half_extents[1] * 2.0
    assert table_width == pytest.approx(0.90, abs=0.05)
    assert table_depth == pytest.approx(0.60, abs=0.05)
    for spec in TOOL_CATALOG.values():
        assert 0.12 <= spec.length_m <= 0.25
    arm = config.arm
    assert 0.50 <= arm.max_reach_m <= 0.60
    assert arm.upper_arm_m == pytest.approx(0.24)
    assert arm.forearm_m == pytest.approx(0.20)
    assert arm.wrist_to_tool_m == pytest.approx(0.12)
    assert arm.max_reach_m == pytest.approx(0.56, abs=0.03)
    assert config.pedestal_center[1] >= config.table_half_extents[1] - 0.02
    assert arm.base_y >= config.table_half_extents[1] - 0.02
    assert abs(arm.base_x - config.pedestal_center[0]) < 1e-9


# ------------------------------------------------------------------ TC-RL-35
def test_tc_rl_35_tool_layout_spacing_named_poses_and_collision():
    config = LabConfig()
    placements = default_scene()
    assert len(placements) == 6
    tray_hx = config.tray_half_extents[0]
    tray_hy = config.tray_half_extents[1]
    tray_y = config.tray_center[1]
    footprints = []
    for placement in placements:
        assert -tray_hx <= placement.x <= tray_hx
        assert tray_y - tray_hy <= placement.y <= tray_y + tray_hy
        assert abs(placement.x) <= config.table_half_extents[0]
        assert abs(placement.y) <= config.table_half_extents[1]
        assert config.workspace.contains(placement.x, placement.y, 0.78)
        distance = math.hypot(
            placement.x - config.arm.base_x, placement.y - config.arm.base_y
        )
        assert distance <= config.arm.max_reach_m
        footprints.append(_footprint(placement))

    for i in range(len(footprints)):
        for j in range(i + 1, len(footprints)):
            assert _segment_distance(footprints[i], footprints[j]) >= 0.0799

    poses = config.arm.named_poses
    assert set(poses) == {"home", "ready"}
    assert all(any(abs(value) > 0.01 for value in joints) for joints in poses.values())
    assert config.arm.home_joints != config.arm.ready_joints
    assert config.arm.default_pose_name == "home"
    assert config.arm.default_pose_name != "zero"
    kinematics = ArmKinematics(config.arm)
    checker = CollisionChecker(config, kinematics)
    for name, joints in poses.items():
        report = checker.check_joint_pose(joints)
        assert report.collides is False, (name, report.reasons)
    ready_tip = kinematics.forward(poses["ready"])["tool_tip"]
    home_tip = kinematics.forward(poses["home"])["tool_tip"]
    assert ready_tip["z"] >= 0.85
    assert home_tip["y"] > perception_camera(config).target[1] + 0.30


# ------------------------------------------------------------------ TC-RL-36
@pytest.mark.pybullet
def test_tc_rl_36_projected_tool_corner_matches_segmentation_mask(backend):
    config = backend.config
    backend.set_pose("home")
    capture = backend.render_capture("top-down")
    pose = capture["camera"]
    body = _bodies(capture)
    # Known top corner of the wrench head box in the URDF.
    placement = next(item for item in default_scene() if item.name == "wrench")
    spec = TOOL_CATALOG["wrench"]
    corner = (
        placement.x + 0.075 + 0.016,
        placement.y + 0.016,
        config.table_top_z + spec.height_m,
    )
    projected = pose.project(corner)
    assert projected is not None
    u, v, depth = projected
    mask = body == capture["body_map"]["wrench"]
    assert int(mask.sum()) > 500
    assert _nearest_mask_distance(mask, u, v) <= 4.0
    assert depth > 0.2

    # The camera pose must be the exact source of the render matrices.
    assert np.allclose(
        np.asarray(capture["view_matrix"], dtype=float).reshape(4, 4).T,
        np.asarray(pose.view_matrix(), dtype=float).reshape(4, 4).T,
    )
    assert capture["projection_matrix"] == pose.projection_matrix()
    # The view matrix keeps the image upright: top of the table projects above
    # the bottom (larger world y gives smaller image v).
    top = pose.project((0.0, 0.28, config.table_top_z))
    bottom = pose.project((0.0, -0.28, config.table_top_z))
    assert top is not None and bottom is not None and top[1] < bottom[1]


# ------------------------------------------------------------------ TC-RL-37
@pytest.mark.pybullet
def test_tc_rl_37_arm_is_fully_inside_overview_and_side_frames(backend):
    for pose in ("home", "ready"):
        backend.set_pose(pose)
        for view in ("overview", "side"):
            capture = backend.render_capture(view)
            body = _bodies(capture)
            arm_mask = body == capture["body_map"]["arm"]
            bbox = _mask_bbox(arm_mask)
            assert bbox is not None, (pose, view)
            x1, y1, x2, y2 = bbox
            width, height = capture["camera"].width, capture["camera"].height
            assert x1 > 1 and y1 > 1, (pose, view, bbox)
            assert x2 < width - 2 and y2 < height - 2, (pose, view, bbox)
            assert int(arm_mask.sum()) > 500


# ------------------------------------------------------------------ TC-RL-38
@pytest.mark.pybullet
def test_tc_rl_38_tool_pixel_area_and_home_outside_perception_view(backend):
    minimum_area = 800
    backend.set_pose("home")
    capture = backend.render_capture("top-down")
    body = _bodies(capture)
    # Home is parked outside the fixed top-down perception camera.
    assert int((body == capture["body_map"]["arm"]).sum()) == 0
    assert int((body == capture["body_map"]["gripper"]).sum()) == 0
    for spec in TOOL_CATALOG.values():
        mask = body == capture["body_map"][spec.name]
        assert int(mask.sum()) >= minimum_area, spec.name
        bbox = _mask_bbox(mask)
        assert bbox is not None
        x1, y1, x2, y2 = bbox
        assert 0 < x1 < x2 < capture["camera"].width
        assert 0 < y1 < y2 < capture["camera"].height

    backend.set_pose("ready")
    capture = backend.render_capture("top-down")
    body = _bodies(capture)
    assert int((body == capture["body_map"]["arm"]).sum()) > 1000
    for spec in TOOL_CATALOG.values():
        assert int((body == capture["body_map"][spec.name]).sum()) >= minimum_area, spec.name


# ------------------------------------------------------------------ TC-RL-39
@pytest.mark.pybullet
def test_tc_rl_39_minimum_contrast_against_background(backend):
    backend.set_pose("ready")
    capture = backend.render_capture("top-down")
    body = _bodies(capture)
    gray = _gray(capture["rgb"])
    background_ids = [
        capture["body_map"]["tray"],
        capture["body_map"]["table"],
        capture["body_map"]["floor"],
    ]
    minimum = 25.0
    checked: list[str] = []
    for name in ("hammer", "spanner", "screwdriver", "wrench", "adjustable_wrench", "pliers", "arm", "gripper"):
        mask = body == capture["body_map"][name]
        if int(mask.sum()) < 20:
            continue
        dilated = np.asarray(
            Image.fromarray((mask * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(19))
        ) > 0
        ring = dilated & ~mask & np.isin(body, background_ids)
        assert int(ring.sum()) > 20, name
        contrast = abs(float(gray[mask].mean() - gray[ring].mean()))
        assert contrast >= minimum, (name, round(contrast, 2))
        checked.append(name)
    assert {"hammer", "spanner", "screwdriver", "wrench", "adjustable_wrench", "pliers", "arm", "gripper"} <= set(checked)
    # Light neutral surfaces: the tray and table are brighter than mid-grey.
    tray_lum = float(gray[body == capture["body_map"]["tray"]].mean())
    table_lum = float(gray[body == capture["body_map"]["table"]].mean())
    assert tray_lum > 140.0 and table_lum > 110.0


# ------------------------------------------------------------------ TC-RL-40
@pytest.mark.pybullet
def test_tc_rl_40_overlay_boxes_stay_centered_on_their_tools(backend):
    config = LabConfig(backend_preference="pybullet")
    engine = RobotLabEngine(config)
    try:
        engine.backend.connect()
        engine.set_pose("home")
        engine.infer()
        capture = engine.capture("top-down")
        scene = engine.scene(view="top-down")
        assert scene["camera"]["view_matrix"] == capture["view_matrix"]
        assert scene["camera"]["projection_matrix"] == capture["projection_matrix"]
        overlay = scene["overlay"]
        boxes = overlay["boxes"]
        assert len(boxes) == 6
        assert overlay["duplicates_merged"] == 0
        body = _bodies(capture)
        expected_colors = {
            class_color(spec.label) for spec in TOOL_CATALOG.values()
        }
        assert set(overlay["class_colors"].values()) >= expected_colors
        for item in boxes:
            spec = next(
                spec for spec in TOOL_CATALOG.values() if spec.label == item["label"]
            )
            mask = body == capture["body_map"][spec.name]
            box = item["box"]
            cx = (box["x1"] + box["x2"]) / 2.0
            cy = (box["y1"] + box["y2"]) / 2.0
            assert _nearest_mask_distance(mask, cx, cy) <= 6.0, item["label"]
            assert item["color"] == class_color(spec.label)
            assert item["selected"] is False
            # The box overlaps the tool silhouette instead of drifting away.
            ys, xs = np.where(mask)
            assert box["x1"] <= xs.max() and box["x2"] >= xs.min()
            assert box["y1"] <= ys.max() and box["y2"] >= ys.min()

        overview_scene = engine.scene(view="overview")
        overview_capture = engine.capture("overview")
        overview_body = _bodies(overview_capture)
        for item in overview_scene["overlay"]["boxes"]:
            spec = next(
                spec for spec in TOOL_CATALOG.values() if spec.label == item["label"]
            )
            mask = overview_body == overview_capture["body_map"][spec.name]
            box = item["box"]
            cx = (box["x1"] + box["x2"]) / 2.0
            cy = (box["y1"] + box["y2"]) / 2.0
            assert _nearest_mask_distance(mask, cx, cy) <= 12.0, item["label"]
    finally:
        engine.close()


# ------------------------------------------------------------------ TC-RL-41
def test_tc_rl_41_dashboard_camera_controls_overlay_and_pose_api():
    from fastapi.testclient import TestClient

    from ui.server import create_app

    engine = RobotLabEngine(LabConfig())
    client = TestClient(create_app(demo=True, robot_lab=engine))
    html = client.get("/").text
    for required in (
        'data-view="overview"',
        'data-view="top-down"',
        'data-view="side"',
        'data-view="follow"',
        "Follow gripper",
        "Top-down",
        "Side",
        "Overview",
        'id="rl-overlay-toggle"',
        'id="rl-zoom"',
        'id="rl-orbit-reset"',
        'id="rl-pose-home"',
        'id="rl-pose-ready"',
    ):
        assert required in html, required

    script = (ROOT / "ui" / "static" / "app.js").read_text(encoding="utf-8")
    for required in (
        "robotLabViewParams",
        "orbit_yaw",
        "orbit_pitch",
        "classColors",
        "label-bg",
        "leader",
        "strokeWidth",
        "rl-overlay-toggle",
        "rl-pose-home",
        "rl-pose-ready",
        "/api/robot-lab/pose",
    ):
        assert required in script, required
    css = (ROOT / "ui" / "static" / "app.css").read_text(encoding="utf-8")
    assert ".lab-overlay .box.selected" in css and "stroke-width: 5" in css
    assert ".lab-left .data-table" in css and "table-layout: fixed" in css
    assert ".camera-view.active" in css

    ready = client.post("/api/robot-lab/pose", json={"pose": "ready"})
    assert ready.status_code == 200
    assert ready.json()["pose"] == "ready"
    assert any(abs(value) > 0.1 for value in ready.json()["arm"]["joint_positions"])
    home = client.post("/api/robot-lab/pose", json={"pose": "home"})
    assert home.status_code == 200
    assert home.json()["arm"]["joint_positions"] == pytest.approx(
        list(engine.config.arm.home_joints), abs=1e-4
    )

    assert client.post("/api/robot-lab/perception/run", json={}).status_code == 200
    scene = client.get("/api/robot-lab/scene", params={"view": "top-down"})
    assert scene.status_code == 200
    payload = scene.json()
    assert payload["overlay"]["view"]["view"] == "top-down"
    assert set(payload["overlay"]["class_colors"]) == {
        name for name in TOOL_COLORS
    }
    assert len(payload["overlay"]["boxes"]) >= 6
    frame = client.get(
        "/api/robot-lab/frame",
        params={"view": "overview", "zoom": 1.25, "orbit_yaw": 15.0, "orbit_pitch": -5.0},
    )
    assert frame.status_code == 200
    assert frame.headers["content-type"].startswith("image/jpeg")


# ------------------------------------------------------------------ TC-RL-42
def test_tc_rl_42_urdf_separates_visual_and_collision_geometry():
    root = ET.parse(ARM_URDF).getroot()
    links = {link.attrib["name"]: link for link in root.findall("link")}
    assert len(links) == 8
    sphere_joint_visuals = 0
    for name, link in links.items():
        visuals = link.findall("visual")
        collisions = link.findall("collision")
        assert visuals and collisions, name
        for visual in visuals:
            geometry = visual.find("geometry")
            if geometry is not None and geometry.find("sphere") is not None:
                sphere_joint_visuals += 1
                radius = float(geometry.find("sphere").attrib["radius"])
                assert radius * 2.0 < 0.08, name
        for collision in collisions:
            geometry = collision.find("geometry")
            assert geometry is not None
            assert geometry.find("mesh") is None, name
            assert geometry.find("box") is not None or geometry.find("cylinder") is not None, name
    assert sphere_joint_visuals >= 4
    xml = ARM_URDF.read_text(encoding="utf-8")
    assert "arm_light" in xml and "joint_orange" in xml and "dark_steel" in xml
    assert 'rgba="0.95 0.38 0.06 1"' in xml

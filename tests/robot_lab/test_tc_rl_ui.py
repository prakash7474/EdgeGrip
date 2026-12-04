"""TC-RL dashboard tests: screen, inventory, plan-only and stop controls."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from edgegrip.robot_lab.config import LabConfig
from edgegrip.robot_lab.engine import RobotLabEngine
from ui.server import create_app

STATIC = Path(__file__).resolve().parents[2] / "ui" / "static"


def _client(engine: RobotLabEngine | None = None, **kwargs) -> TestClient:
    app = create_app(demo=True, robot_lab=engine or RobotLabEngine(LabConfig()), **kwargs)
    return TestClient(app)


def test_tc_rl_21_robot_lab_screen_renders():
    client = _client()
    response = client.get("/")

    assert response.status_code == 200
    html = response.text
    assert 'data-screen="robot-lab"' in html
    assert 'href="#/robot-lab"' in html
    assert 'id="rl-frame"' in html
    assert 'id="rl-objects"' in html
    assert 'id="rl-instruction-form"' in html
    assert 'id="rl-stop"' in html
    assert "No physical actuator is ever commanded" in html

    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/app.css").status_code == 200
    script = (STATIC / "app.js").read_text(encoding="utf-8")
    assert '"robot-lab"' in script
    assert "api(\"/api/robot-lab/status\")" in script
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    assert ".lab-layout" in css and ".lab-frame" in css


def test_tc_rl_22_object_inventory_displays_returned_detections():
    client = _client()
    run = client.post("/api/robot-lab/perception/run", json={})
    assert run.status_code == 200

    objects = client.get("/api/robot-lab/objects").json()
    assert objects["object_count"] >= 4
    labels = {item["label"] for item in objects["objects"]}
    assert {"screwdriver", "wrench", "hammer", "pliers"} <= labels
    assert all("bounding_box" in item for item in objects["objects"])
    assert objects["perception"]["label"].startswith("MOCK PERCEPTION")

    script = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "rl-objects" in script
    assert "bounding_box" in script
    assert "obj.reachable ?" in script


def test_tc_rl_23_plan_only_mode_never_starts_motion():
    engine = RobotLabEngine(LabConfig())
    client = _client(engine)
    mode = client.post(
        "/api/robot-lab/mode", json={"mode": "PLAN_ONLY", "confirm": False},
    )
    assert mode.status_code == 200

    created = client.post(
        "/api/robot-lab/tasks", json={"instruction": "Pick the screwdriver."},
    )
    assert created.status_code == 200
    task_id = created.json()["task"]["task_id"]
    planned = client.post(f"/api/robot-lab/tasks/{task_id}/plan", json={})
    assert planned.status_code == 200
    assert planned.json()["task"]["state"] == "AWAITING_APPROVAL"

    executed = client.post(
        f"/api/robot-lab/tasks/{task_id}/execute", json={"approved": True},
    )
    assert executed.status_code == 409
    assert "never starts motion" in executed.json()["detail"]
    assert engine.backend.command_log == []
    assert engine.tasks.get(task_id).state.value == "AWAITING_APPROVAL"


def test_tc_rl_24_simulation_stop_button_works():
    engine = RobotLabEngine(LabConfig())
    client = _client(engine)
    client.post("/api/robot-lab/mode", json={"mode": "AUTO_SIMULATION", "confirm": True})
    task_id = client.post(
        "/api/robot-lab/tasks", json={"instruction": "Pick the pliers."},
    ).json()["task"]["task_id"]
    assert client.post(f"/api/robot-lab/tasks/{task_id}/plan", json={}).status_code == 200

    stopped = client.post("/api/robot-lab/stop", json={})
    assert stopped.status_code == 200
    assert stopped.json()["estopped"] is True
    assert client.get("/api/robot-lab/status").json()["safety"]["estop"] is True

    refused = client.post(f"/api/robot-lab/tasks/{task_id}/execute", json={"approved": True})
    assert refused.status_code == 409
    assert "emergency stop" in refused.json()["detail"]
    assert engine.backend.command_log == []

    reset = client.post("/api/robot-lab/reset", json={})
    assert reset.status_code == 200
    assert client.get("/api/robot-lab/status").json()["safety"]["estop"] is False


def test_tc_rl_30_read_only_dashboard_blocks_robot_lab_writes():
    client = _client(read_only=True)

    response = client.post(
        "/api/robot-lab/tasks", json={"instruction": "Pick the screwdriver."},
    )

    assert response.status_code == 403
    assert "read-only" in response.text.lower()

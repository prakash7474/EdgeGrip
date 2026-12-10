"""FastAPI router integration with the existing EdgeGrip console."""

from __future__ import annotations

from fastapi.testclient import TestClient

from ui.server import create_app


def make_client(engine) -> TestClient:
    return TestClient(create_app(demo=True, panda_sim=engine))


def test_status_and_start(engine):
    client = make_client(engine)
    response = client.get("/api/panda/status")
    assert response.status_code == 200
    assert response.json()["started"] is True
    assert response.json()["robot"]["dof"] == 7


def test_frame_stream(engine):
    response = client_get_frame(engine)
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert len(response.content) > 5000


def client_get_frame(engine):
    client = make_client(engine)
    return client.get("/api/panda/stream/frame")


def test_invalid_joint_request_rejected(engine):
    client = make_client(engine)
    response = client.post("/api/panda/move/joints", json={"joints": [0.0, 0.0]})
    assert response.status_code == 422
    response = client.post(
        "/api/panda/move/joints",
        json={"joints": [0.0, 0.0, 0.0, -5.0, 0.0, 0.0, 0.0]},
    )
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "JOINT_LIMIT"


def test_spawn_and_perception_endpoint(engine):
    client = make_client(engine)
    response = client.post(
        "/api/panda/objects",
        json={"kind": "cube", "position": [0.45, -0.08, 0.42], "mass": 0.1},
    )
    assert response.status_code == 200
    engine.manager.step(60)
    response = client.post(
        "/api/panda/perception/run", json={"instruction": "Pick the red cube."}
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["observations"]
    assert payload["backend"] in {"color_segmentation", "mirage"}


def test_estop_endpoint_blocks_moves(engine):
    client = make_client(engine)
    response = client.post("/api/panda/estop")
    assert response.status_code == 200
    assert response.json()["estop"] is True
    response = client.post("/api/panda/move/home")
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "ESTOP"
    response = client.post("/api/panda/estop/clear")
    assert response.status_code == 200
    assert response.json()["estop"] is False


def test_unknown_task_is_404(engine):
    client = make_client(engine)
    assert client.get("/api/panda/tasks/does-not-exist").status_code == 404
    assert client.post("/api/panda/tasks/does-not-exist/cancel").status_code == 404

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from perception.config import PerceptionConfig
from perception.detector import DetectionResult
from perception.schemas import Box, Detection
from perception.server import create_app


class FakeDetector:
    def __init__(self):
        self.calls = 0

    def detect(self, image, prompts=None, box_threshold=None, text_threshold=None, task_id=None):
        self.calls += 1
        return DetectionResult(
            task_id=task_id or "t",
            status="success",
            image_width=image.width,
            image_height=image.height,
            detections=[Detection(label="screwdriver", score=0.9, box=Box(x1=1, y1=2, x2=10, y2=20))],
            model_id="m",
            device="cpu",
            inference_ms=1.23,
        )


def _config():
    return PerceptionConfig(
        model_id="m",
        detection_threshold=0.3,
        text_threshold=0.25,
        device="cpu",
        camera_index=0,
        camera_enabled=False,
        max_upload_bytes=1024 * 1024,
        min_image_dimension=16,
        max_image_dimension=4096,
        max_prompts=16,
        max_prompt_length=64,
        annotated_output_dir=__import__("pathlib").Path("/tmp/ann"),
        allowed_prompts=("screwdriver",),
        default_prompts=("screwdriver",),
    )


def _png():
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), "white").save(buf, format="PNG")
    return buf.getvalue()


def test_m1_health():
    app = create_app(config=_config(), detector=FakeDetector())
    client = TestClient(app)
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["model"] == "m"


def test_m1_detect_success():
    app = create_app(config=_config(), detector=FakeDetector())
    client = TestClient(app)
    r = client.post(
        "/api/v1/perception/detect",
        files={"file": ("x.png", _png(), "image/png")},
        data={"prompt": "screwdriver"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "success"
    assert body["detections"][0]["label"] == "screwdriver"
    assert body["image"]["width"] == 64


def test_m1_detect_bad_type():
    app = create_app(config=_config(), detector=FakeDetector())
    client = TestClient(app)
    r = client.post(
        "/api/v1/perception/detect",
        files={"file": ("x.txt", b"hello", "text/plain")},
    )
    assert r.status_code == 400


def test_m1_detect_too_large():
    config = _config()
    config = PerceptionConfig(**{**config.__dict__, "max_upload_bytes": 10})
    app = create_app(config=config, detector=FakeDetector())
    client = TestClient(app)
    r = client.post(
        "/api/v1/perception/detect",
        files={"file": ("x.png", _png(), "image/png")},
    )
    assert r.status_code == 413


def test_m1_detect_bad_threshold():
    app = create_app(config=_config(), detector=FakeDetector())
    client = TestClient(app)
    r = client.post(
        "/api/v1/perception/detect",
        files={"file": ("x.png", _png(), "image/png")},
        data={"threshold": "2.0"},
    )
    assert r.status_code in (400, 422)

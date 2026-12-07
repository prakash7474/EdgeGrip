"""API and UI tests for the Vision Intelligence screen.

Mirage is mocked. The console's existing Host/Origin/CSRF/read-only gate is
exercised too, because the vision endpoint is mounted on the same app.
"""

from __future__ import annotations

import io
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from edgegrip.vision.analyzer import VisionAnalyzer
from edgegrip.vision.backends import InferenceError, ModelUnavailableError
from ui.server import create_app

from .test_vision import FakeBackend, full_record, make_config

STATIC = Path(__file__).resolve().parents[2] / "ui" / "static"


def image_bytes(width: int = 200, height: int = 100, fmt: str = "PNG") -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (90, 120, 150)).save(buffer, format=fmt)
    return buffer.getvalue()


def client_for(analyzer=None, **kwargs) -> TestClient:
    vision = analyzer or VisionAnalyzer(make_config(), backend=FakeBackend(full_record()))
    kwargs.setdefault(
        "audit_path", Path(tempfile.mkdtemp(prefix="vision-audit-")) / "ui_audit.jsonl"
    )
    return TestClient(create_app(demo=True, vision=vision, **kwargs))


def analyze_upload(client: TestClient, data: bytes, name: str = "photo.png"):
    return client.post(
        "/api/vision/analyze",
        content=data,
        headers={"Content-Type": "image/png", "X-Image-Name": name},
    )


def test_mirage_api_status_reports_enabled_mirage():
    client = client_for()
    response = client.get("/api/vision/status")
    assert response.status_code == 200
    body = response.json()
    assert body["enabled"] is True
    assert body["backend"] == "mirage"
    assert body["model"] == "mirage"
    assert body["device"] == "cpu"
    assert body["loaded"] is True
    assert body["backends"] == ["mirage", "grounding_dino"]
    assert "never execute robot commands" in body["note"]


def test_mirage_api_status_reports_disabled_without_breaking_the_console():
    analyzer = VisionAnalyzer(make_config(enabled=False), backend=FakeBackend({}))
    client = client_for(analyzer)
    status = client.get("/api/vision/status").json()
    assert status["enabled"] is False
    assert client.get("/api/home").status_code == 200


def test_mirage_api_status_surfaces_configuration_errors(monkeypatch):
    monkeypatch.setenv("MIRAGE_CONFIDENCE_THRESHOLD", "9")
    app = create_app(demo=True)
    client = TestClient(app)
    status = client.get("/api/vision/status").json()
    assert status["enabled"] is False
    assert "invalid" in status["error"].lower()


def test_mirage_api_analyze_returns_the_standard_response():
    client = client_for()
    response = analyze_upload(client, image_bytes())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "success"
    assert body["model"] == "mirage"
    assert body["backend"] == "mirage"
    assert body["image"] == {"width": 200, "height": 100, "filename": "photo.png"}
    assert body["objects"][0]["label"] == "screwdriver"
    assert body["objects"][0]["bbox"] == {"x1": 20, "y1": 12, "x2": 70, "y2": 42}
    assert body["objects"][0]["attributes"]["color"] == "red"
    assert body["text"][0]["text"] == "M8"
    assert body["relationships"][0]["description"] == "screwdriver next to bolt"
    assert body["segmentation"][0]["object_id"] == "object_1"
    assert body["inference_ms"] >= 0
    assert "screwdriver" in body["scene_summary"]


def test_mirage_api_analyze_rejects_an_invalid_image():
    client = client_for()
    response = analyze_upload(client, b"definitely not an image")
    assert response.status_code == 400
    assert "valid image" in response.json()["detail"]


def test_mirage_api_analyze_rejects_an_empty_body():
    client = client_for()
    response = client.post(
        "/api/vision/analyze",
        content=b"",
        headers={"Content-Type": "image/png"},
    )
    assert response.status_code == 400


def test_mirage_api_analyze_rejects_an_unsupported_backend():
    client = client_for()
    response = client.post(
        "/api/vision/analyze?backend=oracle",
        content=image_bytes(),
        headers={"Content-Type": "image/png"},
    )
    assert response.status_code == 400


def test_mirage_api_analyze_reports_model_unavailable_as_503():
    analyzer = VisionAnalyzer(
        make_config(),
        backend=FakeBackend(error=ModelUnavailableError("model not installed")),
    )
    client = client_for(analyzer)
    response = analyze_upload(client, image_bytes())
    assert response.status_code == 503
    assert "not installed" in response.json()["detail"]


def test_mirage_api_analyze_reports_inference_failure_as_500():
    analyzer = VisionAnalyzer(
        make_config(), backend=FakeBackend(error=InferenceError("decode failed"))
    )
    client = client_for(analyzer)
    response = analyze_upload(client, image_bytes())
    assert response.status_code == 500
    assert "analysis failed" in response.json()["detail"]


def test_mirage_api_analyze_rejects_an_image_over_the_limit():
    analyzer = VisionAnalyzer(
        make_config(max_upload_bytes=500), backend=FakeBackend(full_record())
    )
    client = client_for(analyzer)
    response = analyze_upload(client, image_bytes(400, 400))
    assert response.status_code == 413


def test_mirage_api_analyze_requires_csrf_for_a_browser_request():
    client = client_for()
    response = client.post(
        "/api/vision/analyze",
        content=image_bytes(),
        headers={
            "Content-Type": "image/png",
            "Origin": "http://testserver",
        },
    )
    assert response.status_code == 403
    assert response.json()["reason"] == "csrf"

    session = client.get("/api/session").json()
    allowed = client.post(
        "/api/vision/analyze",
        content=image_bytes(),
        headers={
            "Content-Type": "image/png",
            "Origin": "http://testserver",
            "X-CSRF-Token": session["csrf_token"],
        },
    )
    assert allowed.status_code == 200


def test_mirage_api_read_only_console_blocks_analysis():
    analyzer = VisionAnalyzer(make_config(), backend=FakeBackend(full_record()))
    client = client_for(analyzer, read_only=True)
    response = analyze_upload(client, image_bytes())
    assert response.status_code == 403
    assert response.json()["reason"] == "read_only"


def test_mirage_api_analyze_with_grounding_dino_provider_name():
    class Detector:
        def detect(self, image):
            from edgegrip.perception.detector import DetectionResult
            from edgegrip.perception.schemas import Box, Detection

            return DetectionResult(
                task_id="t1",
                status="success",
                image_width=200,
                image_height=100,
                detections=[
                    Detection(label="wrench", score=0.9, box=Box(x1=10, y1=10, x2=60, y2=50))
                ],
                model_id="grounding-dino-test",
                device="cpu",
                inference_ms=4.0,
            )

    from edgegrip.vision.backends import GroundingDinoBackend

    analyzer = VisionAnalyzer(
        make_config(backend="grounding_dino"),
        backend=GroundingDinoBackend(make_config(), detector=Detector()),
    )
    client = client_for(analyzer)
    response = analyze_upload(client, image_bytes())
    assert response.status_code == 200, response.text
    assert response.json()["backend"] == "grounding_dino"
    assert response.json()["objects"][0]["label"] == "wrench"


def test_mirage_api_vision_screen_and_assets_are_present():
    client = client_for()
    html = client.get("/").text
    assert 'data-screen="vision"' in html
    assert 'href="#/vision"' in html
    assert 'id="vision-file"' in html
    assert 'id="vision-preview"' in html
    assert 'id="vision-video"' in html
    assert 'id="vision-browser"' in html
    assert 'id="vision-shot"' in html
    assert 'id="vision-analyze"' in html
    assert 'id="vision-overlay"' in html
    assert 'id="vision-objects"' in html
    assert 'id="vision-text"' in html
    assert 'id="vision-relationships"' in html
    assert 'id="vision-model-badge"' in html
    assert "no summary or label is sent to a robot" in html

    script = (STATIC / "app.js").read_text(encoding="utf-8")
    assert '"vision"' in script
    assert 'api("/api/vision/status")' in script
    assert '"/api/vision/analyze"' in script
    assert "vision-overlay" in script
    assert "bbox_normalized" in script
    assert "getUserMedia" in script
    assert "facingMode" in script
    assert "stopVisionCamera" in script
    assert "takeVisionPhoto" in script
    assert "drawImage" in script
    assert "getTracks()" in script

    css = (STATIC / "app.css").read_text(encoding="utf-8")
    assert ".vision-layout" in css
    assert ".vision-frame" in css
    assert ".vision-box" in css
    assert ".vision-mask" in css

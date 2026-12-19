"""Tests for EdgeGrip's 3-tier local perception & local LLM control stack."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from edgegrip.decisions.agent import DecisionAgent
from edgegrip.local_control import (
    FrameGatedPerception,
    LocalCommandRouter,
    LocalControlConfig,
    LocalControlConfigError,
    LocalLLMAgent,
    extract_json_object,
    is_loopback_url,
)
from edgegrip.robot_lab.config import LabConfig
from edgegrip.robot_lab.engine import RobotLabEngine
from edgegrip.robot_lab.perception import PerceptionResult
from edgegrip.robot_lab.types import AutonomyMode, BoundingBox, Detection2D, PerceptionSource
from ui.server import create_app

ROOT = Path(__file__).resolve().parents[2]


class _CountingAdapter:
    source = PerceptionSource.MOCK
    model_id = "counting-detector"
    device = "cpu"

    def __init__(self, confidence: float = 0.92) -> None:
        self.calls = 0
        self.confidence = confidence

    def detect(self, image=None, prompts=None) -> PerceptionResult:
        self.calls += 1
        return PerceptionResult(
            detections=[
                Detection2D(
                    object_id="det-001",
                    label="screwdriver",
                    confidence=self.confidence,
                    box=BoundingBox(100, 100, 160, 140),
                    source=PerceptionSource.MOCK,
                )
            ],
            source=PerceptionSource.MOCK,
            inference_ms=25.0,
            image_width=640,
            image_height=480,
            model_id=self.model_id,
            device=self.device,
            labels={"perception": "counting"},
        )


def _start_mock_llm(responses: dict[str, tuple[int, dict]]):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            code, payload = responses.get("GET " + self.path, (404, {"error": "not found"}))
            body = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length else b"{}"
            Handler.last_request = json.loads(raw.decode("utf-8"))
            code, payload = responses.get("POST " + self.path, (404, {"error": "not found"}))
            body = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, Handler, f"http://127.0.0.1:{port}/v1"


# ---------------------------------------------------------------------- Config
def test_local_config_defaults_and_loopback_guard():
    cfg = LocalControlConfig()
    assert cfg.llm_enabled is False
    assert is_loopback_url(cfg.llm_base_url) is True
    assert is_loopback_url("https://api.openai.com/v1") is False

    with pytest.raises(LocalControlConfigError):
        LocalControlConfig(llm_base_url="https://example.com/v1")

    remote_ok = LocalControlConfig(
        llm_base_url="https://example.com/v1", llm_allow_remote=True
    )
    assert remote_ok.llm_allow_remote is True

    with pytest.raises(LocalControlConfigError):
        LocalControlConfig(llm_max_tokens=5000)

    assert "llm_base_url" in cfg.to_dict()


# -------------------------------------------------------- Frame-gated cache
def test_frame_gated_perception_caches_static_frames_and_invalidates_on_change():
    adapter = _CountingAdapter(confidence=0.90)
    gated = FrameGatedPerception(
        adapter, diff_threshold=0.02, max_age_s=10.0, min_confidence=0.6
    )

    frame_a = Image.fromarray(np.full((48, 64, 3), 120, dtype=np.uint8))
    frame_a_same = Image.fromarray(np.full((48, 64, 3), 121, dtype=np.uint8))
    frame_b = Image.fromarray(np.full((48, 64, 3), 240, dtype=np.uint8))

    r1 = gated.detect(frame_a, prompts="tools")
    assert adapter.calls == 1
    assert r1.labels["perception_cache"] == "miss"
    assert r1.labels["needs_escalation"] == "no"

    r2 = gated.detect(frame_a_same, prompts="tools")
    assert adapter.calls == 1
    assert r2.labels["perception_cache"] == "hit"
    assert gated.stats.cache_hits == 1
    assert gated.stats.saved_ms_estimate == pytest.approx(25.0)

    # Prompt change invalidates cache
    r3 = gated.detect(frame_a_same, prompts="different")
    assert adapter.calls == 2
    assert r3.labels["perception_cache"] == "miss"

    # Large frame change triggers fresh detection
    r4 = gated.detect(frame_b, prompts="different")
    assert adapter.calls == 3
    assert r4.labels["perception_cache"] == "miss"

    # Forced refresh bypasses cache
    r5 = gated.detect(frame_b, prompts="different", force=True)
    assert adapter.calls == 4
    assert r5.labels["perception_cache"] == "miss"

    gated.clear_cache()
    assert gated.status()["has_cached_frame"] is False


def test_frame_gated_perception_flags_low_confidence_for_escalation():
    gated = FrameGatedPerception(_CountingAdapter(confidence=0.35), min_confidence=0.6)
    frame = Image.fromarray(np.full((48, 64, 3), 100, dtype=np.uint8))
    result = gated.detect(frame)
    assert result.labels["needs_escalation"] == "yes"


# --------------------------------------------------------------- LocalLLMAgent
def test_extract_json_handles_think_tags_and_fences():
    raw = '<think>thinking...</think>\n```json\n{"action": "pose", "pose": "ready", "confidence": 0.9}\n```'
    assert extract_json_object(raw) == {
        "action": "pose",
        "pose": "ready",
        "confidence": 0.9,
    }


def test_local_llm_agent_protocol_health_intent_and_safe_fallback():
    disabled_agent = LocalLLMAgent(LocalControlConfig(llm_enabled=False))
    assert isinstance(disabled_agent, DecisionAgent)
    assert disabled_agent.health()["status"] == "disabled"
    assert disabled_agent.decide({"score": 0.9}).action == "hold"

    server, handler, base_url = _start_mock_llm(
        {
            "GET /v1/models": (200, {"data": [{"id": "qwen2.5:3b"}]}),
            "POST /v1/chat/completions": (
                200,
                {
                    "model": "qwen2.5:3b",
                    "usage": {"prompt_tokens": 40, "completion_tokens": 18},
                    "choices": [
                        {
                            "message": {
                                "content": '```json\n{"action": "grip", "confidence": 0.88, "reason": "centered"}\n```'
                            }
                        }
                    ],
                },
            ),
        }
    )
    try:
        agent = LocalLLMAgent(
            LocalControlConfig(
                llm_enabled=True,
                llm_base_url=base_url,
                llm_model="qwen2.5:3b",
                llm_max_tokens=120,
            )
        )
        health = agent.health()
        assert health["reachable"] is True
        assert "qwen2.5:3b" in health["models"]

        decision = agent.decide({"score": 0.82}, task_id="task-1")
        assert decision.action == "grip"
        assert decision.confidence == pytest.approx(0.88)
        assert decision.cost == 0.0
        assert decision.tokens_in == 40
        assert decision.tokens_out == 18
        assert handler.last_request["max_tokens"] == 120
    finally:
        server.shutdown()
        server.server_close()

    # Invalid JSON / HTTP 500 -> safe hold fallback
    bad_server, _, bad_url = _start_mock_llm(
        {"POST /v1/chat/completions": (500, {"error": "boom"})}
    )
    try:
        agent = LocalLLMAgent(LocalControlConfig(llm_enabled=True, llm_base_url=bad_url))
        fallback = agent.decide({"score": 0.99})
        assert fallback.action == "hold"
        assert fallback.confidence == 0.0
    finally:
        bad_server.shutdown()
        bad_server.server_close()


# ---------------------------------------------------------- LocalCommandRouter
def test_local_router_tier1_tier2_tier3_and_safety_gates():
    engine = RobotLabEngine(LabConfig())
    engine.set_mode(AutonomyMode.ASSISTED)
    router = LocalCommandRouter(engine, config=LocalControlConfig(llm_enabled=False))

    # Tier 1 fast commands require no LLM
    res_ready = router.dispatch("ready pose")
    assert res_ready["ok"] is True
    assert res_ready["tier"] == "tier1_fast"
    assert res_ready["intent"]["pose"] == "ready"

    res_grip = router.dispatch("open gripper")
    assert res_grip["ok"] is True
    assert res_grip["intent"]["gripper_action"] == "open"

    res_tool = router.dispatch("attach three_finger gripper")
    assert res_tool["ok"] is True
    assert res_tool["intent"]["tool"] == "three_finger"

    res_scan = router.dispatch("scan tabletop")
    assert res_scan["ok"] is True
    assert res_scan["intent"]["action"] == "perceive"

    # Tier 2 confirms tracked target; ASSISTED mode stops before motion
    res_pick = router.dispatch("pick the screwdriver", execute=True)
    assert res_pick["tier"] == "tier2_tree"
    assert res_pick["blocked_by_mode"] is True
    assert res_pick["result"]["task"]["state"] == "AWAITING_APPROVAL"

    # OBSERVE_ONLY stops before planning
    engine.set_mode(AutonomyMode.OBSERVE_ONLY)
    res_obs = router.dispatch("pick the hammer", execute=True)
    assert res_obs["blocked_by_mode"] is True
    assert res_obs["result"]["task"]["state"] == "OBJECT_SELECTED"

    # Unknown free-text with LLM disabled -> safe fallback hold
    res_unknown = router.dispatch("organize the drawer neatly by color")
    assert res_unknown["ok"] is False
    assert res_unknown["tier"] == "fallback_hold"
    assert res_unknown["intent"]["action"] == "hold"

    # Unknown free-text with mock local LLM -> Tier 3 resolves validated intent
    server, _, base_url = _start_mock_llm(
        {
            "GET /v1/models": (200, {"data": [{"id": "qwen2.5:3b"}]}),
            "POST /v1/chat/completions": (
                200,
                {
                    "model": "qwen2.5:3b",
                    "usage": {"prompt_tokens": 50, "completion_tokens": 20},
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "action": "pose",
                                        "pose": "home",
                                        "confidence": 0.91,
                                        "reason": "operator wants arm parked",
                                    }
                                )
                            }
                        }
                    ],
                },
            ),
        }
    )
    try:
        llm_cfg = LocalControlConfig(llm_enabled=True, llm_base_url=base_url)
        llm_router = LocalCommandRouter(engine, config=llm_cfg)
        res_llm = llm_router.dispatch("tuck the arm out of the way")
        assert res_llm["ok"] is True
        assert res_llm["tier"] == "tier3_llm"
        assert res_llm["intent"]["pose"] == "home"
        assert res_llm["executed"] is True
    finally:
        server.shutdown()
        server.server_close()


# ------------------------------------------------------------ API & UI wiring
def test_local_control_api_endpoints_and_ui_wiring():
    engine = RobotLabEngine(LabConfig())
    client = TestClient(create_app(demo=True, robot_lab=engine))

    status = client.get("/api/robot-lab/local/status")
    assert status.status_code == 200
    body = status.json()
    assert body["local_only"] is True
    assert "perception_gate" in body
    assert "llm" in body

    cmd = client.post(
        "/api/robot-lab/local/command",
        json={"instruction": "scan", "execute": False, "force_perceive": False},
    )
    assert cmd.status_code == 200
    assert cmd.json()["ok"] is True
    assert cmd.json()["tier"] == "tier1_fast"

    # Strict extra="forbid"
    bad = client.post(
        "/api/robot-lab/local/command",
        json={"instruction": "scan", "unexpected": True},
    )
    assert bad.status_code == 422

    cleared = client.post("/api/robot-lab/local/cache/clear")
    assert cleared.status_code == 200
    assert cleared.json()["ok"] is True

    html = client.get("/").text
    for marker in (
        'id="rl-local-form"',
        'id="rl-local-input"',
        'id="rl-local-run"',
        'id="rl-local-clear-cache"',
        'id="rl-local-llm-pill"',
        'id="rl-local-cache-pill"',
        'id="rl-local-tier-pill"',
    ):
        assert marker in html, marker

    js = (ROOT / "ui" / "static" / "app.js").read_text(encoding="utf-8")
    assert "/api/robot-lab/local/status" in js
    assert "/api/robot-lab/local/command" in js
    assert "/api/robot-lab/local/cache/clear" in js

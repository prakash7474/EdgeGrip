"""Phase 9 console tests — milestones 1 and 2.

Covers the app shell, Home checklist, Providers, Models and Decisions screens,
the demo banner, CSRF/Host/Origin rejection, read-only mode, the append-only UI
audit log, secret hygiene and the "insufficient data" states.

Everything runs offline against demo data or temporary SQLite/JSON fixtures.
Playwright screenshots are optional and skip with a reason when not installed.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import json
import socket
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
import uvicorn

from edgegrip.decisions.log import DecisionLog, DecisionRecord
from edgegrip.models.registry import ModelRegistry
from edgegrip.providers.manager import ProviderManager
from ui.console import DEMO_BANNER
from ui.data import DemoSource, LiveSource
from ui.server import BindError, create_app, validate_bind

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TOKEN = "phase9-ui-token-not-a-real-secret"
SECRET_VALUE = "sk-phase9-value-never-shown-0123456789"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_ready(host: str, port: int, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.25):
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError("console test server did not start")


@contextlib.contextmanager
def serve(app):
    host, port = "127.0.0.1", _free_port()
    server = uvicorn.Server(uvicorn.Config(
        app, host=host, port=port, log_level="warning", access_log=False,
    ))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        _wait_ready(host, port)
        yield f"http://{host}:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def _request(url: str, method: str = "GET", body: dict | None = None,
             headers: dict[str, str] | None = None) -> tuple[int, bytes, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(
        url, data=data, method=method,
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, response.read(), dict(response.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), dict(exc.headers)


def _json(url: str, method: str = "GET", body: dict | None = None,
          headers: dict[str, str] | None = None):
    code, payload, response_headers = _request(url, method, body, headers)
    return code, json.loads(payload.decode("utf-8")), response_headers


def _csrf(base_url: str) -> str:
    code, session, _ = _json(f"{base_url}/api/session")
    assert code == 200
    return session["csrf_token"]


def _write_headers(base_url: str, csrf: str) -> dict[str, str]:
    return {"X-CSRF-Token": csrf, "Origin": base_url}


def _provider_payload(provider_id: str = "office-edge") -> dict:
    return {
        "id": provider_id,
        "type": "edgegrip_http",
        "url": "http://127.0.0.1:8001/predict",
        "auth": {"type": "static_token", "secret_env": "EDGEGRIP_TEST_TOKEN"},
        "tags": ["local"],
        "priority": 10,
        "region": "office",
        "local_only_ok": True,
        "cost_weight": 1.0,
        "health_url": "",
        "timeout": 5.0,
    }


def _seed_decision_log(path: Path) -> None:
    log = DecisionLog(path)
    rows = [
        ("task-1", "tree", "grip", "success", "2026-01-01T00:00:01Z"),
        ("task-2", "tree", "release", "unknown", "2026-01-01T00:00:02Z"),
        ("task-3", "agent", "grip", "fail", "2026-01-01T00:00:03Z"),
        ("task-4", "agent", "hold", "unknown", "2026-01-01T00:00:04Z"),
    ]
    for task_id, decider, action, outcome, ts in rows:
        log.append(DecisionRecord(
            task_id=task_id, decider=decider, action=action,
            features={"score": 0.91, "area_px": 101.0},
            ts=ts, outcome=outcome, confidence=0.8,
            gate_result="pass", explanation="phase 9 fixture",
            tokens_in=10 if decider == "agent" else 0,
            tokens_out=5 if decider == "agent" else 0,
            cost=0.0001 if decider == "agent" else 0.0,
        ))


def _write_manifest(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    artifacts = {"1.0.0": b"old-version", "2.0.0": b"new-version"}
    models = []
    for version, content in artifacts.items():
        name = f"gripper-classifier-{version}.safetensors"
        (root / name).write_bytes(content)
        models.append({
            "model_id": "gripper-classifier",
            "version": version,
            "sha256": hashlib.sha256(content).hexdigest(),
            "task": "classification",
            "labels": ["bolt", "nut", "unknown"],
            "input_size": 224,
            "threshold": 0.6,
            "format": "safetensors",
            "file": name,
        })
    manifest = {
        "version": 1,
        "pins": {"gripper-classifier": "2.0.0"},
        "models": models,
        "history": {"gripper-classifier": ["1.0.0"]},
    }
    path = root / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return path


@pytest.fixture()
def demo_server():
    with serve(create_app(demo=True)) as base_url:
        yield base_url


@pytest.fixture()
def strict_server():
    with serve(create_app(demo=True, csrf_mode="always")) as base_url:
        yield base_url


# --------------------------------------------------------------------- TC9.1
def test_tc9_1_shell_has_navigation_environment_and_demo_banner(demo_server):
    code, page, _ = _request(f"{demo_server}/")
    assert code == 200
    text = page.decode("utf-8")
    assert DEMO_BANNER in text
    assert '/static/app.js' in text
    assert '<meta name="csrf-token" content="' in text
    assert not any(f'src="http' in text for _ in [0])
    for route in ("home", "providers", "fleet", "vision", "models", "robot-lab", "panda", "decisions", "tree",
                  "savings", "routing", "runs", "evidence", "alerts", "reports",
                  "settings", "help"):
        assert f'data-route="{route}"' in text
    screen_count = text.count('data-screen="')
    assert screen_count == 17  # including Fleet, Vision, Robot Lab and the Panda simulator
    assert text.count("data-env") == screen_count  # one environment label per screen
    assert text.count('data-synthetic') == screen_count  # implemented screens carry the badge

    code, session, _ = _json(f"{demo_server}/api/session")
    assert code == 200
    assert session["demo"] is True
    assert session["synthetic"] is True
    assert session["banner"] == DEMO_BANNER
    assert session["environment"]["label"] == "demo"
    assert session["read_only"] is False
    assert len(session["csrf_token"]) >= 20
    assert session["auth_required"] is False

    code, health, _ = _json(f"{demo_server}/healthz")
    assert code == 200 and health["read_only"] is False


# --------------------------------------------------------------------- TC9.2
def test_tc9_2_home_checklist_is_driven_by_real_state(demo_server):
    code, home, _ = _json(f"{demo_server}/api/home")
    assert code == 200
    assert home["synthetic"] is True and home["banner"] == DEMO_BANNER
    checklist = home["checklist"]
    assert [check["id"] for check in checklist["checks"]] == [
        "broker", "provider", "model", "test_run", "results",
    ]
    for check in checklist["checks"]:
        assert {"label", "ok", "detail", "source", "next_step", "fix"} <= set(check)
        assert check["source"] and check["next_step"]
    by_id = {check["id"]: check for check in checklist["checks"]}
    assert by_id["broker"]["ok"] is True
    assert by_id["provider"]["ok"] is True
    assert by_id["model"]["ok"] is True
    assert by_id["results"]["ok"] is True
    assert checklist["passed"] == 4

    status = home["status"]
    assert status["providers"] and status["latency"]["p50"] is not None
    assert status["latency"]["source"]
    assert status["counts"]["outbox_depth"] >= 0

    code, started, _ = _json(
        f"{demo_server}/api/run/start", "POST",
        {"source": "images", "fps": 2, "deadline_ms": 8000, "duration": 10,
         "endpoints": [], "camera": 0},
    )
    assert code == 200 and started["status"] == "running"
    code, home_after, _ = _json(f"{demo_server}/api/home")
    assert code == 200
    assert {check["id"]: check for check in home_after["checklist"]["checks"]}["test_run"]["ok"] is True
    assert home_after["checklist"]["complete"] is True


# --------------------------------------------------------------------- TC9.3
def test_tc9_3_providers_screen_contract_and_confirmed_delete(demo_server):
    code, payload, _ = _json(f"{demo_server}/api/providers")
    assert code == 200
    assert payload["demo"] is True
    ids = {item["id"] for item in payload["providers"]}
    assert {"mock-a", "mock-b", "cloud-c"} <= ids
    required = {"id", "type", "url", "tags", "auth", "auth_status", "model_version"}
    for provider in payload["providers"]:
        assert required <= set(provider)
        if provider["auth"]["type"] == "static_token":
            assert provider["auth"]["secret_env"].isupper()
        assert provider["auth_status"]["configured"] is True

    body = _provider_payload("new-edge")
    code, added, _ = _json(f"{demo_server}/api/providers", "POST", body)
    assert code == 200 and added["id"] == "new-edge"
    code, test_result, _ = _json(f"{demo_server}/api/providers/new-edge/test", "POST", {})
    assert code == 200 and test_result["demo"] is True and test_result["ok"] is True

    csrf = _csrf(demo_server)
    browser_headers = {"X-CSRF-Token": csrf, "Origin": demo_server}
    code, _, _ = _json(
        f"{demo_server}/api/providers/new-edge", "DELETE", headers=browser_headers
    )
    assert code == 400  # a browser must confirm
    code, removed, _ = _json(
        f"{demo_server}/api/providers/new-edge?confirm=true", "DELETE",
        headers=browser_headers,
    )
    assert code == 200 and removed["removed"] == "new-edge"


# --------------------------------------------------------------------- TC9.4
def test_tc9_4_provider_writes_use_manager_and_are_audited(tmp_path):
    manager = ProviderManager(
        config_path=tmp_path / "providers.yaml",
        environ={"EDGEGRIP_TEST_TOKEN": SECRET_VALUE},
        health_check=False,
    )
    audit = tmp_path / "ui_audit.jsonl"
    app = create_app(
        demo=False, source=DemoSource(), provider_manager=manager,
        project_root=tmp_path, audit_path=audit,
    )
    with serve(app) as base_url:
        body = _provider_payload("tmp-edge")
        code, added, _ = _json(f"{base_url}/api/providers", "POST", body)
        assert code == 200
        # The injected manager checks its explicit environ mapping; auth_status
        # comes from the adapter, which reads the process environment.
        assert added["auth"]["configured"] is True
        updated = {**body, "region": "floor-2", "priority": 5}
        code, saved, _ = _json(f"{base_url}/api/providers/tmp-edge", "PUT", updated)
        assert code == 200 and saved["region"] == "floor-2"
        code, _, _ = _json(f"{base_url}/api/providers/tmp-edge?confirm=true", "DELETE")
        assert code == 200

    saved_yaml = (tmp_path / "providers.yaml").read_text(encoding="utf-8")
    assert "tmp-edge" not in saved_yaml  # removed, and the secret env name only
    assert SECRET_VALUE not in saved_yaml

    lines = [json.loads(line) for line in audit.read_text(encoding="utf-8").splitlines()]
    actions = [entry["action"] for entry in lines]
    assert any(action.startswith("POST /api/providers") for action in actions)
    assert any(action.startswith("PUT /api/providers/tmp-edge") for action in actions)
    assert any(action.startswith("DELETE /api/providers/tmp-edge") for action in actions)
    assert all({"ts", "action", "target", "result"} <= set(entry) for entry in lines)
    assert SECRET_VALUE not in audit.read_text(encoding="utf-8")


# --------------------------------------------------------------------- TC9.5
def test_tc9_5_csrf_origin_and_host_are_enforced(strict_server):
    csrf = _csrf(strict_server)
    run_body = {"source": "images", "fps": 2, "deadline_ms": 8000,
                "duration": 10, "endpoints": [], "camera": 0}

    code, _, _ = _json(f"{strict_server}/api/run/start", "POST", run_body)
    assert code == 403  # no CSRF token
    code, _, _ = _json(
        f"{strict_server}/api/run/start", "POST", run_body,
        headers={"X-CSRF-Token": "wrong", "Origin": strict_server},
    )
    assert code == 403
    code, _, _ = _json(
        f"{strict_server}/api/run/start", "POST", run_body,
        headers={"X-CSRF-Token": csrf, "Origin": "http://evil.example"},
    )
    assert code == 403
    code, _, _ = _json(
        f"{strict_server}/api/run/start", "POST", run_body,
        headers={"X-CSRF-Token": csrf, "Host": "evil.example"},
    )
    assert code == 400
    code, _, _ = _json(
        f"{strict_server}/api/providers/mock-a?confirm=true", "DELETE",
    )
    assert code == 403  # every unsafe method needs the token, not just POST
    code, _, _ = _json(
        f"{strict_server}/api/providers/mock-a", "PUT", _provider_payload("mock-a"),
        headers={"X-CSRF-Token": csrf, "Origin": "http://evil.example"},
    )
    assert code == 403

    code, started, _ = _json(
        f"{strict_server}/api/run/start", "POST", run_body,
        headers=_write_headers(strict_server, csrf),
    )
    assert code == 200 and started["status"] == "running"
    code, stopped, _ = _json(
        f"{strict_server}/api/run/stop", "POST", {},
        headers=_write_headers(strict_server, csrf),
    )
    assert code == 200 and stopped["status"] == "idle"


def test_tc9_5b_browser_origin_requires_csrf_but_plain_local_clients_still_work():
    with serve(create_app(demo=True)) as base_url:
        body = {"source": "images", "fps": 2, "deadline_ms": 8000,
                "duration": 5, "endpoints": [], "camera": 0}
        code, _, _ = _json(
            f"{base_url}/api/run/start", "POST", body,
            headers={"Origin": base_url},
        )
        assert code == 403
        code, started, _ = _json(f"{base_url}/api/run/start", "POST", body)
        assert code == 200 and started["status"] == "running"
        csrf = _csrf(base_url)
        code, _, _ = _json(
            f"{base_url}/api/run/stop", "POST", {},
            headers={"X-CSRF-Token": csrf, "Origin": base_url},
        )
        assert code == 200


# --------------------------------------------------------------------- TC9.6
def test_tc9_6_read_only_blocks_writes_and_audits_the_refusal(tmp_path):
    audit = tmp_path / "audit.jsonl"
    app = create_app(demo=True, read_only=True, audit_path=audit)
    with serve(app) as base_url:
        code, session, _ = _json(f"{base_url}/api/session")
        assert code == 200 and session["read_only"] is True
        code, _, _ = _json(
            f"{base_url}/api/providers", "POST", _provider_payload("blocked-edge")
        )
        assert code == 403
        payload = json.loads(_request(
            f"{base_url}/api/providers", "POST", _provider_payload("blocked-edge")
        )[1])
        assert payload["read_only"] is True
        code, _, _ = _json(f"{base_url}/api/run/start", "POST", {
            "source": "images", "fps": 2, "deadline_ms": 8000,
            "duration": 10, "endpoints": [], "camera": 0,
        })
        assert code == 403
        code, home, _ = _json(f"{base_url}/api/home")
        assert code == 200

    lines = [json.loads(line) for line in audit.read_text(encoding="utf-8").splitlines()]
    assert any(entry["result"] == "blocked:read_only" for entry in lines)


# --------------------------------------------------------------------- TC9.7
def test_tc9_7_models_show_hashes_and_rollback_needs_confirmation(tmp_path):
    manifest = _write_manifest(tmp_path / "models")
    manager = ProviderManager(
        config_path=tmp_path / "providers.yaml", environ={}, health_check=False,
    )
    audit = tmp_path / "audit.jsonl"
    app = create_app(
        demo=False, source=DemoSource(), provider_manager=manager,
        project_root=tmp_path, manifest_path=manifest, audit_path=audit,
    )
    with serve(app) as base_url:
        code, models, _ = _json(f"{base_url}/api/models")
        assert code == 200 and models["available"] is True
        assert models["pinned_count"] == 1
        model = models["models"][0]
        assert model["model_id"] == "gripper-classifier"
        assert model["pinned_version"] == "2.0.0"
        assert model["rollback_to"] == "1.0.0"
        pinned = [item for item in model["versions"] if item["pinned"]][0]
        assert pinned["hash_status"] == "verified"

        code, _, _ = _json(f"{base_url}/api/models/gripper-classifier/rollback",
                          "POST", {"confirm": False})
        assert code == 400
        code, result, _ = _json(
            f"{base_url}/api/models/gripper-classifier/rollback",
            "POST", {"confirm": True},
        )
        assert code == 200 and result["version"] == "1.0.0"

        code, models_after, _ = _json(f"{base_url}/api/models")
        assert models_after["models"][0]["pinned_version"] == "1.0.0"

    registry = ModelRegistry.load(manifest)
    assert registry.pins["gripper-classifier"] == "1.0.0"
    assert "HTTP 200" in audit.read_text(encoding="utf-8")


# --------------------------------------------------------------------- TC9.8
def test_tc9_8_decisions_support_filters_and_detail_fields(tmp_path):
    db = tmp_path / "decisions.db"
    _seed_decision_log(db)
    app = create_app(
        demo=False, source=DemoSource(), project_root=tmp_path,
        decision_log_path=db, audit_path=tmp_path / "audit.jsonl",
    )
    with serve(app) as base_url:
        code, payload, _ = _json(f"{base_url}/api/decisions")
        assert code == 200 and payload["insufficient_data"] is False
        assert payload["total"] == 4 and payload["labeled"] == 2
        assert payload["progress"] == 0.5
        assert payload["outcome_counts"]["unknown"] == 2
        assert payload["provider_note"]
        first = payload["rows"][0]
        for field in ("task_id", "decider", "action", "features", "explanation",
                      "tokens_in", "tokens_out", "cost", "gate_result", "outcome"):
            assert field in first
        assert payload["rows"][0]["ts"] > payload["rows"][-1]["ts"]

        code, tree, _ = _json(f"{base_url}/api/decisions?decider=tree")
        assert code == 200 and tree["total"] == 2
        code, failed, _ = _json(f"{base_url}/api/decisions?outcome=fail")
        assert failed["total"] == 1 and failed["rows"][0]["task_id"] == "task-3"
        code, searched, _ = _json(f"{base_url}/api/decisions?q=task-2")
        assert searched["total"] == 1 and searched["rows"][0]["task_id"] == "task-2"
        code, action, _ = _json(f"{base_url}/api/decisions?action=grip")
        assert action["total"] == 2
        code, ranged, _ = _json(
            f"{base_url}/api/decisions?since=2026-01-01T00:00:02Z"
            f"&until=2026-01-01T00:00:03Z"
        )
        assert ranged["total"] == 2

        code, _, _ = _json(f"{base_url}/api/decisions?decider=unknown")
        assert code == 400
        code, _, _ = _json(f"{base_url}/api/decisions?since=not-a-date")
        assert code == 400
        code, _, _ = _json(f"{base_url}/api/decisions?limit=0")
        assert code == 422


# --------------------------------------------------------------------- TC9.9
def test_tc9_9_outcome_labeling_writes_through_decision_log(tmp_path):
    db = tmp_path / "decisions.db"
    _seed_decision_log(db)
    audit = tmp_path / "audit.jsonl"
    app = create_app(
        demo=False, source=DemoSource(), project_root=tmp_path,
        decision_log_path=db, audit_path=audit, csrf_mode="always",
    )
    with serve(app) as base_url:
        csrf = _csrf(base_url)
        headers = {"X-CSRF-Token": csrf, "Origin": base_url, "Content-Type": "application/json"}
        code, result, _ = _json(
            f"{base_url}/api/decisions/task-2/outcome", "POST",
            {"outcome": "success"}, headers=headers,
        )
        assert code == 200 and result["rows_updated"] == 1
        code, _, _ = _json(
            f"{base_url}/api/decisions/task-2/outcome", "POST",
            {"outcome": "not-an-outcome"}, headers=headers,
        )
        assert code == 422
        code, _, _ = _json(
            f"{base_url}/api/decisions/missing-task/outcome", "POST",
            {"outcome": "fail"}, headers=headers,
        )
        assert code == 404
        code, _, _ = _json(
            f"{base_url}/api/decisions/bad%20task/outcome", "POST",
            {"outcome": "fail"}, headers=headers,
        )
        assert code == 400

    assert DecisionLog(db).rows(where="task_id=?", params=("task-2",))[0]["outcome"] == "success"
    lines = [json.loads(line) for line in audit.read_text(encoding="utf-8").splitlines()]
    assert any("task-2/outcome" in entry["action"] for entry in lines)


# -------------------------------------------------------------------- TC9.10
def test_tc9_10_missing_artifacts_report_insufficient_data(tmp_path):
    source = LiveSource(project_root=tmp_path)
    manager = ProviderManager(
        config_path=tmp_path / "providers.yaml", environ={}, health_check=False,
    )
    app = create_app(
        demo=False, project_root=tmp_path, source=source,
        provider_manager=manager,
        manifest_path=tmp_path / "models" / "manifest.json",
        decision_log_path=tmp_path / "decisions.db",
        audit_path=tmp_path / "audit.jsonl",
    )
    with serve(app) as base_url:
        code, models, _ = _json(f"{base_url}/api/models")
        assert code == 200
        assert models["insufficient_data"] is True
        assert models["pinned_count"] is None and models["models"] == []
        assert models["next_step"]
        code, decisions, _ = _json(f"{base_url}/api/decisions")
        assert decisions["insufficient_data"] is True
        assert decisions["total"] is None
        assert decisions["outcome_counts"] is None and decisions["rows"] == []
        assert decisions["reason"] and decisions["next_step"]
        code, home, _ = _json(f"{base_url}/api/home")
        checks = {check["id"]: check for check in home["checklist"]["checks"]}
        assert checks["model"]["ok"] is False
        assert "insufficient" not in checks["model"]["detail"].lower()
        assert checks["test_run"]["ok"] is False


# -------------------------------------------------------------------- TC9.11
def test_tc9_11_demo_banner_and_synthetic_badge_are_always_present(demo_server):
    code, page, _ = _request(f"{demo_server}/")
    assert code == 200 and DEMO_BANNER.encode() in page
    for path in ("/api/session", "/api/home", "/api/models", "/api/decisions"):
        code, payload, _ = _json(f"{demo_server}{path}")
        assert code == 200
        assert payload["synthetic"] is True
        if path != "/api/session":
            assert "synthetic" in json.dumps(payload)
    code, models, _ = _json(f"{demo_server}/api/models")
    assert models["source"].startswith("demo fixture")
    code, decisions, _ = _json(f"{demo_server}/api/decisions")
    assert decisions["source"].startswith("demo fixture")
    assert decisions["total"] == 36


# -------------------------------------------------------------------- TC9.12
def test_tc9_12_secrets_never_appear_in_responses_logs_or_audit(tmp_path, caplog):
    manager = ProviderManager(
        config_path=tmp_path / "providers.yaml",
        environ={"EDGEGRIP_TEST_TOKEN": SECRET_VALUE},
        health_check=False,
    )
    created = manager.add(_provider_payload("secret-edge"))
    audit = tmp_path / "audit.jsonl"
    app = create_app(
        demo=False, source=DemoSource(), provider_manager=manager,
        project_root=tmp_path, manifest_path=tmp_path / "models" / "manifest.json",
        decision_log_path=tmp_path / "decisions.db", audit_path=audit,
    )
    with serve(app) as base_url:
        payloads = []
        for path in ("/api/session", "/api/providers", "/api/home", "/api/models",
                     "/api/decisions", "/api/state", "/api/latency", "/api/events",
                     "/api/actuation", "/healthz"):
            code, payload, _ = _json(f"{base_url}{path}")
            assert code == 200
            payloads.append(json.dumps(payload))
        code, page, _ = _request(f"{base_url}/")
        payloads.append(page.decode("utf-8"))
        assert all(SECRET_VALUE not in payload for payload in payloads)
        assert created["auth"]["configured"] is True

        inline = _provider_payload("inline-edge")
        inline["auth"]["secret_env"] = "sk-not-an-env-name"
        code, error, _ = _json(
            f"{base_url}/api/providers", "POST", inline,
        )
        assert code == 400
        assert SECRET_VALUE not in json.dumps(error)
        assert "sk-not-an-env-name" not in json.dumps(error)
        code, error, _ = _json(
            f"{base_url}/api/providers", "POST",
            {**inline, "id": "key-edge", "api_key": "sk-inline-secret"},
        )
        assert code in {400, 422}  # unknown field refused before it is stored
        assert "sk-inline-secret" not in json.dumps(error)

    assert SECRET_VALUE not in caplog.text
    if audit.is_file():
        assert SECRET_VALUE not in audit.read_text(encoding="utf-8")


# -------------------------------------------------------------------- TC9.13
@pytest.mark.skipif(
    importlib.util.find_spec("playwright") is None,
    reason="playwright not installed; no console screenshot was taken",
)
def test_tc9_13_optional_playwright_console_screenshot(tmp_path):
    from playwright.sync_api import sync_playwright

    with serve(create_app(demo=True)) as base_url:
        with sync_playwright() as playwright:
            try:
                browser = playwright.chromium.launch()
            except Exception as exc:  # pragma: no cover - browser binary missing
                pytest.skip(f"playwright browser unavailable: {exc.__class__.__name__}")
            page = browser.new_page(viewport={"width": 1440, "height": 1100})
            page.goto(base_url, wait_until="domcontentloaded")
            page.wait_for_selector("#checklist .check", timeout=15000)
            page.screenshot(path=str(tmp_path / "console-demo.png"), full_page=True)
            assert DEMO_BANNER in page.locator("#demo-banner").inner_text()
            assert page.locator("#checklist .check").count() == 5
            browser.close()
        assert (tmp_path / "console-demo.png").stat().st_size > 10_000

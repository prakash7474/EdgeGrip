"""TC10.9–TC10.13, TC10.16 — fleet API, security gate, audit and confirmations."""

from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from ui.server import create_app


def _client(manager, tmp_path, *, read_only=False):
    app = create_app(
        demo=True,
        fleet=manager,
        csrf_mode="always",
        read_only=read_only,
        audit_path=tmp_path / "api_audit.jsonl",
    )
    client = TestClient(app, base_url="http://127.0.0.1")
    csrf = app.state.security.csrf_token
    client.headers.update({"X-CSRF-Token": csrf, "Origin": "http://127.0.0.1"})
    return client


def _machine_payload(**overrides):
    data = {
        "name": "api-vm", "host": "198.51.100.9", "port": 22,
        "user": "edgegrip", "key_path": "", "tag": "azure",
        "region": "westeurope", "notes": "restricted",
    }
    data.update(overrides)
    return data


def test_tc10_9_read_only_blocks_fleet_writes_and_audits(manager, tmp_path):
    client = _client(manager, tmp_path, read_only=True)
    response = client.post("/api/fleet/machines", json=_machine_payload())
    assert response.status_code == 403
    assert "read-only" in response.json()["detail"].lower()

    audit = (tmp_path / "api_audit.jsonl").read_text(encoding="utf-8")
    assert "POST /api/fleet/machines" in audit
    assert "blocked:read_only" in audit
    assert manager.machines().__len__() == 1  # only the local entry


def test_tc10_10_csrf_origin_and_host_checks_cover_fleet(manager, tmp_path):
    client = _client(manager, tmp_path)
    missing = client.post("/api/fleet/machines", json=_machine_payload(),
                          headers={"X-CSRF-Token": ""})
    assert missing.status_code == 403

    bad_origin = client.post("/api/fleet/machines", json=_machine_payload(),
                             headers={"Origin": "http://evil.example"})
    assert bad_origin.status_code == 403

    bad_host = client.get("/api/fleet/machines", headers={"Host": "evil.example"})
    assert bad_host.status_code == 400


def test_tc10_11_fingerprint_confirmation_flow(manager, tmp_path, transport):
    client = _client(manager, tmp_path)
    created = client.post("/api/fleet/machines", json=_machine_payload())
    assert created.status_code == 200
    machine_id = created.json()["id"]

    scan = client.post(f"/api/fleet/machines/{machine_id}/scan")
    assert scan.status_code == 200
    assert scan.json()["requires_confirmation"] is True
    fingerprint = scan.json()["fingerprint"]

    blocked = client.post(f"/api/fleet/machines/{machine_id}/test", json={})
    assert blocked.status_code == 409
    assert "fingerprint" in blocked.text.lower()

    confirmed = client.post(f"/api/fleet/machines/{machine_id}/test",
                            json={"fingerprint": fingerprint, "trust": True})
    assert confirmed.status_code == 200
    assert confirmed.json()["ok"] is True
    assert transport.known is True

    again = client.post(f"/api/fleet/machines/{machine_id}/test", json={})
    assert again.status_code == 200


def test_tc10_13_crud_deploy_jobs_evidence_and_no_token_leak(manager, tmp_path, transport, checks):
    client = _client(manager, tmp_path)
    created = client.post("/api/fleet/machines", json=_machine_payload())
    assert created.status_code == 200
    machine = created.json()
    machine_id = machine["id"]
    assert machine["tag"] == "azure"

    update = client.put(f"/api/fleet/machines/{machine_id}",
                        json=_machine_payload(name="renamed", notes="edited"))
    assert update.status_code == 200
    assert update.json()["name"] == "renamed"

    assert client.delete(f"/api/fleet/machines/{machine_id}").status_code == 400
    assert client.delete(f"/api/fleet/machines/{machine_id}?confirm=true").status_code == 200

    second = client.post("/api/fleet/machines", json=_machine_payload(name="deploy-vm"))
    machine_id = second.json()["id"]
    no_confirm = client.post(f"/api/fleet/machines/{machine_id}/deploy", json={
        "image": manager.config.image_digest, "container": "edgegrip-inference",
        "port": 8123, "gpu": False, "model_id": "m", "confirm": False,
    })
    assert no_confirm.status_code == 400

    started = client.post(f"/api/fleet/machines/{machine_id}/deploy", json={
        "image": manager.config.image_digest, "container": "edgegrip-inference",
        "port": 8123, "gpu": False, "model_id": "m", "confirm": True,
    })
    assert started.status_code == 200
    job_id = started.json()["job"]["job_id"]

    deadline = time.time() + 10
    job = None
    while time.time() < deadline:
        job = client.get(f"/api/fleet/jobs/{job_id}").json()["job"]
        if job["status"] != "running":
            break
        time.sleep(0.05)
    assert job and job["status"] == "completed"
    assert job["verified"] is True

    status = client.get("/api/fleet/status").json()
    evidence = client.get("/api/fleet/evidence").json()
    assert evidence["deploys"][0]["verified"] is True
    assert "No price" in status["price_note"]
    assert status["machines"]
    token_file = manager.config.tokens_dir / f"{machine_id}.env"
    token = next(line.split("=", 1)[1] for line in token_file.read_text().splitlines()
                 if line.startswith("API_TOKEN="))
    for payload in (status, evidence, job, client.get("/api/fleet/machines").json()):
        text = json.dumps(payload)
        assert token not in text
        assert "API_TOKEN=" not in text


def test_tc10_16_prepare_vm_script_is_reviewed_not_executed(manager, machine, transport):
    result = manager.prepare_vm(machine["id"])
    assert result["runs_automatically"] is False
    assert "apt-get install -y docker.io" in result["script"]
    assert "usermod -aG docker" in result["script"]
    assert transport.commands == []

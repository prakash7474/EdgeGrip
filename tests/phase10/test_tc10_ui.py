"""TC10.12 — the Fleet screen is part of the existing console shell."""

from __future__ import annotations

from fastapi.testclient import TestClient

from ui.server import create_app


def test_tc10_12_fleet_screen_renders_in_the_console_shell(manager, tmp_path):
    app = create_app(demo=True, fleet=manager, audit_path=tmp_path / "audit.jsonl")
    client = TestClient(app, base_url="http://127.0.0.1")
    text = client.get("/").text

    assert 'data-route="fleet"' in text
    assert 'data-screen="fleet"' in text
    assert "SSH machines" in text
    assert "Prepare VM script" in text
    assert text.count('data-screen="') == 17
    assert text.count("data-env") == 17
    assert text.count("data-synthetic") == 17
    assert 'src="http' not in text

    script = client.get("/static/app.js").text
    assert "/api/fleet/status" in script
    assert "/api/fleet/machines/" in script
    assert "fleetScan" in script

    css = client.get("/static/app.css").text
    assert ".fleet-grid" in css
    assert ".runbook-steps" in css


def test_tc10_12_fleet_assets_are_same_origin(manager, tmp_path):
    app = create_app(demo=True, fleet=manager, audit_path=tmp_path / "audit.jsonl")
    client = TestClient(app, base_url="http://127.0.0.1")
    page = client.get("/").text
    assert "fonts.googleapis" not in page
    assert "cdn." not in page
    assert "https://" not in page.split("<script", 1)[-1].split(">", 1)[0]

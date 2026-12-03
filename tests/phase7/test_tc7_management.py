"""TC7.8 — provider management API, UI screen and secret hygiene."""

from __future__ import annotations

import json
import urllib.error
import urllib.request

import pytest

from edgegrip.providers.manager import ProviderManager
from tests.phase7.helpers import serve_app, serve_fake_provider
from ui.server import create_app

TOKEN_ENV = "PHASE7_MANAGED_TOKEN"
SECRET = "phase7-managed-secret-never-display"


def _payload(url: str, **overrides):
    data = {
        "id": "office",
        "type": "edgegrip_http",
        "url": url,
        "auth": {"type": "static_token", "secret_env": TOKEN_ENV},
        "tags": ["local"],
        "priority": 3,
        "region": "office",
        "local_only_ok": True,
        "cost_weight": 1.0,
        "health_url": "",
        "timeout": 5.0,
    }
    data.update(overrides)
    return data


def _request(url, method="GET", body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(
        url, data=data, method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_tc7_8_manager_add_update_remove_and_never_writes_the_secret(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv(TOKEN_ENV, SECRET)
    caplog.set_level("DEBUG")
    path = tmp_path / "providers.yaml"
    manager = ProviderManager(config_path=path)

    added = manager.add(_payload("http://127.0.0.1:9/predict"))
    assert added["id"] == "office"
    assert added["auth"]["configured"] is True
    listing = manager.list()
    assert listing["providers"][0]["auth_status"]["configured"] is True

    assert SECRET not in path.read_text(encoding="utf-8")
    assert SECRET not in json.dumps(listing)
    assert SECRET not in caplog.text

    updated = manager.update("office", {"priority": 42})
    assert updated["priority"] == 42
    assert manager.get("office").priority == 42

    removed = manager.remove("office")
    assert removed["ok"] is True
    assert manager.registry.providers == []


def test_tc7_8_management_api_and_test_connection(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv(TOKEN_ENV, SECRET)
    caplog.set_level("DEBUG")
    manager = ProviderManager(config_path=tmp_path / "providers.yaml")
    app = create_app(demo=True, provider_manager=manager)

    with serve_fake_provider() as server, serve_app(app) as base:
        server.state.required_header = ("X-API-Token", SECRET)

        code, listing = _request(f"{base}/api/providers")
        assert code == 200
        assert listing["providers"] == []

        code, added = _request(
            f"{base}/api/providers", "POST",
            _payload(server.predict_url),
        )
        assert code == 200, added
        assert added["auth"]["secret_env"] == TOKEN_ENV
        assert SECRET not in json.dumps(added)

        code, result = _request(f"{base}/api/providers/office/test", "POST", {})
        assert code == 200
        assert result["ok"] is True
        assert SECRET not in json.dumps(result)

        code, health = _request(f"{base}/api/providers/office/health")
        assert code == 200
        assert health["healthy"] is True

        code, refreshed = _request(f"{base}/api/providers/office/refresh", "POST", {})
        assert code == 200
        assert refreshed["ok"] is True

        code, updated = _request(
            f"{base}/api/providers/office", "PUT",
            _payload(server.predict_url, priority=9),
        )
        assert code == 200 and updated["priority"] == 9

        bad = _payload(server.predict_url, auth={
            "type": "static_token",
            "secret_env": TOKEN_ENV,
            "token": "inline-secret",
        })
        code, rejected = _request(f"{base}/api/providers", "POST", bad)
        assert code == 400
        assert "inline secret" in rejected["detail"]

        code, removed = _request(f"{base}/api/providers/office", "DELETE")
        assert code == 200 and removed["ok"] is True

        assert SECRET not in caplog.text
        assert SECRET not in (tmp_path / "providers.yaml").read_text(encoding="utf-8")


def test_tc7_8_page_has_the_providers_management_screen():
    from pathlib import Path

    html = (Path(__file__).resolve().parents[2] / "ui" / "static" / "index.html").read_text(
        encoding="utf-8"
    )
    assert "Provider registry" in html
    assert "provider-secret-env" in html
    assert "Test connection" in html
    assert "Refresh credentials" in html
    assert "cloud" in html and "local" in html

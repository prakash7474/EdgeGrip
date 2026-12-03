"""TC7.4 — adapters carry task_id in the body and reject a bad echo."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from edgegrip.providers.adapters import EdgeGripHTTPAdapter, build_adapter
from edgegrip.providers.auth import GoogleServiceAccount, SigV4
from edgegrip.providers.registry import registry_from_mapping
from tests.phase7.helpers import serve_fake_provider

TOKEN_ENV = "PHASE7_ADAPTER_TOKEN"
SECRET = "phase7-adapter-secret"

AZURE_KEY_ENV = "PHASE7_AZURE_KEY"


def _config(provider_type: str, url: str, auth: dict, **overrides):
    data = {
        "id": f"{provider_type}-test",
        "type": provider_type,
        "url": url,
        "auth": auth,
        "tags": ["cloud"],
        "priority": 10,
        "region": "us-east-1",
        "local_only_ok": False,
    }
    data.update(overrides)
    return registry_from_mapping({"providers": [data]}).providers[0]


def test_tc7_4_edgegrip_adapter_checks_response_task_id(monkeypatch, caplog):
    monkeypatch.setenv(TOKEN_ENV, SECRET)
    with serve_fake_provider() as server:
        server.state.required_header = ("X-API-Token", SECRET)
        config = _config(
            "edgegrip_http", server.predict_url,
            {"type": "static_token", "secret_env": TOKEN_ENV},
            tags=["local"], local_only_ok=True,
        )
        adapter = EdgeGripHTTPAdapter(config)
        assert isinstance(adapter, EdgeGripHTTPAdapter)

        good = adapter.predict(b"\xff\xd8fake-jpeg", {"task_id": "task-ok"})
        assert good.ok and good.label == "bolt" and good.task_id == "task-ok"
        posts = server.requests("POST")
        assert posts[0]["headers"]["X-API-Token"] == SECRET
        assert posts[0]["headers"]["X-Task-Id"] == "task-ok"

        server.state.task_id_override = "someone-else"
        mismatch = adapter.predict(b"\xff\xd8fake-jpeg", {"task_id": "task-ok"})
        assert not mismatch.ok
        assert mismatch.error == "task_id_mismatch"

        server.state.task_id_override = None
        server.state.echo_task_id = False
        missing = adapter.predict(b"\xff\xd8fake-jpeg", {"task_id": "task-ok"})
        assert not missing.ok
        assert missing.error == "task_id_missing"

        assert SECRET not in caplog.text


def test_tc7_4_azureml_adapter_puts_task_id_in_body(monkeypatch):
    monkeypatch.setenv(AZURE_KEY_ENV, SECRET)
    with serve_fake_provider() as server:
        server.state.required_header = ("Authorization", f"Bearer {SECRET}")
        config = _config(
            "azureml", server.predict_url,
            {"type": "azure_key", "secret_env": AZURE_KEY_ENV},
        )
        adapter = build_adapter(config)

        result = adapter.predict(b"\xff\xd8fake-jpeg", {"task_id": "azure-1"})
        assert result.ok and result.task_id == "azure-1"
        recorded = server.requests("POST")[0]
        body = json.loads(recorded["body"].decode("utf-8"))
        assert body["task_id"] == "azure-1"
        assert body["image"]

        server.state.task_id_override = "wrong-task"
        mismatch = adapter.predict(b"\xff\xd8fake-jpeg", {"task_id": "azure-2"})
        assert mismatch.error == "task_id_mismatch"

        server.state.task_id_override = None
        server.state.echo_task_id = False
        missing = adapter.predict(b"\xff\xd8fake-jpeg", {"task_id": "azure-3"})
        assert missing.error == "task_id_missing"


def test_tc7_4_vertex_adapter_uses_instances_and_verifies_echo():
    class FakeGoogle:
        valid = True
        token = "google-test-token"
        expiry = None

    with serve_fake_provider() as server:
        server.state.required_header = ("Authorization", "Bearer google-test-token")
        config = _config(
            "vertex", server.predict_url + ":predict",
            {"type": "google_service_account", "secret_env": ""},
            region="us-central1",
        )
        adapter = build_adapter(
            config, auth=GoogleServiceAccount(credentials=FakeGoogle())
        )
        result = adapter.predict(b"\xff\xd8fake-jpeg", {"task_id": "vertex-1"})
        assert result.ok
        body = json.loads(server.requests("POST")[0]["body"].decode("utf-8"))
        assert body["instances"][0]["task_id"] == "vertex-1"


def test_tc7_4_sagemaker_adapter_signs_each_request():
    pytest.importorskip("botocore", reason="botocore is an optional provider extra")
    credentials = SimpleNamespace(
        access_key="AKIDEXAMPLE",
        secret_key="wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY",
        token=None,
    )
    with serve_fake_provider() as server:
        server.state.required_prefix = ("Authorization", "AWS4-HMAC-SHA256")
        config = _config(
            "sagemaker", server.predict_url,
            {"type": "sigv4", "secret_env": ""},
        )
        adapter = build_adapter(
            config, auth=SigV4(region="us-east-1", credentials=credentials)
        )
        first = adapter.predict(b"\xff\xd8fake-jpeg", {"task_id": "aws-1"})
        second = adapter.predict(b"\xff\xd8fake-jpeg", {"task_id": "aws-2"})
        assert first.ok and second.ok
        posts = server.requests("POST")
        auth_headers = [post["headers"]["Authorization"] for post in posts]
        assert auth_headers[0].startswith("AWS4-HMAC-SHA256")
        assert auth_headers[0] != auth_headers[1]

"""TC7.2 / TC7.3 — auth headers and per-request SigV4 signing."""

from __future__ import annotations

import importlib.util
from types import SimpleNamespace

import pytest

from edgegrip.providers.auth import (
    AuthError,
    AzureEntra,
    AzureKey,
    Bearer,
    GoogleServiceAccount,
    SigV4,
    StaticToken,
)

TOKEN_ENV = "PHASE7_AUTH_TOKEN"
SECRET = "phase7-fake-token-value"


def test_tc7_2_auth_strategies_produce_expected_headers(monkeypatch):
    monkeypatch.setenv(TOKEN_ENV, SECRET)

    assert StaticToken(TOKEN_ENV).headers("POST", "http://x") == {
        "X-API-Token": SECRET
    }
    assert StaticToken(TOKEN_ENV, header="api-key", scheme="").headers(
        "POST", "http://x"
    ) == {"api-key": SECRET}
    assert Bearer(TOKEN_ENV).headers("POST", "http://x") == {
        "Authorization": f"Bearer {SECRET}"
    }
    assert AzureKey(TOKEN_ENV).headers("POST", "http://x") == {
        "Authorization": f"Bearer {SECRET}"
    }

    class FakeEntra:
        def get_token(self, scope):
            assert scope == "https://ml.azure.com/.default"
            return SimpleNamespace(token="entra-token", expires_on=1234567890)

    assert AzureEntra(credential=FakeEntra()).headers("POST", "http://x") == {
        "Authorization": "Bearer entra-token"
    }

    class FakeGoogle:
        valid = True
        token = "google-token"
        expiry = None

        def refresh(self, _request):  # pragma: no cover - token is already valid
            raise AssertionError("valid credentials must not be refreshed")

    assert GoogleServiceAccount(credentials=FakeGoogle()).headers(
        "POST", "http://x"
    ) == {"Authorization": "Bearer google-token"}


def test_tc7_2_bearer_refresh_rereads_rotated_env(monkeypatch):
    monkeypatch.setenv(TOKEN_ENV, "first-token")
    strategy = Bearer(TOKEN_ENV)
    assert strategy.headers("POST", "http://x")["Authorization"] == "Bearer first-token"

    monkeypatch.setenv(TOKEN_ENV, "second-token")
    assert strategy.refresh_credentials() is True
    assert strategy.headers("POST", "http://x")["Authorization"] == "Bearer second-token"
    assert "second-token" not in str(strategy.status())


def test_tc7_2_bearer_refresh_uses_the_token_endpoint(monkeypatch):
    from tests.phase7.helpers import serve_fake_provider

    monkeypatch.setenv("PHASE7_CLIENT_ID", "client-id")
    monkeypatch.setenv("PHASE7_CLIENT_SECRET", "client-secret")
    with serve_fake_provider() as server:
        server.state.response = {"access_token": "fresh-token", "expires_in": 3600}
        strategy = Bearer(
            "PHASE7_UNUSED_TOKEN",
            token_url=f"{server.base_url}/oauth/token",
            client_id_env="PHASE7_CLIENT_ID",
            client_secret_env="PHASE7_CLIENT_SECRET",
        )
        assert strategy.refresh_credentials() is True
        assert strategy.headers("POST", "http://x") == {
            "Authorization": "Bearer fresh-token"
        }
        assert server.requests("POST")


def test_tc7_2_missing_cloud_sdk_gives_a_clear_install_message(monkeypatch):
    try:
        installed = importlib.util.find_spec("azure.identity") is not None
    except ModuleNotFoundError:
        installed = False
    if installed:
        pytest.skip("azure-identity is installed; the missing-package path cannot run")
    strategy = AzureEntra()
    with pytest.raises(AuthError, match="requirements-providers.txt"):
        strategy.headers("POST", "http://x")


def test_tc7_3_sigv4_signature_is_regenerated_per_request():
    pytest.importorskip("botocore", reason="botocore is an optional provider extra")

    credentials = SimpleNamespace(
        access_key="AKIDEXAMPLE",
        secret_key="wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY",
        token=None,
    )
    strategy = SigV4(region="us-east-1", service="sagemaker", credentials=credentials)

    first = strategy.headers(
        "POST", "https://example.sagemaker.us-east-1.amazonaws.com/endpoints/e/invocations",
        body=b'{"task_id":"task-1"}',
    )
    second = strategy.headers(
        "POST", "https://example.sagemaker.us-east-1.amazonaws.com/endpoints/e/invocations",
        body=b'{"task_id":"task-2"}',
    )

    assert first["Authorization"].startswith("AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/")
    assert second["Authorization"].startswith("AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/")
    assert first["Authorization"] != second["Authorization"]
    assert first["X-Amz-Date"]
    assert strategy.headers(
        "POST", "https://example.sagemaker.us-east-1.amazonaws.com/endpoints/e/invocations",
        body=b'{"task_id":"task-3"}',
    )["Authorization"] != second["Authorization"]


@pytest.mark.skip(
    reason="needs real AWS/Azure/GCP accounts, deployed endpoints and live credentials"
)
def test_tc7_2_real_cloud_auth_smoke():
    """Manual gate for real accounts; deliberately not run offline."""
    raise AssertionError("This test is documentation for the manual cloud check")

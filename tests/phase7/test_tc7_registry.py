"""TC7.1 — providers.yaml schema, inline-secret rejection and safe views."""

from __future__ import annotations

import json

import pytest
import yaml

from edgegrip.providers.registry import (
    RegistryError,
    dump_registry,
    load_registry,
    registry_from_mapping,
)

ENV_NAME = "PHASE7_REGISTRY_TOKEN"
SECRET_VALUE = "not-a-real-secret-but-never-print-me-7f3a"


def _provider(**overrides):
    data = {
        "id": "office-edge",
        "type": "edgegrip_http",
        "url": "http://100.64.0.9:8001/predict",
        "auth": {"type": "static_token", "secret_env": ENV_NAME},
        "tags": ["local"],
        "priority": 5,
        "region": "office",
        "local_only_ok": True,
    }
    data.update(overrides)
    return data


def test_tc7_1_valid_registry_loads_and_public_view_hides_secret(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV_NAME, SECRET_VALUE)
    path = tmp_path / "providers.yaml"
    path.write_text(yaml.safe_dump({
        "version": 1,
        "providers": [_provider()],
    }), encoding="utf-8")

    registry = load_registry(path)
    assert registry.ids == ["office-edge"]
    provider = registry.get("office-edge")
    assert provider.tags == ["local"]
    assert provider.priority == 5
    assert provider.local_only_ok is True

    public = registry.public()
    text = json.dumps(public)
    assert SECRET_VALUE not in text
    assert public["providers"][0]["auth"]["secret_env"] == ENV_NAME
    assert public["providers"][0]["auth"]["configured"] is True

    output = tmp_path / "roundtrip.yaml"
    dump_registry(registry, output)
    written = output.read_text(encoding="utf-8")
    assert SECRET_VALUE not in written
    assert ENV_NAME in written


@pytest.mark.parametrize("unsafe", [
    {"auth": {"type": "static_token", "secret_env": ENV_NAME, "token": "abc123"}},
    {"auth": {"type": "static_token", "secret_env": ENV_NAME, "password": "hunter2"}},
    {"auth": {"type": "static_token", "secret_env": ENV_NAME, "client_secret": "abc"}},
    {"auth": {"type": "static_token", "secret_env": ENV_NAME, "api_key": "abc"}},
    {"api_key": "abc"},
    {"token": "abc"},
])
def test_tc7_1_registry_rejects_inline_secrets(unsafe):
    with pytest.raises(RegistryError, match="inline secret"):
        registry_from_mapping({"version": 1, "providers": [_provider(**unsafe)]})


def test_tc7_1_registry_rejects_secret_in_url_and_secret_env_value():
    with pytest.raises(RegistryError, match="inline secret"):
        registry_from_mapping({"providers": [
            _provider(url="https://user:password@example.com/predict")
        ]})
    with pytest.raises(RegistryError, match="environment variable NAME"):
        registry_from_mapping({"providers": [
            _provider(auth={"type": "static_token", "secret_env": "sk-live-inline-value"})
        ]})
    with pytest.raises(RegistryError, match="inline secret"):
        registry_from_mapping({"providers": [
            _provider(url="https://example.com/predict?api_key=abc")
        ]})


@pytest.mark.parametrize("bad", [
    {"type": "unknown"},
    {"auth": {"type": "sigv4", "secret_env": ENV_NAME}},
    {"tags": ["local", "cloud"]},
    {"tags": ["edge"]},
    {"local_only_ok": True, "tags": ["cloud"]},
    {"priority": -1},
    {"cost_weight": 0},
    {"url": "ftp://example.com/predict"},
    {"unknown_field": 1},
])
def test_tc7_1_registry_rejects_invalid_schema(bad):
    with pytest.raises(RegistryError):
        registry_from_mapping({"providers": [_provider(**bad)]})


def test_tc7_1_registry_rejects_duplicate_ids():
    with pytest.raises(RegistryError, match="duplicate provider id"):
        registry_from_mapping({"providers": [_provider(), _provider()]})


def test_tc7_1_missing_optional_config_is_an_empty_registry(tmp_path, monkeypatch):
    import edgegrip.providers.registry as registry_module

    monkeypatch.delenv("PROVIDERS_CONFIG", raising=False)
    monkeypatch.setattr(registry_module, "DEFAULT_CONFIG_PATH", tmp_path / "absent.yaml")
    registry = registry_module.load_registry()
    assert registry.providers == []

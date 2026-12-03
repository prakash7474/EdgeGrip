"""TC8.1–TC8.5 — pinned manifest, hash verification, safe formats and health."""

from __future__ import annotations

import json

import pytest
import requests

from edgegrip.models.registry import (
    ModelManifest,
    ModelStore,
    ModelRegistry,
    ModelVerificationError,
    PinnedVersionPolicy,
    UnsafeModelFormat,
    build_health_app,
)
from edgegrip.routing.router import Router
from tests.phase7.helpers import serve_app
from tests.phase8.helpers import (
    MODEL_ID,
    RouterFakeProvider,
    build_registry_files,
    write_manifest,
    write_safetensors_artifact,
    model_entry,
)


def test_tc8_1_hash_mismatch_is_rejected_and_no_final_artifact_appears(tmp_path):
    manifest, source, _entries = build_registry_files(
        tmp_path, pins={MODEL_ID: "1.0.0"}
    )
    registry = ModelRegistry.load(manifest)
    destination = tmp_path / "pulled"

    loaded = ModelStore(source).pull(registry, MODEL_ID, destination)
    assert loaded.path.is_file()
    assert loaded.health()["model_id"] == MODEL_ID
    assert loaded.health()["version"] == "1.0.0"

    # Corrupt the source bytes; the manifest still has the original hash.
    (source / f"{MODEL_ID}-1.0.0.safetensors").write_bytes(b"corrupted")
    fresh = tmp_path / "pulled-again"
    with pytest.raises(ModelVerificationError):
        ModelStore(source).pull(registry, MODEL_ID, fresh)
    assert not (fresh / f"{MODEL_ID}-1.0.0.safetensors").exists()


def test_tc8_2_pickle_and_other_unsafe_formats_are_refused(tmp_path):
    base = {
        "model_id": MODEL_ID,
        "version": "1.0.0",
        "sha256": "0" * 64,
        "task": "classification",
        "labels": ["part", "bin"],
        "input_size": 224,
        "threshold": 0.6,
    }
    for filename in ("model.pkl", "model.pickle", "model.joblib", "model.pt"):
        with pytest.raises(UnsafeModelFormat):
            ModelManifest.from_mapping(
                {**base, "file": filename, "format": "safetensors"}
            )
    with pytest.raises(UnsafeModelFormat):
        ModelManifest.from_mapping(
            {**base, "file": "model.safetensors", "format": "pickle"}
        )
    # A non-safetensors suffix is unsafe even when the format key lies.
    with pytest.raises(UnsafeModelFormat):
        ModelManifest.from_mapping(
            {**base, "file": "model.bin", "format": "safetensors"}
        )


def test_tc8_3_health_reports_model_id_and_version(tmp_path):
    manifest, source, _entries = build_registry_files(
        tmp_path, pins={MODEL_ID: "1.0.0"}
    )
    registry = ModelRegistry.load(manifest)
    loaded = ModelStore(source).pull(registry, MODEL_ID, tmp_path / "pulled")

    with serve_app(build_health_app(loaded)) as base_url:
        response = requests.get(f"{base_url}/health", timeout=5)
    assert response.status_code == 200
    payload = response.json()
    assert payload["model_id"] == MODEL_ID
    assert payload["version"] == "1.0.0"
    assert payload["hash_verified"] is True
    assert payload["sha256"] == loaded.sha256


def test_tc8_4_rollback_command_moves_the_pin(tmp_path):
    manifest, _source, _entries = build_registry_files(
        tmp_path,
        versions=("1.0.0", "2.0.0"),
        pins={MODEL_ID: "2.0.0"},
        history={MODEL_ID: ["1.0.0"]},
    )
    from edgegrip.models.registry import main

    assert main(["rollback", "--registry", str(manifest),
                 "--model-id", MODEL_ID]) == 0
    reloaded = ModelRegistry.load(manifest)
    assert reloaded.pins[MODEL_ID] == "1.0.0"

    # Pin forward, then use an explicit target.
    reloaded.pin(MODEL_ID, "2.0.0")
    reloaded.save()
    assert main(["rollback", "--registry", str(manifest), "--model-id", MODEL_ID,
                 "--to-version", "1.0.0"]) == 0
    assert ModelRegistry.load(manifest).pins[MODEL_ID] == "1.0.0"


def test_tc8_5_router_skips_a_version_mismatched_provider(tmp_path):
    manifest, _source, _entries = build_registry_files(
        tmp_path,
        versions=("1.0.0", "2.0.0"),
        pins={MODEL_ID: "2.0.0"},
    )
    registry = ModelRegistry.load(manifest)
    policy = PinnedVersionPolicy(registry, MODEL_ID)

    wrong = RouterFakeProvider("old", model_id=MODEL_ID, model_version="1.0.0")
    right = RouterFakeProvider("pinned", model_id=MODEL_ID, model_version="2.0.0")
    unversioned = RouterFakeProvider("unknown-version", model_id=MODEL_ID)
    router = Router(
        [wrong, unversioned, right],
        health_check=False,
        provider_filter=policy.allows,
    )

    result = router.predict(b"jpeg", {"task_id": "pin-1"})
    assert result.ok
    assert result.provider == "pinned"
    assert right.calls == 1
    assert wrong.calls == 0
    assert unversioned.calls == 0
    assert "old:provider_rejected" in result.errors

    # With no pin, the same policy is a no-op: Phase 1-7 behavior is unchanged.
    empty_manifest = write_manifest(
        tmp_path / "unpinned.json",
        [model_entry(MODEL_ID, "1.0.0",
                     write_safetensors_artifact(tmp_path / "unpinned.safetensors"))],
        pins={},
    )
    unpinned = PinnedVersionPolicy(ModelRegistry.load(empty_manifest), MODEL_ID)
    assert unpinned.allows(wrong) is True

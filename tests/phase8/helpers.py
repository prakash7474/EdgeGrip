"""Synthetic artifacts and logs for the Phase 8 offline tests.

Everything here is deterministic and local: no VLM endpoint, no real tokens,
no real provider and no real human outcome.
"""

from __future__ import annotations

import io
import json
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any

from edgegrip.models.registry import file_sha256

MODEL_ID = "gripper-classifier"


def write_safetensors_artifact(path: Path) -> Path:
    """Write a tiny valid safetensors file."""
    import numpy as np
    from safetensors.numpy import save_file

    path.parent.mkdir(parents=True, exist_ok=True)
    save_file(
        {
            "weights": np.arange(12, dtype=np.float32).reshape(3, 4),
            "bias": np.zeros((3,), dtype=np.float32),
        },
        str(path),
    )
    return path


def model_entry(model_id: str, version: str, artifact: Path, *,
                task: str = "classification",
                labels: list[str] | None = None,
                threshold: float = 0.6) -> dict[str, Any]:
    return {
        "model_id": model_id,
        "version": version,
        "sha256": file_sha256(artifact),
        "task": task,
        "labels": labels or ["part", "bin", "unknown"],
        "input_size": 224,
        "threshold": threshold,
        "format": "safetensors",
        "file": artifact.name,
        "created_at": "2026-11-01T00:00:00Z",
    }


def write_manifest(path: Path, models: list[dict[str, Any]], *,
                   pins: dict[str, str] | None = None,
                   history: dict[str, list[str]] | None = None) -> Path:
    payload = {
        "version": 1,
        "pins": pins or {},
        "models": models,
        "history": history or {},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def build_registry_files(tmp_path: Path, *, versions=("1.0.0",),
                         pins: dict[str, str] | None = None,
                         history: dict[str, list[str]] | None = None):
    """Return ``(manifest_path, source_dir, entries)`` for test artifacts."""
    source = tmp_path / "store"
    entries = []
    for version in versions:
        artifact = write_safetensors_artifact(
            source / f"{MODEL_ID}-{version}.safetensors"
        )
        entries.append(model_entry(MODEL_ID, version, artifact))
    manifest = write_manifest(
        tmp_path / "manifest.json", entries, pins=pins or {}, history=history or {}
    )
    return manifest, source, entries


def tree_rows(n: int = 2000) -> list[dict[str, Any]]:
    """Clean synthetic log: score >= 0.55 -> grip, else hold.

    The default is large enough that a pure leaf in the 20% validation split
    carries enough rows for its Wilson lower bound to clear a 0.97 grip
    threshold. A smaller fixture is used by the escalation tests on purpose.
    """
    rows = []
    base = timedelta(minutes=1)
    start = "2026-01-01T00:00:00Z"
    for index in range(n):
        score = round(0.02 + 0.96 * (index / max(1, n - 1)), 4)
        action = "grip" if score >= 0.55 else "hold"
        rows.append({
            "task_id": f"train-{index:04d}",
            "ts": _iso(index, base, start),
            "features": {
                "score": score,
                "area_px": 100.0 + float(index % 7),
                "aspect_ratio": 1.0,
                "brightness": 0.5,
                "edge_density": 0.25,
                "part_present": 1.0 if action == "grip" else 0.0,
            },
            "action": action,
            "outcome": "success",
            "audited": False,
        })
    return rows


def ambiguous_rows(n: int = 40) -> list[dict[str, Any]]:
    """Identical features with two labels, so the tree leaf cannot be pure."""
    rows = []
    start = "2026-02-01T00:00:00Z"
    for index in range(n):
        rows.append({
            "task_id": f"amb-{index:03d}",
            "ts": _iso(index, timedelta(minutes=1), start),
            "features": {"score": 0.5, "area_px": 50.0},
            "action": "grip" if index % 2 == 0 else "hold",
            "outcome": "success",
            "audited": False,
        })
    return rows


def _iso(index: int, step: timedelta, start: str) -> str:
    from datetime import datetime, timezone

    moment = datetime.fromisoformat(start.replace("Z", "+00:00"))
    return (moment + step * index).strftime("%Y-%m-%dT%H:%M:%SZ")


def jpeg_bytes(size: tuple[int, int] = (32, 24), color: tuple[int, int, int] = (10, 120, 200)) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format="JPEG", quality=80)
    return buffer.getvalue()


@dataclass
class RouterFakeProvider:
    name: str
    tags: list[str] = field(default_factory=list)
    model_id: str | None = None
    model_version: str | None = None
    calls: int = 0

    def health(self) -> bool:
        return True

    def predict(self, jpeg_bytes, task_context=None, timeout=None):
        from edgegrip.providers.base import ProviderResult

        self.calls += 1
        return ProviderResult(
            ok=True, label="part", latency_ms=4.0,
            provider_name=self.name, score=0.99,
            task_id=(task_context or {}).get("task_id")
            if isinstance(task_context, dict) else None,
        )


@dataclass
class BanditFakeProvider:
    name: str
    tags: list[str] = field(default_factory=list)
    healthy: bool = True
    circuit_open: bool = False
    local_only_ok: bool = True
    cost_weight: float = 1.0
    ewma_ms: float | None = None

    def health(self) -> bool:
        return self.healthy

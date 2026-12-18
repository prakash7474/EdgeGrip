"""Console data for Phase 9: environment label, checklist, models, edgegrip.decisions.

Every response says where it came from. A missing artifact is reported as
``insufficient_data`` with a ``next_step``; the console never substitutes a
zero, an empty list with a number, or a guess.

Live reads are read-only. The only writes are made through the existing
functions/libraries: ``ProviderManager`` for providers, ``ModelRegistry.rollback``
+ ``save`` for model pins and ``DecisionLog.set_outcome`` for labels.
"""

from __future__ import annotations

import json
import random
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from edgegrip.core.config import env_text
from edgegrip.decisions.log import DECIDERS, OUTCOMES, DecisionLog
from edgegrip.models.registry import ModelRegistry, ModelRegistryError, file_sha256
from edgegrip.providers.registry import RegistryError, validate_provider

ENVIRONMENT_LABELS = (
    "demo",
    "loopback mock",
    "local containers",
    "real cloud",
    "simulated actuator",
    "real hardware",
)
DEMO_BANNER = "SIMULATED DATA - NOT A MEASUREMENT"
DEMO_SOURCE = "demo fixture (synthetic, not a measurement)"
PROVIDER_NOTE = (
    "The Phase 8 decision_log has no provider column, so the provider cannot be "
    "shown or filtered here. Provider routing is visible on Runs and faults."
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def detect_environment(
    *,
    demo: bool,
    mock_providers: Mapping[str, str] | None = None,
    provider_tags: Iterable[str] = (),
    serial_port: str = "",
    actuator: str = "",
    override: str = "",
) -> dict[str, Any]:
    """Return the visible environment label and the evidence for it."""
    tags = {str(tag).lower() for tag in provider_tags}
    if override.strip():
        return {
            "label": override.strip(),
            "source": "ENVIRONMENT_LABEL",
            "synthetic": demo,
        }
    if demo:
        return {"label": "demo", "source": "started with --demo", "synthetic": True}
    if mock_providers:
        return {
            "label": "loopback mock",
            "source": "loopback mock control endpoints were configured",
            "synthetic": False,
        }
    if actuator.strip().lower() in {"sim", "simulated", "pybullet"}:
        return {
            "label": "simulated actuator",
            "source": "actuator transport is simulated",
            "synthetic": False,
        }
    if serial_port.strip():
        return {
            "label": "real hardware",
            "source": "ACTUATION_SERIAL_PORT is configured",
            "synthetic": False,
        }
    if "cloud" in tags:
        return {
            "label": "real cloud",
            "source": "at least one provider is tagged cloud",
            "synthetic": False,
        }
    return {
        "label": "local containers",
        "source": "no remote/cloud provider tag and no hardware port",
        "synthetic": False,
    }


# ---------------------------------------------------------------------------
# Providers
# ---------------------------------------------------------------------------
DEMO_PROVIDERS: tuple[dict[str, Any], ...] = (
    {
        "id": "mock-a",
        "type": "edgegrip_http",
        "url": "http://127.0.0.1:8002/predict",
        "auth": {"type": "static_token", "secret_env": "EDGEGRIP_MOCK_A_TOKEN"},
        "tags": ["local"],
        "priority": 10,
        "region": "loopback",
        "local_only_ok": True,
        "cost_weight": 1.0,
        "health_url": "http://127.0.0.1:8002/health",
    },
    {
        "id": "mock-b",
        "type": "edgegrip_http",
        "url": "http://127.0.0.1:8003/predict",
        "auth": {"type": "static_token", "secret_env": "EDGEGRIP_MOCK_B_TOKEN"},
        "tags": ["local"],
        "priority": 20,
        "region": "loopback",
        "local_only_ok": True,
        "cost_weight": 1.0,
        "health_url": "http://127.0.0.1:8003/health",
    },
    {
        "id": "cloud-c",
        "type": "sagemaker",
        "url": "https://runtime.sagemaker.us-east-1.amazonaws.com/endpoints/demo/invocations",
        "auth": {"type": "sigv4"},
        "tags": ["cloud"],
        "priority": 90,
        "region": "us-east-1",
        "local_only_ok": False,
        "cost_weight": 3.0,
        "health_url": "",
    },
)
DEMO_PROVIDER_VERSIONS = {"mock-a": "2.1.0", "mock-b": "2.1.0", "cloud-c": "1.3.0"}


class DemoProviderManager:
    """In-memory provider registry for ``--demo``.

    Writes use the same ``validate_provider`` rules as ``providers.yaml``, but a
    demo write never touches the real registry file.
    """

    demo = True

    def __init__(self) -> None:
        self._items: dict[str, dict[str, Any]] = {}
        for raw in DEMO_PROVIDERS:
            config = validate_provider(raw)
            self._items[config.id] = config.to_mapping()

    def _public(self, provider_id: str) -> dict[str, Any]:
        config = validate_provider(self._items[provider_id])
        item = config.public({})
        item["model_version"] = DEMO_PROVIDER_VERSIONS.get(provider_id)
        configured = bool(config.auth.secret_env) or config.auth.type in {
            "sigv4", "azure_entra", "google_service_account",
        }
        item["auth_status"] = {
            "type": config.auth.type,
            "secret_env": config.auth.secret_env,
            "configured": configured,
            "demo": True,
            "last_error": None,
        }
        item["health"] = {}
        return item

    def list(self) -> dict[str, Any]:
        return {
            "version": 1,
            "demo": True,
            "providers": [self._public(provider_id) for provider_id in self._items],
        }

    def public(self, provider_id: str) -> dict[str, Any]:
        if provider_id not in self._items:
            raise KeyError(provider_id)
        return self._public(provider_id)

    def add(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        config = validate_provider(payload)
        if config.id in self._items:
            raise RegistryError(f"provider id {config.id!r} already exists")
        self._items[config.id] = config.to_mapping()
        return self.public(config.id)

    def update(self, provider_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        if provider_id not in self._items:
            raise KeyError(provider_id)
        if payload.get("id") not in (None, "", provider_id):
            raise RegistryError("provider id cannot be changed")
        merged = {**self._items[provider_id], **dict(payload), "id": provider_id}
        config = validate_provider(merged)
        self._items[provider_id] = config.to_mapping()
        return self.public(provider_id)

    def remove(self, provider_id: str) -> dict[str, Any]:
        if provider_id not in self._items:
            raise KeyError(provider_id)
        del self._items[provider_id]
        return {"ok": True, "removed": provider_id, "demo": True}

    def _auth(self, provider_id: str) -> dict[str, Any]:
        return self.public(provider_id)["auth_status"]

    def test(self, provider_id: str) -> dict[str, Any]:
        self.public(provider_id)
        return {
            "ok": True,
            "provider": provider_id,
            "status_code": 200,
            "latency_ms": 2.4,
            "detail": "demo: simulated loopback check, no network request was made",
            "demo": True,
            "auth": self._auth(provider_id),
        }

    def health(self, provider_id: str) -> dict[str, Any]:
        self.public(provider_id)
        return {
            "healthy": True,
            "provider": provider_id,
            "checked_at": time.time(),
            "latency_ms": 2.1,
            "demo": True,
            "auth": self._auth(provider_id),
        }

    def refresh(self, provider_id: str) -> dict[str, Any]:
        self.public(provider_id)
        return {
            "ok": True,
            "provider": provider_id,
            "demo": True,
            "auth": self._auth(provider_id),
        }

    def close(self) -> None:
        return None


# ---------------------------------------------------------------------------
# Decisions
# ---------------------------------------------------------------------------
def _demo_decision_rows() -> list[dict[str, Any]]:
    rng = random.Random(9)
    now = datetime.now(timezone.utc)
    actions = ("grip", "release", "hold")
    features = ("score", "area_px", "blur")
    rows: list[dict[str, Any]] = []
    for index in range(36):
        task_id = f"demo-d-{index + 1:04d}"
        decider = ("tree", "tree", "agent", "rule")[index % 4]
        action = actions[index % 3]
        outcome = "unknown" if index % 3 else ("success" if index % 2 else "fail")
        score = round(rng.uniform(0.45, 0.98), 3)
        tokens_in = 0 if decider != "agent" else int(rng.choice((180, 240, 320)))
        tokens_out = 0 if decider != "agent" else int(rng.choice((20, 30, 45)))
        rows.append({
            "id": index + 1,
            "task_id": task_id,
            "ts": _iso(now - timedelta(minutes=7 * (36 - index))),
            "model_version": "gripper-classifier@2.1.0",
            "decider": decider,
            "tree_version": "tree-v1" if decider == "tree" else None,
            "leaf_id": (index % 7) if decider == "tree" else None,
            "features": {"score": score, "area_px": 100.0 + (index % 6), "blur": round(rng.uniform(0, 1), 3)},
            "action": action,
            "confidence": round(rng.uniform(0.5, 0.99), 3),
            "gate_result": "pass" if action != "hold" else "hold",
            "latency_ms": round(rng.uniform(20, 260), 1),
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "cost": 0.0 if decider != "agent" else round((tokens_in + tokens_out) * 0.000002, 6),
            "outcome": outcome,
            "explanation": (
                "demo: simulated decision for the console; not a measurement"
            ),
            "audited": bool(decider == "agent"),
            "audit_sampled": bool(decider == "tree" and index % 9 == 0),
            "audit_action": None,
            "agreement": None,
        })
    return rows


def _filter_rows(
    rows: Iterable[dict[str, Any]],
    *,
    q: str = "",
    decider: str = "",
    outcome: str = "",
    action: str = "",
    since: str = "",
    until: str = "",
) -> list[dict[str, Any]]:
    needle = q.strip().lower()
    selected = []
    for row in rows:
        if decider and row.get("decider") != decider:
            continue
        if outcome and row.get("outcome") != outcome:
            continue
        if action and row.get("action") != action:
            continue
        if since and str(row.get("ts") or "") < since:
            continue
        if until and str(row.get("ts") or "") > until:
            continue
        if needle:
            haystack = " ".join(str(row.get(key) or "") for key in (
                "task_id", "decider", "action", "explanation", "outcome",
            )).lower()
            if needle not in haystack:
                continue
        selected.append(row)
    return selected


def _decision_summary(
    rows: Iterable[dict[str, Any]],
    *,
    source: str,
    synthetic: bool,
    limit: int,
    offset: int,
    filters: Mapping[str, Any],
    count_rows: Iterable[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    all_rows = list(rows)
    counted = list(count_rows) if count_rows is not None else all_rows
    total = len(all_rows)
    outcome_counts = {outcome: 0 for outcome in OUTCOMES}
    labeled = 0
    for row in counted:
        value = str(row.get("outcome") or "unknown")
        if value not in outcome_counts:
            outcome_counts[value] = 0
        outcome_counts[value] += 1
        if value in {"success", "fail"}:
            labeled += 1
    selected = all_rows[offset:offset + limit]
    return {
        "rows": selected,
        "total": total,
        "returned": len(selected),
        "offset": offset,
        "limit": limit,
        "outcome_counts": outcome_counts,
        "labeled": labeled,
        "unlabeled": max(0, len(counted) - labeled),
        "progress": (labeled / len(counted)) if counted else None,
        "filters": dict(filters),
        "provider_note": PROVIDER_NOTE,
        "source": source,
        "synthetic": synthetic,
        "insufficient_data": False,
        "generated_at": utc_now(),
    }


def _insufficient(*, data_kind: str, reason: str, next_step: str,
                  source: str, synthetic: bool, filters: Mapping[str, Any] | None = None,
                  limit: int = 50, offset: int = 0) -> dict[str, Any]:
    return {
        "rows": [],
        "total": None,
        "returned": 0,
        "offset": offset,
        "limit": limit,
        "outcome_counts": None,
        "labeled": None,
        "unlabeled": None,
        "progress": None,
        "filters": dict(filters or {}),
        "provider_note": PROVIDER_NOTE,
        "source": source,
        "synthetic": synthetic,
        "insufficient_data": True,
        "reason": reason,
        "next_step": next_step,
        "data_kind": data_kind,
        "generated_at": utc_now(),
    }


# ---------------------------------------------------------------------------
# Console implementations
# ---------------------------------------------------------------------------
class DemoConsole:
    """Synthetic models, decisions and checklist for ``--demo``."""

    demo = True
    synthetic = True

    def __init__(self, source: Any, provider_manager: DemoProviderManager) -> None:
        self.source = source
        self.providers = provider_manager
        self._rows = _demo_decision_rows()
        self._pins = {"gripper-classifier": "2.1.0", "defect-detector": "1.4.0"}
        self._history = {"gripper-classifier": ["2.0.0"], "defect-detector": []}
        self._versions = {
            "gripper-classifier": [
                {"version": "2.1.0", "sha256": "a" * 64, "hash_status": "verified", "artifact_present": True},
                {"version": "2.0.0", "sha256": "b" * 64, "hash_status": "verified", "artifact_present": True},
            ],
            "defect-detector": [
                {"version": "1.4.0", "sha256": "c" * 64, "hash_status": "verified", "artifact_present": True},
            ],
        }

    # ------------------------------------------------------------------ models
    def models(self) -> dict[str, Any]:
        provider_versions = {
            item["id"]: DEMO_PROVIDER_VERSIONS.get(item["id"])
            for item in self.providers.list()["providers"]
        }
        models = []
        for model_id, versions in self._versions.items():
            pinned = self._pins.get(model_id)
            history = self._history.get(model_id) or []
            models.append({
                "model_id": model_id,
                "pinned_version": pinned,
                "versions": [
                    {**version, "pinned": version["version"] == pinned}
                    for version in versions
                ],
                "rollback_to": history[-1] if history else None,
                "providers": [
                    {
                        "id": provider_id,
                        "version": version,
                        "status": (
                            "unknown" if not version
                            else "match" if version == pinned else "mismatch"
                        ),
                    }
                    for provider_id, version in provider_versions.items()
                ],
            })
        return {
            "available": True,
            "source": DEMO_SOURCE,
            "synthetic": True,
            "manifest": None,
            "models": models,
            "pinned_count": len(self._pins),
            "model_count": len(models),
            "generated_at": utc_now(),
        }

    def rollback(self, model_id: str, to_version: str | None = None) -> dict[str, Any]:
        if model_id not in self._pins:
            raise KeyError("model not found")
        versions = {item["version"] for item in self._versions.get(model_id, [])}
        target = to_version or (self._history.get(model_id) or [None])[-1]
        if not target:
            raise ValueError("no previous pinned version to roll back to")
        if target not in versions:
            raise ValueError("target version is not in the registry")
        previous = self._pins[model_id]
        self._pins[model_id] = target
        stack = self._history.setdefault(model_id, [])
        if stack and stack[-1] == target:
            stack.pop()
        if previous != target:
            stack.append(previous)
        return {
            "ok": True,
            "model_id": model_id,
            "version": target,
            "previous": previous,
            "synthetic": True,
        }

    # --------------------------------------------------------------- decisions
    def decisions(self, *, q: str = "", decider: str = "", outcome: str = "",
                  action: str = "", since: str = "", until: str = "",
                  limit: int = 50, offset: int = 0) -> dict[str, Any]:
        filters = {
            "q": q, "decider": decider, "outcome": outcome,
            "action": action, "since": since, "until": until,
        }
        rows = _filter_rows(
            self._rows, q=q, decider=decider, outcome=outcome,
            action=action, since=since, until=until,
        )
        rows = sorted(rows, key=lambda row: (str(row["ts"]), int(row["id"])), reverse=True)
        return _decision_summary(
            rows, source=DEMO_SOURCE, synthetic=True,
            limit=limit, offset=offset, filters=filters,
            count_rows=self._rows,
        )

    def label(self, task_id: str, outcome: str) -> dict[str, Any]:
        matches = [row for row in self._rows if row["task_id"] == task_id]
        if not matches:
            raise KeyError("task not found")
        for row in matches:
            row["outcome"] = outcome
        return {
            "ok": True,
            "task_id": task_id,
            "outcome": outcome,
            "rows_updated": len(matches),
            "source": DEMO_SOURCE,
            "synthetic": True,
        }

    # -------------------------------------------------------------------- home
    def environment(self) -> dict[str, Any]:
        return detect_environment(demo=True)

    def home(self, state: dict[str, Any], latency: dict[str, Any]) -> dict[str, Any]:
        models = self.models()
        decisions = self.decisions(limit=1)
        return build_home(
            environment=self.environment(),
            state=state,
            latency=latency,
            models=models,
            decisions=decisions,
            demo=True,
            source_label=DEMO_SOURCE,
            run_history={"known": True, "completed": 0, "started": bool(
                any(event.get("kind") == "run" for event in self.source.events(limit=200))
            )},
            latency_source=DEMO_SOURCE,
        )


class LiveConsole:
    """Read-only live console over existing manifests, DBs and artifacts."""

    demo = False
    synthetic = False

    def __init__(
        self,
        source: Any,
        provider_manager: Any,
        *,
        project_root: Path,
        manifest_path: str | Path | None = None,
        decision_log_path: str | Path | None = None,
    ) -> None:
        self.source = source
        self.providers = provider_manager
        self.root = Path(project_root)
        self._manifest_path = Path(
            manifest_path
            or env_text("MODEL_REGISTRY_PATH", "")
            or self.root / "models" / "manifest.json"
        )
        self._decision_path_override = Path(decision_log_path) if decision_log_path else None

    # ------------------------------------------------------------------ models
    def manifest_path(self) -> Path:
        return self._manifest_path

    def _decision_path(self) -> Path | None:
        if self._decision_path_override is not None:
            return self._decision_path_override if self._decision_path_override.is_file() else None
        candidates = [
            env_text("DECISION_LOG_PATH", ""),
            env_text("DECISION_DB_PATH", ""),
            str(self.root / "decisions.db"),
            str(self.root / "logs" / "decisions.db"),
            str(self.root / "logs" / "ui" / "decisions.db"),
        ]
        for raw in candidates:
            if raw and Path(raw).is_file():
                return Path(raw)
        return None

    def _provider_versions(self) -> dict[str, str | None]:
        versions: dict[str, str | None] = {}
        try:
            payload = self.providers.list()
        except Exception:
            return versions
        for item in payload.get("providers", []):
            if isinstance(item, dict) and item.get("id"):
                value = item.get("model_version")
                versions[str(item["id"])] = str(value) if value else None
        return versions

    def models(self) -> dict[str, Any]:
        path = self.manifest_path()
        if not path.is_file():
            return {
                "available": False,
                "source": str(path),
                "synthetic": False,
                "manifest": str(path),
                "models": [],
                "pinned_count": None,
                "model_count": None,
                "insufficient_data": True,
                "reason": f"No model manifest was found at {path}.",
                "next_step": (
                    "Create a manifest with `python -m edgegrip.models.registry pin "
                    "--model-id M --version V`, or set MODEL_REGISTRY_PATH."
                ),
                "generated_at": utc_now(),
            }
        try:
            registry = ModelRegistry.load(path)
        except ModelRegistryError as exc:
            return {
                "available": False,
                "source": str(path),
                "synthetic": False,
                "manifest": str(path),
                "models": [],
                "pinned_count": None,
                "model_count": None,
                "insufficient_data": True,
                "reason": f"The manifest could not be read: {exc}",
                "next_step": "Fix the manifest fields named above, then reload.",
                "generated_at": utc_now(),
            }
        provider_versions = self._provider_versions()
        models = []
        for model_id in registry.model_ids:
            pinned = registry.pins.get(model_id)
            versions = []
            for version in registry.versions(model_id):
                manifest = registry.resolve(model_id, version)
                artifact = path.parent / manifest.filename
                if artifact.is_file():
                    try:
                        size = artifact.stat().st_size
                        if size > 64 * 1024 * 1024:
                            status = "not_checked"
                        elif file_sha256(artifact) == manifest.sha256:
                            status = "verified"
                        else:
                            status = "mismatch"
                    except OSError:
                        status = "not_checked"
                else:
                    status = "missing"
                versions.append({
                    "version": version,
                    "pinned": version == pinned,
                    "sha256": manifest.sha256,
                    "format": manifest.format,
                    "artifact_present": artifact.is_file(),
                    "hash_status": status,
                })
            history = registry.history.get(model_id) or []
            models.append({
                "model_id": model_id,
                "pinned_version": pinned,
                "versions": versions,
                "rollback_to": history[-1] if history else None,
                "providers": [
                    {
                        "id": provider_id,
                        "version": provider_versions.get(provider_id),
                        "status": (
                            "unknown" if not provider_versions.get(provider_id)
                            else "match" if provider_versions.get(provider_id) == pinned
                            else "mismatch"
                        ),
                    }
                    for provider_id in sorted(provider_versions)
                ],
            })
        return {
            "available": True,
            "source": str(path),
            "synthetic": False,
            "manifest": str(path),
            "models": models,
            "pinned_count": len(registry.pins),
            "model_count": len(registry.model_ids),
            "generated_at": utc_now(),
        }

    def rollback(self, model_id: str, to_version: str | None = None) -> dict[str, Any]:
        registry = ModelRegistry.load(self.manifest_path())
        previous = registry.rollback(model_id, to_version)
        registry.save()
        return {
            "ok": True,
            "model_id": model_id,
            "version": registry.pins.get(model_id),
            "previous": previous,
            "source": str(self.manifest_path()),
            "synthetic": False,
        }

    # --------------------------------------------------------------- decisions
    def decisions(self, *, q: str = "", decider: str = "", outcome: str = "",
                  action: str = "", since: str = "", until: str = "",
                  limit: int = 50, offset: int = 0) -> dict[str, Any]:
        filters = {
            "q": q, "decider": decider, "outcome": outcome,
            "action": action, "since": since, "until": until,
        }
        path = self._decision_path()
        if path is None:
            return _insufficient(
                data_kind="decision_log",
                reason="No decision_log database was found.",
                next_step=(
                    "Enable the decision log for a run (DECISION_LOG_PATH) or set "
                    "DECISION_LOG_PATH to the SQLite file to read."
                ),
                source=str(self.root / "decisions.db"),
                synthetic=False,
                filters=filters,
                limit=limit,
                offset=offset,
            )
        try:
            connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=2.0)
            connection.row_factory = sqlite3.Row
        except sqlite3.Error:
            return _insufficient(
                data_kind="decision_log",
                reason=f"{path} could not be opened read-only.",
                next_step="Check the file permissions and that it is a SQLite database.",
                source=str(path),
                synthetic=False,
                filters=filters,
                limit=limit,
                offset=offset,
            )
        try:
            where: list[str] = []
            params: list[Any] = []
            if q.strip():
                where.append(
                    "(task_id LIKE ? OR action LIKE ? OR explanation LIKE ? OR decider LIKE ?)"
                )
                needle = f"%{q.strip()[:120]}%"
                params.extend([needle] * 4)
            if decider:
                where.append("decider = ?")
                params.append(decider)
            if outcome:
                where.append("outcome = ?")
                params.append(outcome)
            if action:
                where.append("action = ?")
                params.append(action)
            if since:
                where.append("ts >= ?")
                params.append(since)
            if until:
                where.append("ts <= ?")
                params.append(until)
            clause = f" WHERE {' AND '.join(where)}" if where else ""
            counts = {
                str(row["outcome"]): int(row["count"])
                for row in connection.execute(
                    "SELECT outcome, COUNT(*) AS count FROM decision_log GROUP BY outcome"
                )
            }
            total = int(connection.execute(
                f"SELECT COUNT(*) FROM decision_log{clause}", params
            ).fetchone()[0])
            rows = [
                _row_dict(row)
                for row in connection.execute(
                    "SELECT * FROM decision_log"
                    f"{clause} ORDER BY ts DESC, id DESC LIMIT ? OFFSET ?",
                    [*params, limit, offset],
                )
            ]
        except sqlite3.Error as exc:
            return _insufficient(
                data_kind="decision_log",
                reason=f"The decision_log table could not be read ({exc.__class__.__name__}).",
                next_step="Point DECISION_LOG_PATH at a decision log created by Phase 8.",
                source=str(path),
                synthetic=False,
                filters=filters,
                limit=limit,
                offset=offset,
            )
        finally:
            connection.close()
        all_rows = sum(counts.values())
        labeled = int(counts.get("success", 0)) + int(counts.get("fail", 0))
        return {
            "rows": rows,
            "total": total,
            "returned": len(rows),
            "offset": offset,
            "limit": limit,
            "outcome_counts": {outcome_name: int(counts.get(outcome_name, 0)) for outcome_name in OUTCOMES},
            "labeled": labeled,
            "unlabeled": all_rows - labeled,
            "progress": (labeled / all_rows) if all_rows else None,
            "filters": dict(filters),
            "provider_note": PROVIDER_NOTE,
            "source": str(path),
            "synthetic": False,
            "insufficient_data": False,
            "generated_at": utc_now(),
        }

    def label(self, task_id: str, outcome: str) -> dict[str, Any]:
        path = self._decision_path()
        if path is None:
            raise ValueError("no decision log is configured; nothing can be labelled")
        log = DecisionLog(path)
        updated = log.set_outcome(task_id, outcome)
        if updated == 0:
            raise KeyError("task not found")
        return {
            "ok": True,
            "task_id": task_id,
            "outcome": outcome,
            "rows_updated": int(updated),
            "source": str(path),
            "synthetic": False,
        }

    # -------------------------------------------------------------------- home
    def environment(self) -> dict[str, Any]:
        tags: list[str] = []
        try:
            tags = [
                tag for item in self.providers.list().get("providers", [])
                for tag in item.get("tags", [])
            ]
        except Exception:
            tags = []
        return detect_environment(
            demo=False,
            mock_providers=getattr(self.source, "mock_providers", None),
            provider_tags=tags,
            serial_port=env_text("ACTUATION_SERIAL_PORT", ""),
            actuator=env_text("ACTUATION_TRANSPORT", ""),
        )

    def home(self, state: dict[str, Any], latency: dict[str, Any]) -> dict[str, Any]:
        models = self.models()
        decisions = self.decisions(limit=1)
        run_dirs = []
        run_root = self.root / "logs" / "live"
        if run_root.is_dir():
            run_dirs = [
                path for path in run_root.iterdir()
                if path.is_dir() and (path / "latency.csv").is_file()
            ]
        return build_home(
            environment=self.environment(),
            state=state,
            latency=latency,
            models=models,
            decisions=decisions,
            demo=False,
            source_label=str(run_root),
            run_history={
                "known": True,
                "completed": len(run_dirs),
                "started": bool(run_dirs),
            },
            latency_source=self._latency_source(),
        )

    def _latency_source(self) -> str:
        try:
            run_dir = self.source._latest_run_dir()
        except Exception:
            run_dir = None
        if run_dir is not None:
            return str(Path(run_dir) / "latency.csv")
        return str(self.root / "logs" / "live")


# ---------------------------------------------------------------------------
# Shared response builders
# ---------------------------------------------------------------------------
def _row_dict(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    try:
        data["features"] = json.loads(data.get("features_json") or "{}")
    except ValueError:
        data["features"] = {}
    data.pop("features_json", None)
    data.pop("thumbnail", None)
    data["audited"] = bool(data.get("audited"))
    data["audit_sampled"] = bool(data.get("audit_sampled"))
    if data.get("agreement") is not None:
        data["agreement"] = bool(data["agreement"])
    return data


def build_home(
    *,
    environment: dict[str, Any],
    state: dict[str, Any],
    latency: dict[str, Any],
    models: dict[str, Any],
    decisions: dict[str, Any],
    demo: bool,
    source_label: str,
    run_history: dict[str, Any],
    latency_source: str,
) -> dict[str, Any]:
    """Checklist driven by the same data the screens display."""
    providers = state.get("providers") or []
    healthy = [item for item in providers if item.get("healthy")]
    broker = state.get("broker") or {}
    counts = state.get("counts") or {}
    checks: list[dict[str, Any]] = []

    checks.append({
        "id": "broker",
        "label": "Broker reachable",
        "ok": broker.get("status") == "connected",
        "detail": (
            "TCP connection to the MQTT broker succeeded."
            if broker.get("status") == "connected"
            else "The MQTT broker did not accept a TCP connection."
        ),
        "source": f"TCP connect to {broker.get('host', '?')}:{broker.get('port', '?')}",
        "next_step": "Start Mosquitto (docker compose up -d) or set MQTT_BROKER_HOST/PORT.",
        "fix": {"kind": "link", "href": "#/runs", "label": "Open Runs and faults"},
    })
    checks.append({
        "id": "provider",
        "label": "At least one healthy provider",
        "ok": bool(healthy),
        "detail": (
            f"{len(healthy)} of {len(providers)} observed provider(s) are healthy."
            if providers else "No provider state has been observed yet."
        ),
        "source": "run artifacts and router telemetry (/api/state)",
        "next_step": "Add a provider and press Test connection, or start a run.",
        "fix": {"kind": "link", "href": "#/providers", "label": "Open Providers"},
    })
    pinned = models.get("pinned_count")
    checks.append({
        "id": "model",
        "label": "Model version pinned",
        "ok": bool(pinned),
        "detail": (
            f"{pinned} model(s) have a pinned version."
            if models.get("available") and pinned
            else models.get("reason") or "No model is pinned in the manifest."
        ),
        "source": models.get("source") or "models/manifest.json",
        "next_step": models.get("next_step") or "Pin a version from the Models screen.",
        "fix": {"kind": "link", "href": "#/models", "label": "Open Models"},
    })
    test_run_ok = bool(run_history.get("completed")) or (
        demo and bool(run_history.get("started"))
    )
    checks.append({
        "id": "test_run",
        "label": "Test run done",
        "ok": test_run_ok,
        "detail": (
            f"{int(run_history.get('completed') or 0)} run(s) with a latency artifact were found."
            if not demo and run_history.get("completed")
            else "A simulated run was started in demo mode."
            if demo and run_history.get("started")
            else "No completed run artifact was found."
        ),
        "source": source_label,
        "next_step": (
            "Start a short smoke run from Runs and faults."
            if not demo else "Start the 10-second demo run below."
        ),
        "fix": (
            {
                "kind": "action",
                "method": "POST",
                "path": "/api/run/start",
                "body": {
                    "source": "images", "fps": 2.0, "deadline_ms": 8000.0,
                    "duration": 10.0, "endpoints": [], "camera": 0,
                },
                "label": "Start a 10 s demo run",
            }
            if demo else {"kind": "link", "href": "#/runs", "label": "Open Runs and faults"}
        ),
    })
    decisions_total = decisions.get("total")
    results_ok = bool(decisions_total) or bool(counts.get("sent"))
    checks.append({
        "id": "results",
        "label": "Results recorded",
        "ok": results_ok,
        "detail": (
            f"{decisions_total} decision row(s) and {counts.get('sent')} sent task(s) were recorded."
            if results_ok
            else "No decision rows or sent tasks were recorded yet."
        ),
        "source": decisions.get("source") or "decision_log and run artifacts",
        "next_step": "Run a task through the pipeline or open Decisions to label outcomes.",
        "fix": {"kind": "link", "href": "#/decisions", "label": "Open Decisions"},
    })
    passed = sum(1 for check in checks if check["ok"])
    return {
        "environment": environment,
        "banner": DEMO_BANNER if demo else None,
        "synthetic": bool(demo),
        "generated_at": utc_now(),
        "checklist": {
            "checks": checks,
            "passed": passed,
            "total": len(checks),
            "complete": passed == len(checks),
        },
        "status": {
            "broker": broker,
            "providers": providers,
            "counts": counts,
            "run": state.get("run") or {},
            "latency": {
                "p50": latency.get("p50"),
                "p95": latency.get("p95"),
                "p99": latency.get("p99"),
                "count": latency.get("count"),
                "source": latency_source,
            },
        },
    }

# Load milestone 3/4 method bindings.
from ui import _extras  # noqa: F401

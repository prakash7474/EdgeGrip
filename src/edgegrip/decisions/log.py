"""SQLite ``decision_log`` for Phase 8.

Every routed decision is stored with its structured features, the decider that
produced it, the action, confidence, gate result, measured latency/token/cost
usage and outcome. The tree trainer reads this table; the savings report counts
it.

Privacy default: **no image bytes are stored**. ``append(image_bytes=...)``
computes a SHA-256 of the frame and keeps only that. If thumbnails are enabled
explicitly (``store_thumbnails=True``), a small JPEG thumbnail is stored and is
pruned after ``thumbnail_retention_days``. Full images are never accepted; the
constructor rejects ``store_full_images=True``.

``audited`` says a decision was also reviewed by the agent. ``audit_sampled`` is
a separate flag for a row the cascade selected by random audit sampling, so an
automatic sample can be counted apart from a manual review. The column is added
to an existing database on open.
"""

from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

DECIDERS = ("rule", "tree", "agent")
OUTCOMES = ("success", "fail", "unknown")

SCHEMA = """
CREATE TABLE IF NOT EXISTS decision_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT NOT NULL,
  ts TEXT NOT NULL,
  model_version TEXT,
  decider TEXT NOT NULL CHECK(decider IN ('rule','tree','agent')),
  tree_version TEXT,
  leaf_id TEXT,
  features_json TEXT NOT NULL,
  action TEXT NOT NULL,
  confidence REAL,
  gate_result TEXT,
  latency_ms REAL,
  tokens_in INTEGER NOT NULL DEFAULT 0,
  tokens_out INTEGER NOT NULL DEFAULT 0,
  cost REAL NOT NULL DEFAULT 0,
  outcome TEXT NOT NULL DEFAULT 'unknown'
    CHECK(outcome IN ('success','fail','unknown')),
  explanation TEXT,
  thumbnail BLOB,
  thumbnail_sha256 TEXT,
  audited INTEGER NOT NULL DEFAULT 0,
  audit_sampled INTEGER NOT NULL DEFAULT 0,
  audit_action TEXT,
  agreement INTEGER
);
CREATE INDEX IF NOT EXISTS idx_decision_log_ts ON decision_log(ts);
CREATE INDEX IF NOT EXISTS idx_decision_log_task ON decision_log(task_id);
CREATE INDEX IF NOT EXISTS idx_decision_log_decider ON decision_log(decider);
"""


def _now_iso(epoch: float | None = None) -> str:
    moment = time.time() if epoch is None else epoch
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(moment))


def _cutoff_iso(now: float, days: float) -> str:
    return _now_iso(now - float(days) * 86400.0)


def image_sha256(image_bytes: bytes) -> str:
    """Return the SHA-256 of frame bytes without keeping the frame."""
    return hashlib.sha256(bytes(image_bytes)).hexdigest()


def make_thumbnail(image_bytes: bytes, *, max_px: int = 128,
                   quality: int = 60) -> bytes:
    """Return a small JPEG thumbnail, or raise ``ValueError`` if undecodable."""
    try:
        from PIL import Image
    except ImportError as exc:  # pragma: no cover - Pillow is in requirements.txt
        raise ValueError("Pillow is required for thumbnails") from exc
    if max_px <= 0:
        raise ValueError("max_px must be positive")
    with Image.open(io.BytesIO(image_bytes)) as image:
        image = image.convert("RGB")
        image.thumbnail((int(max_px), int(max_px)))
        out = io.BytesIO()
        image.save(out, format="JPEG", quality=int(quality))
        data = out.getvalue()
    if len(data) > 64 * 1024:
        raise ValueError("thumbnail is unexpectedly large")
    return data


@dataclass
class DecisionRecord:
    """One row of the decision log (in-memory view)."""

    task_id: str
    decider: str
    action: str
    features: dict[str, Any]
    ts: str = ""
    model_version: str | None = None
    tree_version: str | None = None
    leaf_id: str | None = None
    confidence: float | None = None
    gate_result: str | None = None
    latency_ms: float | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    cost: float = 0.0
    outcome: str = "unknown"
    explanation: str = ""
    thumbnail_sha256: str | None = None
    audited: bool = False
    audit_sampled: bool = False
    audit_action: str | None = None
    agreement: bool | None = None
    id: int | None = None

    def __post_init__(self) -> None:
        if not str(self.task_id).strip():
            raise ValueError("task_id is required")
        if self.decider not in DECIDERS:
            raise ValueError(f"decider must be one of {', '.join(DECIDERS)}")
        if self.outcome not in OUTCOMES:
            raise ValueError(f"outcome must be one of {', '.join(OUTCOMES)}")
        if not isinstance(self.features, Mapping):
            raise ValueError("features must be a mapping")
        if self.ts:
            self.ts = str(self.ts)

    @property
    def tokens_total(self) -> int:
        return int(self.tokens_in) + int(self.tokens_out)


class DecisionLog:
    """SQLite-backed decision log, safe for concurrent writers."""

    def __init__(self, db_path: str | Path, *, retention_days: float = 30.0,
                 thumbnail_retention_days: float | None = None,
                 store_thumbnails: bool = False,
                 thumbnail_max_px: int = 128,
                 thumbnail_quality: int = 60,
                 store_full_images: bool = False):
        if store_full_images:
            raise ValueError(
                "full images are never stored; set store_thumbnails=True for "
                "small audited thumbnails, or leave hash-only"
            )
        if float(retention_days) < 0:
            raise ValueError("retention_days cannot be negative")
        if thumbnail_retention_days is None:
            thumbnail_retention_days = min(float(retention_days), 7.0)
        if float(thumbnail_retention_days) < 0:
            raise ValueError("thumbnail_retention_days cannot be negative")
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.retention_days = float(retention_days)
        self.thumbnail_retention_days = float(thumbnail_retention_days)
        self.store_thumbnails = bool(store_thumbnails)
        self.thumbnail_max_px = int(thumbnail_max_px)
        self.thumbnail_quality = int(thumbnail_quality)
        self._init()

    # ---------------------------------------------------------------- plumbing
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
        except Exception:
            pass
        return conn

    def _init(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA)
            # ``audit_sampled`` was added after the first Phase 8 schema. Add it
            # to an existing database instead of failing on the new column.
            columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(decision_log)")
            }
            if "audit_sampled" not in columns:
                conn.execute(
                    "ALTER TABLE decision_log ADD COLUMN audit_sampled "
                    "INTEGER NOT NULL DEFAULT 0"
                )

    # ----------------------------------------------------------------- writes
    def append(
        self,
        record: DecisionRecord | None = None,
        *,
        description: str = "",
        image_bytes: bytes | None = None,
        thumbnail_bytes: bytes | None = None,
        **fields: Any,
    ) -> int:
        """Insert one decision and return its row id.

        ``record`` and keyword fields may be combined; keyword fields override
        the record. ``image_bytes`` is hashed and discarded unless thumbnail
        storage is enabled.
        """
        data: dict[str, Any] = {}
        if record is not None:
            data.update({
                "task_id": record.task_id,
                "decider": record.decider,
                "action": record.action,
                "features": record.features,
                "ts": record.ts,
                "model_version": record.model_version,
                "tree_version": record.tree_version,
                "leaf_id": record.leaf_id,
                "confidence": record.confidence,
                "gate_result": record.gate_result,
                "latency_ms": record.latency_ms,
                "tokens_in": record.tokens_in,
                "tokens_out": record.tokens_out,
                "cost": record.cost,
                "outcome": record.outcome,
                "explanation": record.explanation,
                "thumbnail_sha256": record.thumbnail_sha256,
                "audited": record.audited,
                "audit_sampled": record.audit_sampled,
                "audit_action": record.audit_action,
                "agreement": record.agreement,
            })
        data.update(fields)
        if "features" not in data:
            raise ValueError("features are required")
        features = data["features"]
        if not isinstance(features, Mapping):
            raise ValueError("features must be a mapping")
        try:
            features_json = json.dumps(dict(features), sort_keys=True,
                                       separators=(",", ":"), allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"features must be JSON serializable: {exc}") from exc

        decider = str(data.get("decider") or "")
        outcome = str(data.get("outcome") or "unknown")
        if decider not in DECIDERS:
            raise ValueError(f"decider must be one of {', '.join(DECIDERS)}")
        if outcome not in OUTCOMES:
            raise ValueError(f"outcome must be one of {', '.join(OUTCOMES)}")
        task_id = str(data.get("task_id") or "").strip()
        if not task_id:
            raise ValueError("task_id is required")
        action = str(data.get("action") or "").strip()
        if not action:
            raise ValueError("action is required")

        digest = data.get("thumbnail_sha256")
        thumbnail = None
        if image_bytes is not None:
            if thumbnail_bytes is not None:
                raise ValueError("pass image_bytes or thumbnail_bytes, not both")
            digest = image_sha256(image_bytes)
            if self.store_thumbnails:
                thumbnail = make_thumbnail(
                    image_bytes, max_px=self.thumbnail_max_px,
                    quality=self.thumbnail_quality,
                )
        elif thumbnail_bytes is not None:
            if not self.store_thumbnails:
                raise ValueError(
                    "thumbnail storage is disabled; enable store_thumbnails "
                    "or pass image_bytes for hash-only storage"
                )
            thumbnail = bytes(thumbnail_bytes)
            digest = hashlib.sha256(thumbnail).hexdigest()

        agreement = data.get("agreement")
        if agreement is not None:
            agreement = 1 if bool(agreement) else 0

        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO decision_log (
                  task_id, ts, model_version, decider, tree_version, leaf_id,
                  features_json, action, confidence, gate_result, latency_ms,
                  tokens_in, tokens_out, cost, outcome, explanation,
                  thumbnail, thumbnail_sha256, audited, audit_sampled,
                  audit_action, agreement
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    task_id,
                    str(data.get("ts") or _now_iso()),
                    data.get("model_version"),
                    decider,
                    data.get("tree_version"),
                    str(data["leaf_id"]) if data.get("leaf_id") is not None else None,
                    features_json,
                    action,
                    data.get("confidence"),
                    data.get("gate_result"),
                    data.get("latency_ms"),
                    int(data.get("tokens_in") or 0),
                    int(data.get("tokens_out") or 0),
                    float(data.get("cost") or 0.0),
                    outcome,
                    str(data.get("explanation") or description or ""),
                    thumbnail,
                    digest,
                    1 if data.get("audited") else 0,
                    1 if data.get("audit_sampled") else 0,
                    data.get("audit_action"),
                    agreement,
                ),
            )
            return int(cur.lastrowid)

    def set_outcome(self, task_id: str, outcome: str, *,
                    audited: bool | None = None,
                    explanation: str | None = None) -> int:
        """Record a human/audited outcome for every row of ``task_id``."""
        if outcome not in OUTCOMES:
            raise ValueError(f"outcome must be one of {', '.join(OUTCOMES)}")
        sets = ["outcome=?"]
        params: list[Any] = [outcome]
        if audited is not None:
            sets.append("audited=?")
            params.append(1 if audited else 0)
        if explanation is not None:
            sets.append("explanation=?")
            params.append(str(explanation))
        params.append(str(task_id))
        with self._connect() as conn:
            cur = conn.execute(
                f"UPDATE decision_log SET {', '.join(sets)} WHERE task_id=?",
                params,
            )
            return int(cur.rowcount)

    def record_gate_result(self, row_id: int, gate_result: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE decision_log SET gate_result=? WHERE id=?",
                (str(gate_result), int(row_id)),
            )
            return cur.rowcount > 0

    # ------------------------------------------------------------------ reads
    @staticmethod
    def _row_to_dict(row: sqlite3.Row, *, include_thumbnail: bool = False) -> dict[str, Any]:
        data = dict(row)
        try:
            data["features"] = json.loads(data.get("features_json") or "{}")
        except json.JSONDecodeError:
            data["features"] = {}
        data["audited"] = bool(data.get("audited"))
        if "audit_sampled" in data:
            data["audit_sampled"] = bool(data["audit_sampled"])
        if data.get("agreement") is not None:
            data["agreement"] = bool(data["agreement"])
        data.pop("features_json", None)
        if not include_thumbnail:
            data.pop("thumbnail", None)
        return data

    def rows(self, *, where: str = "", params: Iterable[Any] = (),
             limit: int | None = None, newest_first: bool = False,
             include_thumbnail: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM decision_log"
        if where:
            sql += f" WHERE {where}"
        sql += " ORDER BY ts DESC, id DESC" if newest_first else " ORDER BY ts ASC, id ASC"
        if limit is not None:
            sql += " LIMIT ?"
            params = [*params, int(limit)]
        with self._connect() as conn:
            return [
                self._row_to_dict(row, include_thumbnail=include_thumbnail)
                for row in conn.execute(sql, list(params))
            ]

    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        return self.rows(limit=limit, newest_first=True)

    def for_training(self) -> list[dict[str, Any]]:
        """Rows eligible for tree training: success, or audited unknown.

        ``fail`` rows are always excluded; an ``unknown`` row is only training
        evidence when an audit marked it as such.
        """
        return self.rows(
            where="outcome='success' OR (outcome='unknown' AND audited=1)"
        )

    def count(self, *, where: str = "", params: Iterable[Any] = ()) -> int:
        sql = "SELECT COUNT(*) FROM decision_log"
        if where:
            sql += f" WHERE {where}"
        with self._connect() as conn:
            return int(conn.execute(sql, list(params)).fetchone()[0])

    def audit_rows(self) -> list[dict[str, Any]]:
        """Rows that carry audit evidence: an agent review or a random sample."""
        return self.rows(where="audited=1 OR audit_sampled=1")

    def dataset_range(self) -> dict[str, str | None]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT MIN(ts) AS start, MAX(ts) AS end FROM decision_log"
            ).fetchone()
        return {"start": row["start"], "end": row["end"]}

    def totals(self) -> dict[str, Any]:
        """Measured per-decider totals used by the savings report."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT decider,
                       COUNT(*) AS rows,
                       SUM(audited) AS audited,
                       SUM(tokens_in) AS tokens_in,
                       SUM(tokens_out) AS tokens_out,
                       SUM(cost) AS cost
                FROM decision_log GROUP BY decider
                """
            ).fetchall()
        return {
            row["decider"]: {
                "rows": int(row["rows"] or 0),
                "audited": int(row["audited"] or 0),
                "tokens_in": int(row["tokens_in"] or 0),
                "tokens_out": int(row["tokens_out"] or 0),
                "cost": float(row["cost"] or 0.0),
            }
            for row in rows
        }

    # -------------------------------------------------------------- retention
    def prune(self, *, now: float | None = None) -> dict[str, int]:
        """Delete expired rows and clear expired thumbnails.

        Rows older than ``retention_days`` are deleted. Thumbnails are cleared
        sooner (``thumbnail_retention_days``) while the hash and the structured
        row are kept. Returns the number of rows and thumbnails removed.
        """
        moment = time.time() if now is None else float(now)
        row_cutoff = _cutoff_iso(moment, self.retention_days)
        thumb_cutoff = _cutoff_iso(moment, self.thumbnail_retention_days)
        with self._connect() as conn:
            # Delete expired rows first so their thumbnails are not counted as
            # separately cleared.
            rows = conn.execute(
                "DELETE FROM decision_log WHERE ts < ?", (row_cutoff,)
            ).rowcount
            thumb = conn.execute(
                "UPDATE decision_log SET thumbnail=NULL "
                "WHERE thumbnail IS NOT NULL AND ts < ?",
                (thumb_cutoff,),
            ).rowcount
        return {"rows_deleted": int(rows or 0), "thumbnails_cleared": int(thumb or 0)}

    def close(self) -> None:
        pass

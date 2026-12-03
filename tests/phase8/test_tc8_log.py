"""TC8.6–TC8.8 — decision log columns, image privacy and retention."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import pytest

from edgegrip.decisions.log import DecisionLog, image_sha256
from tests.phase8.helpers import jpeg_bytes


def _iso_ago(days: float) -> str:
    moment = datetime.now(timezone.utc) - timedelta(days=days)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def test_tc8_6_decision_log_roundtrip_has_all_required_columns(tmp_path):
    log = DecisionLog(tmp_path / "decisions.db")
    row_id = log.append(
        task_id="task-1",
        ts="2026-03-01T10:00:00Z",
        model_version="gripper-2.1.0",
        decider="tree",
        tree_version="tree-abc123",
        leaf_id=7,
        features={"score": 0.93, "area_px": 120.0},
        action="grip",
        confidence=0.98,
        gate_result="actuated",
        latency_ms=11.5,
        tokens_in=120,
        tokens_out=24,
        cost=0.0012,
        outcome="success",
        explanation="leaf purity above threshold",
    )
    assert row_id == 1
    row = log.rows()[0]
    for column in (
        "task_id", "ts", "model_version", "decider", "tree_version", "leaf_id",
        "features", "action", "confidence", "gate_result", "latency_ms",
        "tokens_in", "tokens_out", "cost", "outcome", "explanation",
        "thumbnail_sha256", "audited", "audit_sampled",
    ):
        assert column in row
    assert row["features"] == {"score": 0.93, "area_px": 120.0}
    assert row["tokens_in"] + row["tokens_out"] == 144
    assert row["outcome"] == "success"

    log.append(task_id="task-2", decider="agent", features={"score": 0.4},
               action="hold", outcome="fail")
    log.append(task_id="task-3", decider="agent", features={"score": 0.4},
               action="hold", outcome="unknown")
    log.append(task_id="task-4", decider="agent", features={"score": 0.4},
               action="hold", outcome="unknown", audited=True)
    training_ids = {row["task_id"] for row in log.for_training()}
    assert training_ids == {"task-1", "task-4"}
    span = log.dataset_range()
    assert span["start"] == "2026-03-01T10:00:00Z"
    assert span["end"] is not None
    assert log.totals()["tree"]["rows"] == 1


def test_tc8_7_log_stores_a_hash_not_a_full_image_by_default(tmp_path):
    frame = jpeg_bytes()
    log = DecisionLog(tmp_path / "hash-only.db")
    log.append(task_id="t-hash", decider="tree", features={}, action="grip",
               image_bytes=frame)
    row = log.rows(include_thumbnail=True)[0]
    assert row["thumbnail"] is None
    assert row["thumbnail_sha256"] == image_sha256(frame)

    with pytest.raises(ValueError):
        DecisionLog(tmp_path / "full.db", store_full_images=True)

    with pytest.raises(ValueError):
        log.append(task_id="t-direct", decider="tree", features={},
                   action="grip", thumbnail_bytes=frame)

    thumbs = DecisionLog(tmp_path / "thumbs.db", store_thumbnails=True,
                         thumbnail_max_px=16)
    thumbs.append(task_id="t-thumb", decider="tree", features={}, action="grip",
                  image_bytes=frame)
    stored = thumbs.rows(include_thumbnail=True)[0]["thumbnail"]
    assert stored is not None
    assert 0 < len(stored) < len(frame)


def test_tc8_8_retention_deletes_rows_and_clears_thumbnails(tmp_path):
    log = DecisionLog(
        tmp_path / "retention.db",
        retention_days=2,
        thumbnail_retention_days=1,
        store_thumbnails=True,
        thumbnail_max_px=16,
    )
    frame = jpeg_bytes()
    log.append(task_id="old", ts=_iso_ago(3), decider="tree", features={},
               action="grip", image_bytes=frame)
    log.append(task_id="mid", ts=_iso_ago(1.5), decider="tree", features={},
               action="grip", image_bytes=frame)
    log.append(task_id="new", ts=_iso_ago(0.1), decider="tree", features={},
               action="grip", image_bytes=frame)

    result = log.prune(now=time.time())
    assert result == {"rows_deleted": 1, "thumbnails_cleared": 1}
    rows = {row["task_id"]: row for row in log.rows(include_thumbnail=True)}
    assert "old" not in rows
    assert rows["mid"]["thumbnail"] is None       # thumbnail retention expired
    assert rows["mid"]["thumbnail_sha256"]        # hash is retained
    assert rows["new"]["thumbnail"] is not None
    assert log.count() == 2

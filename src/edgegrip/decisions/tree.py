"""Decision-tree cascade for Phase 8.

Training uses **only structured features** (numbers the log already carries,
such as the classifier score, blob area and aspect ratio) — never pixels. Rows
qualify when their outcome is ``success``, or ``unknown`` and explicitly
audited; ``fail`` rows never train the tree. The split is time-ordered: the
oldest fraction trains, the newest fraction validates.

The fitted scikit-learn ``DecisionTreeClassifier`` is immediately converted to
plain arrays and saved as **safetensors** plus a JSON metadata file. No pickle
or joblib artifact is ever written or read. ``rules.txt`` is a human-readable
rendering of the same tree.

Leaf evidence comes from the **validation split only**. For each leaf the
trainer counts how many held-out rows landed there and how many it got right,
then stores the 95% Wilson lower bound of that accuracy instead of the raw
fraction. A pure leaf with three validation rows therefore has a low bound and
escalates, while a pure leaf with several hundred rows passes. The per-action
thresholds (``min_purity``, ``min_samples``) are compared against that bound and
count; grip is deliberately stricter.

The cascade also refuses novel inputs. It escalates when any structured feature
is outside the training min/max range, when the predicted label is not in the
artifact's declared training label set, or when the top score is below the
lowest top score observed in training. Otherwise it calls the pluggable agent.
Both paths are handed to the existing Phase 4/5b ``ActuationGrip``, which
applies the safety gate and the actuation claim before anything is sent.

Shadow mode lets the tree predict while the agent acts and records agreement.
Audit sampling sends a random, seeded fraction of tree-handled tasks to the
agent too; sampled rows are marked with their own ``audit_sampled`` flag next
to ``audited``. When disagreement in a sliding window exceeds the threshold,
the tree is disabled automatically and every later decision escalates to the
agent. ``retrain_tree`` combines the dataset snapshot stored with the previous
artifact with new log rows and reports accuracy on the audited rows.

Command line::

    python -m edgegrip.decisions.tree train --log edgegrip.decisions.db --out trees/v1 \\
        --config config/tree.example.json
    python -m edgegrip.decisions.tree export --tree trees/v1
    python -m edgegrip.decisions.tree savings --log edgegrip.decisions.db
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import sys
import time
from collections import Counter, deque
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from edgegrip.decisions.agent import AgentDecision, DecisionAgent
from edgegrip.models.registry import UnsafeModelFormat, file_sha256, verify_sha256

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_TREE_CONFIG = PROJECT_ROOT / "config" / "tree.example.json"
TREE_METADATA = "metadata.json"
TREE_ARTIFACT = "tree.safetensors"
TREE_RULES = "rules.txt"

# Structured features only. Anything resembling raw pixels is rejected by the
# config validator, so a tree can never be trained on image bytes.
STRUCTURED_FEATURES = (
    "score",
    "area_px",
    "aspect_ratio",
    "brightness",
    "edge_density",
    "part_present",
)
_FORBIDDEN_FEATURES = {
    "image", "image_bytes", "jpeg", "jpeg_bytes", "pixels", "thumbnail",
    "thumbnail_bytes", "frame", "frame_bytes",
}
DEFAULT_ACTION_THRESHOLDS: dict[str, dict[str, float | int]] = {
    # Grip moves the hand toward a part, so its leaf must be purer and better
    # supported than release/hold.
    "grip": {"min_purity": 0.97, "min_samples": 20},
    "release": {"min_purity": 0.95, "min_samples": 15},
    "move_to": {"min_purity": 0.95, "min_samples": 15},
    "stop": {"min_purity": 0.95, "min_samples": 10},
    "hold": {"min_purity": 0.90, "min_samples": 10},
}
DEFAULT_ACTION_LABEL = {
    "grip": "part",
    "release": "bin",
    "hold": "unknown",
    "stop": "unknown",
    "move_to": "unknown",
}
TRAINABLE_OUTCOMES = ("success", "unknown")
WILSON_Z = 1.96
_RANGE_EPS = 1e-9


class TreeTrainingError(ValueError):
    """The log does not contain enough usable rows to train a tree."""


class TreeFeatureError(ValueError):
    """A structured feature is missing or not a finite number."""


class TreeArtifactError(ValueError):
    """The saved tree is unreadable or its hash does not match."""


def wilson_lower_bound(correct: int, samples: int, z: float = WILSON_Z) -> float:
    """One-sided 95% Wilson score lower bound for ``correct / samples``.

    The point estimate is not used for gating: three correct samples out of
    three look perfect but are compatible with a true accuracy near 0.44, and
    a factory action should require more evidence than that.
    """
    n = int(samples)
    if n <= 0:
        return 0.0
    hits = max(0, min(n, int(correct)))
    p = hits / float(n)
    z2 = float(z) * float(z)
    denominator = 1.0 + z2 / n
    centre = p + z2 / (2.0 * n)
    margin = float(z) * math.sqrt(
        max(0.0, p * (1.0 - p) / n + z2 / (4.0 * n * n))
    )
    return max(0.0, (centre - margin) / denominator)


# --------------------------------------------------------------------- config
@dataclass(frozen=True)
class TreeConfig:
    features: tuple[str, ...] = STRUCTURED_FEATURES
    max_depth: int = 4
    min_samples_leaf: int = 10
    train_fraction: float = 0.8
    random_state: int = 42
    default_min_purity: float = 0.90
    default_min_samples: int = 10
    action_thresholds: Mapping[str, Mapping[str, float | int]] = field(
        default_factory=lambda: {
            key: dict(value) for key, value in DEFAULT_ACTION_THRESHOLDS.items()
        }
    )
    audit_fraction: float = 0.10
    drift_window: int = 50
    drift_disagreement_threshold: float = 0.25
    shadow_mode: bool = False
    version: str | None = None

    def __post_init__(self) -> None:
        features = tuple(str(item).strip() for item in self.features)
        if not features or any(not item for item in features):
            raise ValueError("features must be a non-empty list of names")
        if len(set(features)) != len(features):
            raise ValueError("features must be unique")
        forbidden = sorted(set(features) & _FORBIDDEN_FEATURES)
        if forbidden:
            raise ValueError(
                "only structured features are allowed; rejected "
                f"{', '.join(forbidden)}"
            )
        if int(self.max_depth) < 1:
            raise ValueError("max_depth must be at least 1")
        if int(self.min_samples_leaf) < 1:
            raise ValueError("min_samples_leaf must be at least 1")
        if not 0.0 < float(self.train_fraction) < 1.0:
            raise ValueError("train_fraction must be between 0 and 1")
        if not 0.0 <= float(self.default_min_purity) <= 1.0:
            raise ValueError("default_min_purity must be between 0 and 1")
        if int(self.default_min_samples) < 1:
            raise ValueError("default_min_samples must be at least 1")
        if not 0.0 <= float(self.audit_fraction) <= 1.0:
            raise ValueError("audit_fraction must be between 0 and 1")
        if int(self.drift_window) < 1:
            raise ValueError("drift_window must be at least 1")
        if not 0.0 <= float(self.drift_disagreement_threshold) <= 1.0:
            raise ValueError("drift_disagreement_threshold must be between 0 and 1")

        thresholds: dict[str, dict[str, float | int]] = {}
        for action, raw in (self.action_thresholds or {}).items():
            action_name = str(action).strip()
            if not action_name:
                raise ValueError("action threshold names cannot be empty")
            if not isinstance(raw, Mapping):
                raise ValueError(f"action_thresholds[{action_name}] must be an object")
            unknown = set(raw) - {"min_purity", "min_samples"}
            if unknown:
                raise ValueError(
                    f"action_thresholds[{action_name}]: unknown keys "
                    f"{', '.join(sorted(unknown))}"
                )
            purity = float(raw.get("min_purity", self.default_min_purity))
            samples = int(raw.get("min_samples", self.default_min_samples))
            if not 0.0 <= purity <= 1.0:
                raise ValueError(f"action_thresholds[{action_name}].min_purity out of range")
            if samples < 1:
                raise ValueError(f"action_thresholds[{action_name}].min_samples < 1")
            thresholds[action_name] = {"min_purity": purity, "min_samples": samples}
        grip = thresholds.get("grip")
        if grip is not None:
            if float(grip["min_purity"]) < float(self.default_min_purity):
                raise ValueError("grip min_purity must not be lower than the default")
            if int(grip["min_samples"]) < int(self.default_min_samples):
                raise ValueError("grip min_samples must not be lower than the default")
        object.__setattr__(self, "features", features)
        object.__setattr__(self, "action_thresholds", thresholds)

    def thresholds_for(self, action: str) -> dict[str, float | int]:
        raw = self.action_thresholds.get(action) or {}
        return {
            "min_purity": float(raw.get("min_purity", self.default_min_purity)),
            "min_samples": int(raw.get("min_samples", self.default_min_samples)),
        }

    def to_mapping(self, *, include_runtime: bool = True) -> dict[str, Any]:
        data: dict[str, Any] = {
            "features": list(self.features),
            "max_depth": int(self.max_depth),
            "min_samples_leaf": int(self.min_samples_leaf),
            "train_fraction": float(self.train_fraction),
            "random_state": int(self.random_state),
            "default_min_purity": float(self.default_min_purity),
            "default_min_samples": int(self.default_min_samples),
            "action_thresholds": {
                key: dict(value) for key, value in self.action_thresholds.items()
            },
            "version": self.version,
        }
        if include_runtime:
            data.update({
                "audit_fraction": float(self.audit_fraction),
                "drift_window": int(self.drift_window),
                "drift_disagreement_threshold": float(self.drift_disagreement_threshold),
                "shadow_mode": bool(self.shadow_mode),
            })
        return data

    @classmethod
    def from_mapping(cls, raw: Any) -> "TreeConfig":
        if raw is None:
            return cls()
        if not isinstance(raw, Mapping):
            raise ValueError("tree config must be an object")
        allowed = {
            "features", "max_depth", "min_samples_leaf", "train_fraction",
            "random_state", "default_min_purity", "default_min_samples",
            "action_thresholds", "audit_fraction", "drift_window",
            "drift_disagreement_threshold", "shadow_mode", "version",
        }
        unknown = {str(key) for key in raw} - allowed
        if unknown:
            raise ValueError(f"tree config has unknown keys: {', '.join(sorted(unknown))}")
        features = raw.get("features", STRUCTURED_FEATURES)
        if isinstance(features, str):
            features = [part.strip() for part in features.split(",") if part.strip()]
        thresholds = raw.get("action_thresholds", DEFAULT_ACTION_THRESHOLDS)
        return cls(
            features=tuple(features),
            max_depth=int(raw.get("max_depth", 4)),
            min_samples_leaf=int(raw.get("min_samples_leaf", 10)),
            train_fraction=float(raw.get("train_fraction", 0.8)),
            random_state=int(raw.get("random_state", 42)),
            default_min_purity=float(raw.get("default_min_purity", 0.90)),
            default_min_samples=int(raw.get("default_min_samples", 10)),
            action_thresholds={
                str(key): dict(value) for key, value in (thresholds or {}).items()
            },
            audit_fraction=float(raw.get("audit_fraction", 0.10)),
            drift_window=int(raw.get("drift_window", 50)),
            drift_disagreement_threshold=float(
                raw.get("drift_disagreement_threshold", 0.25)
            ),
            shadow_mode=bool(raw.get("shadow_mode", False)),
            version=raw.get("version"),
        )

    @classmethod
    def from_file(cls, path: str | Path) -> "TreeConfig":
        source = Path(path)
        try:
            raw = json.loads(source.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise ValueError(f"tree config not found: {source}") from exc
        except json.JSONDecodeError as exc:
            raise ValueError(f"tree config {source} is not valid JSON") from exc
        return cls.from_mapping(raw)


# -------------------------------------------------------------------- snapshot
@dataclass(frozen=True)
class TreePrediction:
    """One tree answer plus the leaf evidence used by the cascade.

    ``purity`` is the validation-split Wilson lower bound, not the raw leaf
    frequency, and ``samples`` is the number of validation rows in the leaf.
    """

    action: str
    confidence: float
    leaf_id: int
    purity: float
    samples: int
    path: tuple[str, ...] = ()
    novelty: tuple[str, ...] = ()

    def passes(self, thresholds: Mapping[str, float | int]) -> bool:
        return (
            not self.novelty
            and self.purity >= float(thresholds["min_purity"])
            and self.samples >= int(thresholds["min_samples"])
        )


@dataclass(frozen=True)
class TreeSnapshot:
    """Plain arrays extracted from the fitted scikit-learn tree."""

    children_left: Any
    children_right: Any
    feature: Any
    threshold: Any
    value: Any
    n_node_samples: Any
    features: tuple[str, ...]
    classes: tuple[str, ...]
    leaf_stats: Mapping[str, Mapping[str, Any]]
    version: str
    metrics: Mapping[str, Any] = field(default_factory=dict)
    config: Mapping[str, Any] = field(default_factory=dict)
    feature_ranges: Mapping[str, Mapping[str, float]] = field(default_factory=dict)
    min_top_score: float = 0.0
    known_labels: tuple[str, ...] = ()
    dataset: tuple[Mapping[str, Any], ...] = ()

    @property
    def node_count(self) -> int:
        return int(len(self.children_left))

    def apply(self, vector: Sequence[float]) -> int:
        node = 0
        while int(self.children_left[node]) != -1:
            index = int(self.feature[node])
            if vector[index] <= float(self.threshold[node]):
                node = int(self.children_left[node])
            else:
                node = int(self.children_right[node])
        return node

    def predict(self, features: Mapping[str, Any]) -> TreePrediction:
        vector = _vector_from(features, self.features)
        leaf = self.apply(vector)
        values = [float(item) for item in self.value[leaf]]
        total = sum(values)
        if total <= 0:
            raise TreeFeatureError("tree leaf has no training mass")
        best = max(range(len(values)), key=lambda index: values[index])
        action = (
            self.classes[best] if best < len(self.classes) else f"class_{best}"
        )
        score = values[best] / total
        stats = self.leaf_stats.get(str(leaf)) or {}
        samples = int(stats.get("samples", 0))
        purity = float(stats.get("purity", 0.0))
        return TreePrediction(
            action=action,
            confidence=round(score, 6),
            leaf_id=leaf,
            purity=round(purity, 6),
            samples=samples,
            path=tuple(self._path_to(leaf, vector)),
            novelty=self.novelty_reasons(vector, action, score),
        )

    def novelty_reasons(self, vector: Sequence[float], action: str,
                        top_score: float) -> tuple[str, ...]:
        """Reasons this input is outside what the training data covered.

        Three independent guards: a structured feature outside the training
        min/max range, a predicted label that is not in the artifact's declared
        training label set, or a top score below the lowest top score seen in
        training. Any reason means the tree has no evidence for this input and
        the cascade must ask the agent.
        """
        reasons: list[str] = []
        for name, value in zip(self.features, vector):
            bounds = self.feature_ranges.get(name) or {}
            low = bounds.get("min")
            high = bounds.get("max")
            if low is not None and float(value) < float(low) - _RANGE_EPS:
                reasons.append(f"feature_below_train_min:{name}")
            elif high is not None and float(value) > float(high) + _RANGE_EPS:
                reasons.append(f"feature_above_train_max:{name}")
        if action not in self.known_labels:
            reasons.append(f"unseen_label:{action}")
        floor = float(self.min_top_score)
        if floor > 0.0 and float(top_score) < floor - _RANGE_EPS:
            reasons.append(f"low_top_score:{float(top_score):.6f}<{floor:.6f}")
        return tuple(reasons)

    def _path_to(self, leaf: int, vector: Sequence[float]) -> list[str]:
        node = 0
        path: list[str] = []
        while int(self.children_left[node]) != -1 and node != leaf:
            index = int(self.feature[node])
            name = self.features[index]
            if vector[index] <= float(self.threshold[node]):
                path.append(f"{name} <= {float(self.threshold[node]):.6g}")
                node = int(self.children_left[node])
            else:
                path.append(f"{name} > {float(self.threshold[node]):.6g}")
                node = int(self.children_right[node])
        return path

    def rule_text(self) -> str:
        """Render the tree as readable if/else rules with leaf evidence."""
        lines = [
            f"tree version: {self.version}",
            f"features: {', '.join(self.features)}",
            f"classes: {', '.join(self.classes)}",
            f"nodes: {self.node_count}",
            "purity: 95% Wilson lower bound on validation-split rows",
            "n: validation rows in the leaf; train_n: training rows",
            "",
        ]

        def walk(node: int, depth: int) -> None:
            indent = "  " * depth
            left = int(self.children_left[node])
            if left == -1:
                stats = self.leaf_stats.get(str(node)) or {}
                action = stats.get("action")
                if action is None:
                    values = [float(item) for item in self.value[node]]
                    action = self.classes[max(range(len(values)), key=values.__getitem__)]
                lines.append(
                    f"{indent}-> {action} "
                    f"[leaf={node}, n={int(stats.get('samples', 0))}, "
                    f"train_n={int(stats.get('train_samples', 0))}, "
                    f"purity={float(stats.get('purity', 0.0)):.3f}]"
                )
                return
            name = self.features[int(self.feature[node])]
            threshold = float(self.threshold[node])
            lines.append(f"{indent}if {name} <= {threshold:.6g}:")
            walk(int(self.children_left[node]), depth + 1)
            lines.append(f"{indent}else:  # {name} > {threshold:.6g}")
            walk(int(self.children_right[node]), depth + 1)

        walk(0, 0)
        return "\n".join(lines) + "\n"


def _vector_from(features: Mapping[str, Any], names: Sequence[str]) -> list[float]:
    if not isinstance(features, Mapping):
        raise TreeFeatureError("features must be a mapping")
    vector: list[float] = []
    for name in names:
        if name not in features:
            raise TreeFeatureError(f"missing structured feature {name!r}")
        raw = features[name]
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise TreeFeatureError(f"feature {name!r} must be a finite number")
        number = float(raw)
        if not math.isfinite(number):
            raise TreeFeatureError(f"feature {name!r} must be finite")
        vector.append(number)
    return vector


# -------------------------------------------------------------------- training
@dataclass
class TrainedTree:
    """A fitted tree snapshot plus its export helpers."""

    snapshot: TreeSnapshot

    @property
    def version(self) -> str:
        return self.snapshot.version

    @property
    def features(self) -> tuple[str, ...]:
        return self.snapshot.features

    @property
    def classes(self) -> tuple[str, ...]:
        return self.snapshot.classes

    @property
    def metrics(self) -> Mapping[str, Any]:
        return self.snapshot.metrics

    def predict(self, features: Mapping[str, Any]) -> TreePrediction:
        return self.snapshot.predict(features)

    def export_rules(self) -> str:
        return self.snapshot.rule_text()

    def save(self, directory: str | Path) -> dict[str, str]:
        """Write ``tree.safetensors``, ``metadata.json`` and ``rules.txt``."""
        import numpy as np
        from safetensors.numpy import save_file

        target = Path(directory)
        if target.suffix.lower() in {".pkl", ".pickle", ".joblib"}:
            raise UnsafeModelFormat("tree artifacts must be a directory, never pickle")
        target.mkdir(parents=True, exist_ok=True)
        artifact = target / TREE_ARTIFACT
        temporary = target / (TREE_ARTIFACT + ".tmp")
        save_file(
            {
                "children_left": np.asarray(self.snapshot.children_left, dtype=np.int64),
                "children_right": np.asarray(self.snapshot.children_right, dtype=np.int64),
                "feature": np.asarray(self.snapshot.feature, dtype=np.int64),
                "threshold": np.asarray(self.snapshot.threshold, dtype=np.float64),
                "value": np.asarray(self.snapshot.value, dtype=np.float64),
                "n_node_samples": np.asarray(
                    self.snapshot.n_node_samples, dtype=np.int64
                ),
            },
            str(temporary),
            metadata={"format": "safetensors", "tree_version": self.version},
        )
        os.replace(temporary, artifact)
        digest = file_sha256(artifact)
        metadata = {
            "format": "safetensors",
            "tree_version": self.version,
            "features": list(self.snapshot.features),
            "classes": list(self.snapshot.classes),
            "known_labels": list(self.snapshot.known_labels),
            "leaf_stats": {
                str(key): dict(value)
                for key, value in self.snapshot.leaf_stats.items()
            },
            "feature_ranges": {
                str(name): dict(bounds)
                for name, bounds in self.snapshot.feature_ranges.items()
            },
            "min_top_score": float(self.snapshot.min_top_score),
            "dataset": [dict(row) for row in self.snapshot.dataset],
            "metrics": dict(self.snapshot.metrics),
            "config": dict(self.snapshot.config),
            "artifact": TREE_ARTIFACT,
            "artifact_sha256": digest,
            "saved_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        (target / TREE_METADATA).write_text(
            json.dumps(metadata, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        (target / TREE_RULES).write_text(self.export_rules(), encoding="utf-8")
        return {
            "directory": str(target),
            "artifact": str(artifact),
            "metadata": str(target / TREE_METADATA),
            "rules": str(target / TREE_RULES),
            "sha256": digest,
        }

    @classmethod
    def load(cls, directory: str | Path) -> "TrainedTree":
        from safetensors.numpy import load_file

        target = Path(directory)
        if target.suffix.lower() in {".pkl", ".pickle", ".joblib"}:
            raise UnsafeModelFormat(
                "refusing to load a pickle tree artifact; safetensors only"
            )
        if target.is_file():
            if target.suffix.lower() != ".safetensors":
                raise UnsafeModelFormat(
                    f"only .safetensors tree artifacts are accepted, got {target.name!r}"
                )
            target = target.parent
        metadata_path = target / TREE_METADATA
        if not metadata_path.is_file():
            raise TreeArtifactError(f"tree metadata not found: {metadata_path}")
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise TreeArtifactError(
                f"could not read tree metadata: {exc.__class__.__name__}"
            ) from exc
        if metadata.get("format") != "safetensors":
            raise UnsafeModelFormat(
                f"tree format must be safetensors, got {metadata.get('format')!r}"
            )
        artifact = target / str(metadata.get("artifact") or TREE_ARTIFACT)
        if not artifact.is_file():
            raise TreeArtifactError(f"tree artifact not found: {artifact}")
        expected = str(metadata.get("artifact_sha256") or "")
        if expected:
            verify_sha256(artifact, expected)
        arrays = load_file(str(artifact))
        missing = {
            "children_left", "children_right", "feature", "threshold", "value",
            "n_node_samples",
        } - set(arrays)
        if missing:
            raise TreeArtifactError(
                f"tree artifact is missing arrays: {', '.join(sorted(missing))}"
            )
        classes = tuple(str(item) for item in (metadata.get("classes") or ()))
        known_labels = tuple(
            str(item) for item in (metadata.get("known_labels") or classes)
        )
        dataset = tuple(
            dict(row) for row in (metadata.get("dataset") or ())
            if isinstance(row, Mapping)
        )
        snapshot = TreeSnapshot(
            children_left=arrays["children_left"],
            children_right=arrays["children_right"],
            feature=arrays["feature"],
            threshold=arrays["threshold"],
            value=arrays["value"],
            n_node_samples=arrays["n_node_samples"],
            features=tuple(metadata.get("features") or ()),
            classes=classes,
            leaf_stats=metadata.get("leaf_stats") or {},
            version=str(metadata.get("tree_version") or ""),
            metrics=metadata.get("metrics") or {},
            config=metadata.get("config") or {},
            feature_ranges=metadata.get("feature_ranges") or {},
            min_top_score=float(metadata.get("min_top_score") or 0.0),
            known_labels=known_labels,
            dataset=dataset,
        )
        if not snapshot.features or not snapshot.classes:
            raise TreeArtifactError("tree metadata has no features or classes")
        return cls(snapshot)


def _records_from(source: Any) -> list[dict[str, Any]]:
    if hasattr(source, "for_training"):
        return list(source.for_training())
    if hasattr(source, "rows") and not isinstance(source, (list, tuple)):
        try:
            return list(source.rows())
        except TypeError:
            pass
    rows = []
    for item in source:
        if isinstance(item, Mapping):
            rows.append(dict(item))
        else:
            rows.append({
                "task_id": item.task_id,
                "ts": item.ts,
                "features": item.features,
                "action": item.action,
                "outcome": item.outcome,
                "audited": item.audited,
            })
    return rows


def _trainable(rows: Iterable[Mapping[str, Any]], features: Sequence[str]
               ) -> tuple[list[dict[str, Any]], int]:
    usable: list[dict[str, Any]] = []
    skipped = 0
    for row in rows:
        outcome = str(row.get("outcome") or "unknown")
        audited = bool(row.get("audited"))
        if not (outcome == "success" or (outcome == "unknown" and audited)):
            skipped += 1
            continue
        try:
            vector = _vector_from(row.get("features") or {}, features)
        except TreeFeatureError:
            skipped += 1
            continue
        action = str(row.get("action") or "").strip()
        if not action:
            skipped += 1
            continue
        usable.append({
            "task_id": str(row.get("task_id") or ""),
            "ts": str(row.get("ts") or ""),
            "features": dict(row.get("features") or {}),
            "action": action,
            "outcome": outcome,
            "audited": audited,
            "audit_sampled": bool(row.get("audit_sampled")),
            "vector": vector,
        })
    return usable, skipped


def _import_decision_tree():
    """Import the sklearn tree, retrying a transient Windows DLL scan.

    Some managed Windows hosts block a freshly written extension DLL the first
    time it is mapped, then allow it after the scanner finishes. The retry only
    handles that specific message; a genuinely missing package still fails.
    """
    last: Exception | None = None
    for attempt in range(4):
        try:
            from sklearn.tree import DecisionTreeClassifier
            return DecisionTreeClassifier
        except ImportError as exc:
            last = exc
            transient = "Application Control policy has blocked" in str(exc)
            if not transient or attempt == 3:
                break
            time.sleep(0.5)
    raise TreeTrainingError(
        "scikit-learn is required to train the decision tree"
    ) from last


def train_tree(source: Any, config: TreeConfig | None = None, *,
               version: str | None = None) -> TrainedTree:
    """Fit a ``DecisionTreeClassifier`` from logged, structured rows."""
    cfg = config or TreeConfig()
    rows = _records_from(source)
    usable, skipped = _trainable(rows, cfg.features)
    usable.sort(key=lambda item: item["ts"])
    if len(usable) < max(4, 2 * int(cfg.min_samples_leaf)):
        raise TreeTrainingError(
            f"not enough usable rows ({len(usable)}); need at least "
            f"{max(4, 2 * int(cfg.min_samples_leaf))} and more than one class"
        )
    actions = {item["action"] for item in usable}
    if len(actions) < 2:
        raise TreeTrainingError("training rows contain only one action class")

    DecisionTreeClassifier = _import_decision_tree()

    train_count = int(len(usable) * float(cfg.train_fraction))
    train_count = max(1, min(len(usable) - 1, train_count))
    train_rows = usable[:train_count]
    val_rows = usable[train_count:]
    if train_rows[-1]["ts"] > val_rows[0]["ts"]:
        raise TreeTrainingError("time-ordered split failed")

    x_train = [item["vector"] for item in train_rows]
    y_train = [item["action"] for item in train_rows]
    x_val = [item["vector"] for item in val_rows]
    y_val = [item["action"] for item in val_rows]

    model = DecisionTreeClassifier(
        max_depth=int(cfg.max_depth),
        min_samples_leaf=int(cfg.min_samples_leaf),
        random_state=int(cfg.random_state),
        criterion="gini",
    )
    model.fit(x_train, y_train)

    tree = model.tree_
    classes = tuple(str(item) for item in model.classes_)
    values = tree.value[:, 0, :]  # shape (nodes, classes)

    # Leaf evidence is measured on the validation split only. The training
    # counts stay available as train_n / train_top_score for the rules and the
    # novelty floor, but they never satisfy a purity threshold.
    train_leaves = model.apply(x_train)
    train_counts: dict[int, Counter[str]] = {}
    for leaf, action in zip(train_leaves, y_train):
        train_counts.setdefault(int(leaf), Counter())[action] += 1

    val_leaves = model.apply(x_val)
    val_counts: dict[int, dict[str, int]] = {}
    for leaf, expected, actual in zip(val_leaves, y_val, model.predict(x_val)):
        entry = val_counts.setdefault(int(leaf), {"samples": 0, "correct": 0})
        entry["samples"] += 1
        entry["correct"] += 1 if expected == actual else 0

    leaf_stats: dict[str, dict[str, Any]] = {}
    train_confidences: list[float] = []
    for leaf in sorted(set(train_counts) | set(val_counts)):
        node_values = [float(item) for item in values[leaf]]
        node_total = sum(node_values)
        if node_total <= 0 or not classes:
            continue
        best = max(range(len(node_values)), key=node_values.__getitem__)
        action = classes[best] if best < len(classes) else f"class_{best}"
        confidence = node_values[best] / node_total
        counter = train_counts.get(leaf) or Counter()
        evidence = val_counts.get(leaf) or {"samples": 0, "correct": 0}
        train_confidences.append(confidence)
        leaf_stats[str(leaf)] = {
            "samples": int(evidence["samples"]),
            "correct": int(evidence["correct"]),
            "purity": round(
                wilson_lower_bound(evidence["correct"], evidence["samples"]), 6
            ),
            "train_samples": int(sum(counter.values())),
            "train_top_score": round(confidence, 6),
            "action": action,
        }
    min_top_score = min(train_confidences) if train_confidences else 0.0

    # The range covers every row this artifact was built from (fit + validation),
    # not only the fit split: with a time-ordered split the newest values are by
    # construction absent from the fit half, and flagging every new frame would
    # make the tree useless instead of cautious.
    feature_ranges: dict[str, dict[str, float]] = {}
    for index, name in enumerate(cfg.features):
        column = [float(item["vector"][index]) for item in usable]
        feature_ranges[name] = {"min": min(column), "max": max(column)}

    train_pred = model.predict(x_train)
    val_pred = model.predict(x_val)
    train_correct = sum(1 for a, b in zip(train_pred, y_train) if a == b)
    val_correct = sum(1 for a, b in zip(val_pred, y_val) if a == b)
    majority = Counter(y_train).most_common(1)[0][0]
    majority_val = sum(1 for item in y_val if item == majority)
    metrics = {
        "train_rows": len(train_rows),
        "val_rows": len(val_rows),
        "skipped_rows": skipped,
        "train_accuracy": round(train_correct / len(train_rows), 6),
        "val_accuracy": round(val_correct / len(val_rows), 6),
        "val_majority_baseline": round(majority_val / len(val_rows), 6),
        "dataset_start": train_rows[0]["ts"] or None,
        "dataset_end": val_rows[-1]["ts"] or None,
        "classes": list(classes),
        "leaf_confidence": "95% Wilson lower bound on validation rows",
        "min_train_top_score": round(min_top_score, 6),
    }

    if version:
        tree_version = str(version)
    elif cfg.version:
        tree_version = str(cfg.version)
    else:
        digest = hashlib.sha256()
        digest.update(json.dumps(cfg.to_mapping(), sort_keys=True).encode("utf-8"))
        for item in usable:
            digest.update(item["ts"].encode("utf-8"))
            digest.update(
                json.dumps(item["vector"], separators=(",", ":")).encode("utf-8")
            )
            digest.update(item["action"].encode("utf-8"))
        tree_version = "tree-" + digest.hexdigest()[:12]

    dataset = tuple(
        {key: value for key, value in item.items() if key != "vector"}
        for item in usable
    )

    snapshot = TreeSnapshot(
        children_left=tree.children_left.copy(),
        children_right=tree.children_right.copy(),
        feature=tree.feature.copy(),
        threshold=tree.threshold.copy(),
        value=values.copy(),
        n_node_samples=tree.n_node_samples.copy(),
        features=cfg.features,
        classes=classes,
        leaf_stats=leaf_stats,
        version=tree_version,
        metrics=metrics,
        config=cfg.to_mapping(),
        feature_ranges=feature_ranges,
        min_top_score=min_top_score,
        known_labels=classes,
        dataset=dataset,
    )
    return TrainedTree(snapshot)


def retrain_tree(source: Any, previous: TrainedTree | None = None,
                 config: TreeConfig | None = None, *,
                 version: str | None = None) -> TrainedTree:
    """Retrain on the old dataset plus new log rows and score the audits.

    The saved artifact carries a snapshot of the rows it trained on. Retraining
    merges that snapshot with the current log rows (a log row with the same
    ``task_id`` wins, so a row whose outcome was later labelled replaces its
    older copy) and fits a new tree on the union. ``metrics["retrain"]``
    records how many rows came from each side, and ``metrics["audit_accuracy"]``
    evaluates the new tree on audited rows that carry a supervised outcome
    (``outcome="success"``); with no such row it is ``None`` rather than an
    invented number.
    """
    if previous is not None:
        cfg = config or TreeConfig.from_mapping(previous.snapshot.config or None)
    else:
        cfg = config or TreeConfig()

    prior_rows = [
        dict(row) for row in (previous.snapshot.dataset if previous else ())
    ]
    merged: dict[str, dict[str, Any]] = {}
    for index, row in enumerate(prior_rows):
        merged[str(row.get("task_id") or f"prior-{index}")] = row
    prior_keys = set(merged)

    new_rows = 0
    for index, row in enumerate(_records_from(source)):
        key = str(row.get("task_id") or f"new-{index}")
        if key not in prior_keys:
            new_rows += 1
        merged[key] = dict(row)

    tree = train_tree(list(merged.values()), cfg, version=version)

    audit_rows = [
        row for row in merged.values()
        if (bool(row.get("audited")) or bool(row.get("audit_sampled")))
        and str(row.get("outcome") or "") == "success"
    ]
    audit_correct = 0
    for row in audit_rows:
        try:
            prediction = tree.predict(dict(row.get("features") or {}))
        except TreeFeatureError:
            continue
        if prediction.action == str(row.get("action") or ""):
            audit_correct += 1

    metrics = dict(tree.metrics)
    metrics["retrain"] = {
        "previous_dataset_rows": len(prior_rows),
        "new_rows": new_rows,
        "combined_rows": len(merged),
        "skipped_rows": int(metrics.get("skipped_rows") or 0),
        "method": (
            "previous artifact dataset + new log rows, duplicate task_id "
            "rows replaced by the newer log row"
        ),
    }
    metrics["audit_eval_rows"] = len(audit_rows)
    metrics["audit_accuracy"] = (
        round(audit_correct / len(audit_rows), 6) if audit_rows else None
    )
    return TrainedTree(replace(tree.snapshot, metrics=metrics))


# ---------------------------------------------------------------- drift/cascade
class DriftMonitor:
    """Sliding-window disagreement monitor that can disable the tree."""

    def __init__(self, window: int = 50, threshold: float = 0.25):
        if int(window) < 1:
            raise ValueError("window must be at least 1")
        if not 0.0 <= float(threshold) <= 1.0:
            raise ValueError("threshold must be between 0 and 1")
        self.window = int(window)
        self.threshold = float(threshold)
        self._outcomes: deque[bool] = deque(maxlen=int(window))
        self.disabled = False
        self.disabled_reason = ""
        self.disabled_at: str | None = None

    @property
    def samples(self) -> int:
        return len(self._outcomes)

    @property
    def disagreement_rate(self) -> float | None:
        if not self._outcomes:
            return None
        return sum(1 for agreed in self._outcomes if not agreed) / len(self._outcomes)

    def record(self, agreement: bool) -> bool:
        """Record one comparison; return True when this sample disabled the tree."""
        if self.disabled:
            return False
        self._outcomes.append(bool(agreement))
        if len(self._outcomes) < self.window:
            return False
        rate = self.disagreement_rate or 0.0
        if rate > self.threshold:
            self.disable(
                f"disagreement {rate:.3f} > {self.threshold:.3f} over "
                f"{len(self._outcomes)} audits"
            )
            return True
        return False

    def disable(self, reason: str) -> None:
        self.disabled = True
        self.disabled_reason = str(reason)
        self.disabled_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def reset(self) -> None:
        self._outcomes.clear()
        self.disabled = False
        self.disabled_reason = ""
        self.disabled_at = None

    def status(self) -> dict[str, Any]:
        return {
            "disabled": self.disabled,
            "reason": self.disabled_reason,
            "disabled_at": self.disabled_at,
            "window": self.window,
            "samples": self.samples,
            "disagreement_rate": self.disagreement_rate,
            "threshold": self.threshold,
        }


@dataclass
class CascadeDecision:
    """The cascade's choice before the safety gate runs."""

    decider: str
    action: str
    confidence: float
    reason: str
    tree_version: str | None = None
    leaf_id: int | None = None
    leaf_purity: float | None = None
    leaf_samples: int | None = None
    agent: AgentDecision | None = None
    audited: bool = False
    audit_sampled: bool = False
    audit_action: str | None = None
    agreement: bool | None = None
    shadow: bool = False
    shadow_action: str | None = None
    explanation: str = ""

    @property
    def tokens_in(self) -> int:
        return int(self.agent.tokens_in) if self.agent else 0

    @property
    def tokens_out(self) -> int:
        return int(self.agent.tokens_out) if self.agent else 0

    @property
    def cost(self) -> float:
        return float(self.agent.cost) if self.agent else 0.0

    @property
    def agent_latency_ms(self) -> float:
        return float(self.agent.latency_ms) if self.agent else 0.0


class CascadeRouter:
    """Tree first when its leaf evidence passes; agent otherwise."""

    def __init__(self, tree: TrainedTree | None, agent: DecisionAgent, *,
                 config: TreeConfig | None = None,
                 drift: DriftMonitor | None = None,
                 audit_fraction: float | None = None,
                 shadow_mode: bool | None = None,
                 action_to_label: Mapping[str, str] | None = None,
                 audit_seed: str = "phase8"):
        self.tree = tree
        self.agent = agent
        self.config = config or TreeConfig()
        self.audit_fraction = (
            float(self.config.audit_fraction)
            if audit_fraction is None else float(audit_fraction)
        )
        if not 0.0 <= self.audit_fraction <= 1.0:
            raise ValueError("audit_fraction must be between 0 and 1")
        self.shadow_mode = (
            bool(self.config.shadow_mode) if shadow_mode is None else bool(shadow_mode)
        )
        self.drift = drift or DriftMonitor(
            self.config.drift_window, self.config.drift_disagreement_threshold
        )
        self.action_to_label = dict(DEFAULT_ACTION_LABEL)
        if action_to_label:
            self.action_to_label.update(action_to_label)
        self.audit_seed = str(audit_seed)
        # Random, seeded sampling: the seed makes a run reproducible, but the
        # draw is not a hash of the task id, so retries are independent samples
        # and a slow task cannot be deterministically audited or skipped.
        self._audit_rng = random.Random(self.audit_seed)

    # ------------------------------------------------------------------ helpers
    def _audit_selected(self) -> bool:
        if self.audit_fraction <= 0.0:
            return False
        if self.audit_fraction >= 1.0:
            return True
        return self._audit_rng.random() < self.audit_fraction

    def _call_agent(self, features: Mapping[str, Any],
                    task_id: str | None) -> AgentDecision:
        decision = self.agent.decide(features, task_id=task_id)
        if not isinstance(decision, AgentDecision):
            raise TypeError("agent.decide must return an AgentDecision")
        return decision

    def status(self) -> dict[str, Any]:
        return {
            "tree_version": self.tree.version if self.tree else None,
            "tree_available": self.tree is not None,
            "shadow_mode": self.shadow_mode,
            "audit_fraction": self.audit_fraction,
            "audit_seed": self.audit_seed,
            "drift": self.drift.status(),
        }

    # ------------------------------------------------------------------- decide
    def decide(self, features: Mapping[str, Any], *,
               task_id: str | None = None) -> CascadeDecision:
        tree_pred = None
        tree_error = ""
        if self.tree is not None and not self.drift.disabled:
            try:
                tree_pred = self.tree.predict(features)
            except TreeFeatureError as exc:
                tree_error = str(exc)

        # Shadow mode: the tree predicts but never acts. The agent's answer is
        # the decision, and agreement is logged for later promotion.
        if self.shadow_mode and self.tree is not None:
            agent = self._call_agent(features, task_id)
            agreement = None
            if tree_pred is not None:
                agreement = agent.action == tree_pred.action
                self.drift.record(agreement)
            explanation = (
                f"shadow: agent acted {agent.action}; tree predicted "
                f"{tree_pred.action if tree_pred else 'unavailable'}"
            )
            return CascadeDecision(
                decider="agent",
                action=agent.action,
                confidence=agent.confidence,
                reason="shadow_mode",
                tree_version=self.tree.version,
                leaf_id=tree_pred.leaf_id if tree_pred else None,
                leaf_purity=tree_pred.purity if tree_pred else None,
                leaf_samples=tree_pred.samples if tree_pred else None,
                agent=agent,
                audited=tree_pred is not None,
                audit_action=tree_pred.action if tree_pred else None,
                agreement=agreement,
                shadow=True,
                shadow_action=tree_pred.action if tree_pred else None,
                explanation=explanation,
            )

        escalate_reason = ""
        if tree_pred is None:
            if self.drift.disabled:
                escalate_reason = f"tree_disabled: {self.drift.disabled_reason}"
            else:
                escalate_reason = f"tree_unavailable: {tree_error or 'no tree'}"
        elif tree_pred.novelty:
            escalate_reason = "novel_input: " + "; ".join(tree_pred.novelty)
        else:
            thresholds = self.config.thresholds_for(tree_pred.action)
            if not tree_pred.passes(thresholds):
                if tree_pred.purity < float(thresholds["min_purity"]):
                    escalate_reason = (
                        f"low_purity: wilson_lower={tree_pred.purity:.3f} < "
                        f"{float(thresholds['min_purity']):.3f}"
                    )
                else:
                    escalate_reason = (
                        f"low_support: {tree_pred.samples} < "
                        f"{int(thresholds['min_samples'])}"
                    )

        if escalate_reason:
            agent = self._call_agent(features, task_id)
            return CascadeDecision(
                decider="agent",
                action=agent.action,
                confidence=agent.confidence,
                reason=escalate_reason,
                tree_version=self.tree.version if self.tree else None,
                leaf_id=tree_pred.leaf_id if tree_pred else None,
                leaf_purity=tree_pred.purity if tree_pred else None,
                leaf_samples=tree_pred.samples if tree_pred else None,
                agent=agent,
                explanation=f"escalated to agent ({escalate_reason})",
            )

        assert tree_pred is not None  # narrowed: no escalate_reason means tree
        thresholds = self.config.thresholds_for(tree_pred.action)
        audit_sampled = self._audit_selected()
        audited = audit_sampled
        agent = self._call_agent(features, task_id) if audited else None
        agreement = None
        if agent is not None:
            agreement = agent.action == tree_pred.action
            if not agreement:
                disabled = self.drift.record(agreement)
                if disabled:
                    self.drift.disabled = True
            else:
                self.drift.record(agreement)
        explanation = (
            f"tree {self.tree.version if self.tree else ''} leaf {tree_pred.leaf_id} "
            f"wilson_lower={tree_pred.purity:.3f} val_n={tree_pred.samples} "
            f">= {tree_pred.action}(purity={float(thresholds['min_purity']):.3f}, "
            f"n={int(thresholds['min_samples'])})"
        )
        if agent is not None:
            explanation += f"; audited -> agent {agent.action}"
        return CascadeDecision(
            decider="tree",
            action=tree_pred.action,
            confidence=tree_pred.confidence,
            reason="tree_leaf_passed",
            tree_version=self.tree.version if self.tree else None,
            leaf_id=tree_pred.leaf_id,
            leaf_purity=tree_pred.purity,
            leaf_samples=tree_pred.samples,
            agent=agent,
            audited=audited,
            audit_sampled=audit_sampled,
            audit_action=agent.action if agent is not None else None,
            agreement=agreement,
            explanation=explanation,
        )

    # -------------------------------------------------------------- gate/actuate
    def apply(self, decision: CascadeDecision, grip: Any, task_id: str,
              *, frame_timestamp: str | float = "", deadline: float = 0.0,
              now: float | None = None) -> Any:
        """Run the existing gate/claim and return its ``GripOutcome``.

        ``grip`` is an :class:`edgegrip.actuator.grip.ActuationGrip` (or anything with
        the same ``try_apply`` signature). The cascade never talks to the
        actuator directly.
        """
        label = self.action_to_label.get(decision.action, "unknown")
        return grip.try_apply(
            task_id,
            label,
            frame_timestamp,
            deadline,
            now=now,
            score=decision.confidence,
        )

    def run(self, grip: Any, task_id: str, features: Mapping[str, Any], *,
            frame_timestamp: str | float = "", deadline: float = 0.0,
            now: float | None = None,
            log: Any = None, model_version: str | None = None,
            ts: str | None = None,
            image_bytes: bytes | None = None) -> tuple[CascadeDecision, Any, int | None]:
        """Decide, pass through the safety gate, then write the decision row."""
        decision = self.decide(features, task_id=task_id)
        outcome = self.apply(
            decision, grip, task_id, frame_timestamp=frame_timestamp,
            deadline=deadline, now=now,
        )
        gate_result = str(getattr(outcome, "reason", "not_gated"))
        applied_action = getattr(outcome, "action", None) or decision.action
        row_id = None
        if log is not None:
            row_id = log.append(
                task_id=task_id,
                ts=ts,
                model_version=model_version,
                decider=decision.decider,
                tree_version=decision.tree_version,
                leaf_id=decision.leaf_id,
                features=dict(features),
                action=applied_action,
                confidence=decision.confidence,
                gate_result=gate_result,
                latency_ms=decision.agent_latency_ms or None,
                tokens_in=decision.tokens_in,
                tokens_out=decision.tokens_out,
                cost=decision.cost,
                outcome="unknown",
                explanation=decision.explanation,
                audited=decision.audited,
                audit_sampled=decision.audit_sampled,
                audit_action=decision.audit_action,
                agreement=decision.agreement,
                image_bytes=image_bytes,
            )
        return decision, outcome, row_id


# ---------------------------------------------------------------- savings report
def _query_rows(source: Any, where: str = "", params: Iterable[Any] = ()) -> list[dict[str, Any]]:
    if hasattr(source, "rows"):
        return list(source.rows(where=where, params=params))
    rows = []
    for item in source:
        if isinstance(item, Mapping):
            rows.append(dict(item))
        else:
            rows.append({
                "task_id": item.task_id,
                "ts": item.ts,
                "decider": item.decider,
                "tokens_in": item.tokens_in,
                "tokens_out": item.tokens_out,
                "cost": item.cost,
                "audited": item.audited,
                "agreement": item.agreement,
                "outcome": item.outcome,
            })
    if where.strip() in {"decider='tree'", 'decider="tree"'}:
        rows = [row for row in rows if row.get("decider") == "tree"]
    return rows


def build_savings_report(source: Any) -> dict[str, Any]:
    """Savings from tree-handled rows, using only measured audit values.

    For every audited tree-handled task the log carries the agent's actual
    ``tokens_in``, ``tokens_out`` and ``cost``. The report averages those
    measured values and multiplies by the tree-handled tasks that did **not**
    call the agent (``tree_handled - audit_count``). When no audit exists there
    is no measured basis, so the avoided amounts are reported as 0 with
    ``insufficient_data=True`` rather than an invented estimate.
    """
    tree_rows = _query_rows(source, where="decider='tree'")
    audited = [row for row in tree_rows if bool(row.get("audited"))]
    disagreements = [
        row for row in audited if row.get("agreement") is not None
        and not bool(row.get("agreement"))
    ]
    audit_count = len(audited)
    measured_tokens = sum(
        int(row.get("tokens_in") or 0) + int(row.get("tokens_out") or 0)
        for row in audited
    )
    measured_cost = sum(float(row.get("cost") or 0.0) for row in audited)
    mean_tokens = measured_tokens / audit_count if audit_count else 0.0
    mean_cost = measured_cost / audit_count if audit_count else 0.0
    avoided_calls = max(0, len(tree_rows) - audit_count)
    tokens_avoided = int(round(avoided_calls * mean_tokens)) if audit_count else 0
    cost_avoided = round(avoided_calls * mean_cost, 6) if audit_count else 0.0
    timestamps = sorted(str(row.get("ts")) for row in tree_rows if row.get("ts"))
    return {
        "tree_handled": len(tree_rows),
        "audit_count": audit_count,
        "agent_calls_avoided": avoided_calls,
        "measured_audit_tokens": measured_tokens,
        "measured_audit_cost": round(measured_cost, 6),
        "mean_agent_tokens_per_audit": round(mean_tokens, 6),
        "mean_agent_cost_per_audit": round(mean_cost, 6),
        "tokens_avoided": tokens_avoided,
        "cost_avoided": cost_avoided,
        "disagreements": len(disagreements),
        "disagreement_rate": round(len(disagreements) / audit_count, 6)
        if audit_count else 0.0,
        "dataset_start": timestamps[0] if timestamps else None,
        "dataset_end": timestamps[-1] if timestamps else None,
        "method": (
            "measured audited agent tokens/cost x tree-handled tasks without "
            "an agent call"
        ),
        "insufficient_data": audit_count == 0,
    }


# --------------------------------------------------------------------------- CLI
def _open_log(path: str | Path):
    from edgegrip.decisions.log import DecisionLog

    return DecisionLog(path)


def _cmd_train(args: argparse.Namespace) -> dict[str, Any]:
    config = TreeConfig.from_file(args.config) if args.config else TreeConfig()
    tree = train_tree(_open_log(args.log), config, version=args.version)
    saved = tree.save(args.out)
    return {"ok": True, "version": tree.version, "metrics": dict(tree.metrics),
            **saved}


def _cmd_export(args: argparse.Namespace) -> dict[str, Any]:
    tree = TrainedTree.load(args.tree)
    text = tree.export_rules()
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    return {"ok": True, "version": tree.version, "rules": text}


def _cmd_savings(args: argparse.Namespace) -> dict[str, Any]:
    return {"ok": True, **build_savings_report(_open_log(args.log))}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m edgegrip.decisions.tree")
    sub = parser.add_subparsers(dest="command", required=True)

    train = sub.add_parser("train", help="train and save a tree from the decision log")
    train.add_argument("--log", required=True)
    train.add_argument("--out", required=True)
    train.add_argument("--config", default=str(DEFAULT_TREE_CONFIG))
    train.add_argument("--version", default=None)
    train.set_defaults(func=_cmd_train)

    export = sub.add_parser("export", help="print or write the rules of a saved tree")
    export.add_argument("--tree", required=True)
    export.add_argument("--out", default=None)
    export.set_defaults(func=_cmd_export)

    savings = sub.add_parser("savings", help="tree vs agent savings report")
    savings.add_argument("--log", required=True)
    savings.set_defaults(func=_cmd_savings)

    args = parser.parse_args(argv)
    try:
        result = args.func(args)
    except (ValueError, OSError, UnsafeModelFormat) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

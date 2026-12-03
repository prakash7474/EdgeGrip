"""TC8.9–TC8.15 — tree training/export, cascade, shadow, audit, drift, savings."""

from __future__ import annotations

import json
import pickle
from pathlib import Path

import pytest

import edgegrip.decisions.tree as tree_module
from edgegrip.actuator.grip import ActuationGrip
from edgegrip.actuator.log import ActuationLog
from edgegrip.actuator.policy import Policy
from edgegrip.actuator.stub import StubActuator
from edgegrip.decisions.agent import AgentDecision, DeterministicFakeAgent
from edgegrip.decisions.log import DecisionLog
from edgegrip.decisions.tree import (
    CascadeRouter,
    TrainedTree,
    TreeConfig,
    build_savings_report,
    retrain_tree,
    train_tree,
)
from edgegrip.models.registry import UnsafeModelFormat
from edgegrip.conflict.store import DecisionGate
from tests.phase8.helpers import ambiguous_rows, tree_rows

FEATURES = ("score", "area_px")
TREE_FILE = Path(tree_module.__file__)


def clean_tree_config(**overrides):
    values = dict(
        features=FEATURES,
        max_depth=3,
        min_samples_leaf=10,
        train_fraction=0.8,
        default_min_purity=0.90,
        default_min_samples=5,
        action_thresholds={
            "grip": {"min_purity": 0.97, "min_samples": 12},
            "hold": {"min_purity": 0.90, "min_samples": 5},
        },
    )
    values.update(overrides)
    return TreeConfig(**values)


def ambiguous_tree_config(**overrides):
    values = dict(
        features=FEATURES,
        max_depth=2,
        min_samples_leaf=2,
        default_min_purity=0.90,
        default_min_samples=2,
        action_thresholds={
            "grip": {"min_purity": 0.97, "min_samples": 3},
            "hold": {"min_purity": 0.90, "min_samples": 2},
        },
    )
    values.update(overrides)
    return TreeConfig(**values)


def grip_features(score: float = 0.95) -> dict[str, float]:
    return {"score": score, "area_px": 100.0}


def make_grip(tmp_path) -> tuple[ActuationGrip, StubActuator, ActuationLog]:
    actuator = StubActuator()
    actuation_log = ActuationLog(tmp_path / "actuation.db")
    grip = ActuationGrip(
        DecisionGate(tmp_path / "gate.db"), Policy(), actuator, actuation_log
    )
    return grip, actuator, actuation_log


def test_tc8_9_tree_trains_exports_rules_and_reloads_from_safetensors(tmp_path):
    config = clean_tree_config()
    tree = train_tree(tree_rows(), config)
    assert tree.version.startswith("tree-")
    assert tree.metrics["train_rows"] > 0
    assert tree.metrics["val_rows"] > 0
    assert tree.metrics["dataset_start"] < tree.metrics["dataset_end"]

    rules = tree.export_rules()
    assert "if " in rules
    assert "-> grip" in rules
    assert "purity=" in rules

    saved = tree.save(tmp_path / "tree")
    assert (tmp_path / "tree" / "tree.safetensors").is_file()
    assert (tmp_path / "tree" / "rules.txt").is_file()
    assert not list((tmp_path / "tree").glob("*.pkl"))

    loaded = TrainedTree.load(tmp_path / "tree")
    assert loaded.version == tree.version
    first = tree.predict(grip_features())
    second = loaded.predict(grip_features())
    assert first.action == second.action == "grip"
    assert first.leaf_id == second.leaf_id
    metadata = json.loads((tmp_path / "tree" / "metadata.json").read_text())
    assert metadata["format"] == "safetensors"
    assert metadata["artifact_sha256"] == saved["sha256"]

    with pytest.raises(UnsafeModelFormat):
        TrainedTree.load(tmp_path / "tree.pkl")
    with pytest.raises(ValueError):
        TreeConfig.from_mapping({"features": ["image"]})


def test_tc8_10_low_confidence_cases_escalate_to_the_agent():
    config = ambiguous_tree_config()
    tree = train_tree(ambiguous_rows(), config)
    prediction = tree.predict({"score": 0.5, "area_px": 50.0})
    assert prediction.purity < 0.9
    # Leaf support is the validation split's count (20% of 40 rows), and the
    # purity above is the Wilson lower bound over those rows.
    assert prediction.samples == 8

    agent = DeterministicFakeAgent()
    cascade = CascadeRouter(tree, agent, config=config, audit_fraction=0.0)
    decision = cascade.decide({"score": 0.5, "area_px": 50.0}, task_id="low-1")
    assert decision.decider == "agent"
    assert "low_purity" in decision.reason
    assert agent.call_count == 1
    assert decision.action == "hold"

    # Grip is stricter than the other actions.
    assert config.thresholds_for("grip")["min_purity"] > \
        config.thresholds_for("hold")["min_purity"]
    assert config.thresholds_for("grip")["min_samples"] > \
        config.thresholds_for("hold")["min_samples"]


def test_tc8_11_both_cascade_paths_use_the_gate_and_claim_before_send(tmp_path):
    config = clean_tree_config()
    tree = train_tree(tree_rows(), config)
    agent = DeterministicFakeAgent()
    cascade = CascadeRouter(tree, agent, config=config, audit_fraction=0.0)
    log = DecisionLog(tmp_path / "decisions.db")
    grip, actuator, actuation_log = make_grip(tmp_path)

    decision, outcome, row_id = cascade.run(
        grip, "task-grip", grip_features(), log=log
    )
    assert decision.decider == "tree"
    assert outcome.action == "grip" and outcome.applied
    assert len(actuator.calls) == 1
    assert actuation_log.get("task-grip") is not None
    row = log.rows()[0]
    assert row["gate_result"] == "actuated"
    assert row["action"] == "grip"
    assert row_id == row["id"]

    # A repeated delivery from a fresh process (fresh applied_ids, same
    # actuation log) is stopped by the claim-before-send row.
    fresh_grip = ActuationGrip(
        DecisionGate(tmp_path / "gate-fresh.db"), Policy(), actuator, actuation_log
    )
    _decision, repeated, _ = cascade.run(
        fresh_grip, "task-grip", grip_features(), log=log
    )
    assert repeated.reason == "action_already_logged"
    assert len(actuator.calls) == 1

    # The agent path runs through the same gate and claim.
    agent_only = CascadeRouter(None, agent, config=config, audit_fraction=0.0)
    agent_decision, agent_outcome, _ = agent_only.run(
        grip, "task-agent", grip_features(), log=log
    )
    assert agent_decision.decider == "agent"
    assert agent_outcome.action == "grip"
    assert len(actuator.calls) == 2
    assert log.rows()[-1]["decider"] == "agent"


def test_tc8_12_shadow_mode_predicts_but_never_acts(tmp_path):
    config = clean_tree_config()
    tree = train_tree(tree_rows(), config)
    agent = DeterministicFakeAgent(
        scripted=[AgentDecision(action="hold", confidence=0.91)]
    )
    cascade = CascadeRouter(tree, agent, config=config, shadow_mode=True,
                            audit_fraction=0.0)
    decision = cascade.decide(grip_features(), task_id="shadow-1")
    assert decision.decider == "agent"
    assert decision.shadow is True
    assert decision.shadow_action == "grip"
    assert decision.action == "hold"
    assert decision.agreement is False
    assert agent.call_count == 1

    grip, actuator, _log = make_grip(tmp_path)
    outcome = cascade.apply(decision, grip, "shadow-1")
    assert outcome.action == "hold"
    assert actuator.calls == []


def test_tc8_13_audit_sampling_sends_tree_handled_tasks_to_the_agent(tmp_path):
    config = clean_tree_config()
    tree = train_tree(tree_rows(), config)
    agent = DeterministicFakeAgent()
    cascade = CascadeRouter(tree, agent, config=config, audit_fraction=1.0)
    log = DecisionLog(tmp_path / "audit.db")
    grip, actuator, _ = make_grip(tmp_path)

    decisions = []
    for index in range(3):
        decision, outcome, _ = cascade.run(
            grip, f"audit-{index}", grip_features(), log=log
        )
        assert outcome.action == "grip"
        decisions.append(decision)
    assert agent.call_count == 3
    assert all(item.decider == "tree" and item.audited for item in decisions)
    assert all(item.agreement is True for item in decisions)
    rows = log.rows()
    assert len(rows) == 3
    assert all(row["audited"] for row in rows)
    assert all(row["tokens_in"] == 120 and row["tokens_out"] == 24 for row in rows)

    silent_agent = DeterministicFakeAgent()
    silent = CascadeRouter(tree, silent_agent, config=config, audit_fraction=0.0)
    decision = silent.decide(grip_features(), task_id="no-audit")
    assert decision.decider == "tree" and decision.audited is False
    assert silent_agent.call_count == 0


def test_tc8_14_drift_auto_disables_the_tree():
    config = clean_tree_config(
        audit_fraction=1.0,
        drift_window=3,
        drift_disagreement_threshold=0.25,
    )
    tree = train_tree(tree_rows(), config)
    disagree = AgentDecision(action="release", confidence=0.9)
    agent = DeterministicFakeAgent(scripted=[disagree] * 4)
    cascade = CascadeRouter(tree, agent, config=config)

    for index in range(3):
        decision = cascade.decide(grip_features(), task_id=f"drift-{index}")
        assert decision.decider == "tree"
    assert cascade.drift.disabled is True
    assert cascade.drift.disagreement_rate == 1.0

    after = cascade.decide(grip_features(), task_id="drift-after")
    assert after.decider == "agent"
    assert "tree_disabled" in after.reason
    assert agent.call_count == 4


def test_tc8_15_savings_report_matches_a_hand_computed_example(tmp_path):
    log = DecisionLog(tmp_path / "savings.db")
    for index in range(8):
        log.append(
            task_id=f"tree-{index}",
            ts=f"2026-04-{index + 1:02d}T10:00:00Z",
            decider="tree",
            action="grip",
            features={"score": 0.9},
            audited=False,
        )
    for index in range(2):
        log.append(
            task_id=f"audit-{index}",
            ts=f"2026-04-{index + 20:02d}T10:00:00Z",
            decider="tree",
            action="grip",
            features={"score": 0.9},
            audited=True,
            audit_action="grip",
            agreement=True,
            tokens_in=120,
            tokens_out=24,
            cost=0.0012,
        )

    report = build_savings_report(log)
    # 8 tree-only tasks + 2 audited tasks; measured audit mean is 144 tokens
    # and 0.0012 cost; 8 avoided calls x those measured means.
    assert report["tree_handled"] == 10
    assert report["audit_count"] == 2
    assert report["agent_calls_avoided"] == 8
    assert report["mean_agent_tokens_per_audit"] == 144
    assert report["tokens_avoided"] == 8 * 144 == 1152
    assert report["mean_agent_cost_per_audit"] == 0.0012
    assert report["cost_avoided"] == 0.0096
    assert report["disagreements"] == 0
    assert report["disagreement_rate"] == 0.0
    assert report["dataset_start"] == "2026-04-01T10:00:00Z"
    assert report["dataset_end"] == "2026-04-21T10:00:00Z"
    assert report["insufficient_data"] is False

    # With no audit there is no measured basis, so no number is invented.
    bare = DecisionLog(tmp_path / "bare.db")
    for index in range(3):
        bare.append(task_id=f"bare-{index}", ts=f"2026-05-0{index + 1}T10:00:00Z",
                    decider="tree", action="grip", features={})
    bare_report = build_savings_report(bare)
    assert bare_report["tree_handled"] == 3
    assert bare_report["audit_count"] == 0
    assert bare_report["tokens_avoided"] == 0
    assert bare_report["cost_avoided"] == 0
    assert bare_report["insufficient_data"] is True


def test_tc8_23_pure_leaf_with_three_validation_samples_escalates():
    # A leaf that is 3-for-3 looks perfect but the Wilson lower bound is about
    # 0.44, so it must not drive a grip. Support is set low on purpose so the
    # escalation is caused by the confidence bound, not by the sample count.
    config = clean_tree_config(
        train_fraction=0.95,
        default_min_samples=1,
        action_thresholds={
            "grip": {"min_purity": 0.97, "min_samples": 1},
            "hold": {"min_purity": 0.90, "min_samples": 1},
        },
    )
    tree = train_tree(tree_rows(60), config)
    prediction = tree.predict(grip_features(score=0.8))
    assert prediction.action == "grip"
    assert prediction.samples == 3
    assert prediction.confidence == 1.0          # pure in the fit split
    assert prediction.purity < 0.5               # Wilson bound of 3/3
    assert prediction.samples >= int(
        config.thresholds_for("grip")["min_samples"]
    )

    agent = DeterministicFakeAgent()
    cascade = CascadeRouter(tree, agent, config=config, audit_fraction=0.0)
    decision = cascade.decide(grip_features(score=0.8), task_id="three-samples")
    assert decision.decider == "agent"
    assert "low_purity" in decision.reason
    assert agent.call_count == 1


def test_tc8_24_pure_leaf_with_hundreds_of_validation_samples_passes():
    config = clean_tree_config()
    tree = train_tree(tree_rows(2500), config)
    prediction = tree.predict(grip_features(score=0.8))
    assert prediction.action == "grip"
    assert prediction.samples >= 200
    assert prediction.purity > 0.97
    assert prediction.novelty == ()

    agent = DeterministicFakeAgent()
    cascade = CascadeRouter(tree, agent, config=config, audit_fraction=0.0)
    decision = cascade.decide(grip_features(score=0.8), task_id="many-samples")
    assert decision.decider == "tree"
    assert decision.reason == "tree_leaf_passed"
    assert agent.call_count == 0


def test_tc8_25_feature_outside_the_training_range_escalates():
    config = clean_tree_config()
    tree = train_tree(tree_rows(), config)

    below = tree.predict({"score": -0.5, "area_px": 100.0})
    above = tree.predict({"score": 0.9, "area_px": 9000.0})
    assert "feature_below_train_min:score" in below.novelty
    assert "feature_above_train_max:area_px" in above.novelty
    assert below.passes(config.thresholds_for(below.action)) is False
    assert above.passes(config.thresholds_for(above.action)) is False

    agent = DeterministicFakeAgent()
    cascade = CascadeRouter(tree, agent, config=config, audit_fraction=0.0)
    decision = cascade.decide(
        {"score": 0.9, "area_px": 9000.0}, task_id="novel-range"
    )
    assert decision.decider == "agent"
    assert decision.reason.startswith("novel_input")
    assert "feature_above_train_max:area_px" in decision.reason
    assert agent.call_count == 1


def test_tc8_26_unseen_label_escalates(tmp_path):
    config = clean_tree_config()
    tree = train_tree(tree_rows(), config)
    tree.save(tmp_path / "tree")

    metadata_path = tmp_path / "tree" / "metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    assert metadata["known_labels"] == ["grip", "hold"]
    metadata["known_labels"] = ["hold"]  # labels the artifact no longer covers
    metadata_path.write_text(json.dumps(metadata), encoding="utf-8")

    loaded = TrainedTree.load(tmp_path / "tree")
    prediction = loaded.predict(grip_features(score=0.8))
    assert prediction.action == "grip"
    assert "unseen_label:grip" in prediction.novelty

    agent = DeterministicFakeAgent()
    cascade = CascadeRouter(loaded, agent, config=config, audit_fraction=0.0)
    decision = cascade.decide(grip_features(score=0.8), task_id="novel-label")
    assert decision.decider == "agent"
    assert decision.reason.startswith("novel_input")
    assert "unseen_label:grip" in decision.reason
    assert agent.call_count == 1


def test_tc8_27_top_score_below_the_training_minimum_escalates(tmp_path):
    # A self-consistent artifact never predicts below its own recorded floor,
    # so the floor is raised here to exercise the guard (for example metadata
    # copied from a more confident training run).
    config = ambiguous_tree_config()
    tree = train_tree(ambiguous_rows(), config)
    assert tree.snapshot.min_top_score < 0.6
    tree.save(tmp_path / "amb")

    metadata_path = tmp_path / "amb" / "metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata["min_top_score"] = 0.99
    metadata_path.write_text(json.dumps(metadata), encoding="utf-8")

    loaded = TrainedTree.load(tmp_path / "amb")
    prediction = loaded.predict({"score": 0.5, "area_px": 50.0})
    assert prediction.confidence < 0.99
    assert any(
        reason.startswith("low_top_score:") for reason in prediction.novelty
    )

    agent = DeterministicFakeAgent()
    cascade = CascadeRouter(loaded, agent, config=config, audit_fraction=0.0)
    decision = cascade.decide({"score": 0.5, "area_px": 50.0}, task_id="novel-score")
    assert decision.decider == "agent"
    assert "low_top_score" in decision.reason
    assert agent.call_count == 1


def test_tc8_28_reloaded_tree_predicts_identically_without_pickle(tmp_path, monkeypatch):
    config = clean_tree_config()
    tree = train_tree(tree_rows(), config)
    saved = tree.save(tmp_path / "tree")
    loaded = TrainedTree.load(tmp_path / "tree")
    assert loaded.version == tree.version

    probes = [
        {"score": 0.8, "area_px": 100.0},
        {"score": 0.3, "area_px": 104.0},
        {"score": 0.55, "area_px": 101.0},
        {"score": 0.97, "area_px": 106.0},
        {"score": -1.0, "area_px": 100.0},
    ]
    for features in probes:
        first = tree.predict(features)
        second = loaded.predict(features)
        assert (
            first.action,
            first.confidence,
            first.leaf_id,
            first.purity,
            first.samples,
            first.novelty,
        ) == (
            second.action,
            second.confidence,
            second.leaf_id,
            second.purity,
            second.samples,
            second.novelty,
        )
    assert saved["artifact"].endswith("tree.safetensors")
    assert not list((tmp_path / "tree").glob("*.pkl"))
    assert not list((tmp_path / "tree").glob("*.joblib"))

    source = TREE_FILE.read_text(encoding="utf-8")
    assert "import pickle" not in source
    assert "import joblib" not in source

    def explode(*_args, **_kwargs):
        raise AssertionError("the tree load path must never unpickle")

    monkeypatch.setattr(pickle, "load", explode)
    monkeypatch.setattr(pickle, "loads", explode)
    target = tmp_path / "tree.pkl"
    target.write_bytes(pickle.dumps({"sentinel": True}))
    with pytest.raises(UnsafeModelFormat):
        TrainedTree.load(target)


def test_tc8_31_audit_samples_are_random_and_marked_with_their_own_flag(tmp_path):
    config = clean_tree_config()
    tree = train_tree(tree_rows(), config)

    def pattern(seed: str) -> list[bool]:
        cascade = CascadeRouter(
            tree, DeterministicFakeAgent(), config=config,
            audit_fraction=0.5, audit_seed=seed,
        )
        return [
            cascade.decide(grip_features(), task_id=f"sample-{index}").audit_sampled
            for index in range(80)
        ]

    first = pattern("random-audit")
    assert first == pattern("random-audit")   # reproducible with the same seed
    assert first != pattern("another-seed")   # not a fixed task-id pattern
    assert 0 < sum(first) < len(first)

    agent = DeterministicFakeAgent()
    cascade = CascadeRouter(
        tree, agent, config=config, audit_fraction=0.5,
        audit_seed="random-audit",
    )
    log = DecisionLog(tmp_path / "audit-random.db")
    grip, _actuator, _actuation_log = make_grip(tmp_path)
    for index in range(20):
        decision, _outcome, _ = cascade.run(
            grip, f"row-{index}", grip_features(), log=log
        )
        assert decision.audit_sampled is decision.audited
    rows = log.rows()
    assert {row["audit_sampled"] for row in rows} == {False, True}
    assert all(row["audited"] for row in rows if row["audit_sampled"])
    assert not any(row["audited"] for row in rows if not row["audit_sampled"])


def test_tc8_32_retraining_combines_rows_and_evaluates_audit_rows(tmp_path):
    config = clean_tree_config()
    log = DecisionLog(tmp_path / "retrain.db")
    for row in tree_rows(200):
        log.append(
            task_id=row["task_id"],
            ts=row["ts"],
            decider="tree",
            features=row["features"],
            action=row["action"],
            outcome="success",
        )

    first = train_tree(log, config)
    first.save(tmp_path / "trees" / "v1")
    previous = TrainedTree.load(tmp_path / "trees" / "v1")
    assert len(previous.snapshot.dataset) == 200

    for index in range(40):
        score = 0.9 if index % 2 == 0 else 0.1
        log.append(
            task_id=f"audit-new-{index}",
            ts=f"2026-03-01T{index:02d}:00:00Z",
            decider="tree",
            features={"score": score, "area_px": 100.0 + index % 7},
            action="grip" if score >= 0.55 else "hold",
            outcome="success",
            audited=True,
            audit_sampled=True,
        )

    retrained = retrain_tree(log, previous=previous, config=config)
    info = retrained.metrics["retrain"]
    assert info["previous_dataset_rows"] == 200
    assert info["new_rows"] == 40
    assert info["combined_rows"] == 240
    assert len(retrained.snapshot.dataset) == 240
    assert retrained.metrics["audit_eval_rows"] == 40
    assert retrained.metrics["audit_accuracy"] == 1.0
    assert retrained.predict({"score": 0.9, "area_px": 100.0}).action == "grip"
    assert retrained.predict({"score": 0.1, "area_px": 100.0}).action == "hold"

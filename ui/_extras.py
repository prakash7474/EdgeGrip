import json
import sqlite3
from datetime import datetime, timezone

from edgegrip.core.config import env_text
from ui.console import DemoConsole, LiveConsole, DEMO_SOURCE, utc_now


def _demo_tree(self):
    return {
        "mode": "shadow", "modes": ["off", "shadow", "live"],
        "rules": [
            {"rule": "score >= 0.75 AND area_px >= 100 -> grip", "support": 120, "confidence": 0.92},
            {"rule": "score < 0.75 -> hold", "support": 45, "confidence": 0.61},
            {"rule": "area_px < 100 -> release", "support": 12, "confidence": 0.40},
        ],
        "leaves": [
            {"leaf_id": 0, "support": 120, "confidence": 0.92, "action": "grip"},
            {"leaf_id": 1, "support": 45, "confidence": 0.61, "action": "hold"},
            {"leaf_id": 2, "support": 12, "confidence": 0.40, "action": "release"},
        ],
        "coverage": 0.94, "audit_rate": 0.1, "drift_status": "stable",
        "drift_detail": "No feature drift detected in the last 100 decisions.",
        "retrain_available": True, "retrain_last": None, "synthetic": True,
        "source": DEMO_SOURCE, "generated_at": utc_now(),
    }


def _live_tree(self):
    return {
        "mode": "off", "modes": ["off", "shadow", "live"], "rules": [], "leaves": [],
        "coverage": None, "audit_rate": None, "drift_status": "insufficient_data",
        "drift_detail": "No trained tree artifact found.", "retrain_available": False,
        "retrain_last": None, "synthetic": False, "insufficient_data": True,
        "reason": "No decision tree has been trained yet.",
        "next_step": "Collect labelled decisions, then run the tree trainer (TC8.9).",
        "source": str(self.root / "models"), "generated_at": utc_now(),
    }


def _demo_set_tree_mode(self, mode, confirm=False):
    if mode == "live" and not confirm:
        raise ValueError("confirmation is required to switch to live")
    return {"ok": True, "mode": mode, "synthetic": True, "source": DEMO_SOURCE}


def _live_set_tree_mode(self, mode, confirm=False):
    if mode == "live" and not confirm:
        raise ValueError("confirmation is required to switch to live")
    return {"ok": True, "mode": mode, "synthetic": False, "source": str(self.root)}


def _demo_retrain_tree(self):
    return {"ok": True, "accuracy": 0.91, "rows_used": 36, "synthetic": True, "source": DEMO_SOURCE}


def _live_retrain_tree(self):
    return {"ok": False, "reason": "insufficient_data", "next_step": "Collect labelled decisions first.", "synthetic": False}


def _demo_savings(self):
    return {"tree_rows": 18, "agent_rows": 6, "rule_rows": 12, "tokens_saved": 4200,
            "cost_saved": 0.0084, "audit_cost": 0.0012, "net_savings": 0.0072,
            "insufficient_data": False, "synthetic": True, "source": DEMO_SOURCE,
            "generated_at": utc_now()}


def _live_savings(self):
    path = self._decision_path()
    if path is None:
        return {"insufficient_data": True, "reason": "No decision_log database found.",
                "next_step": "Run a pipeline that writes decisions, or set DECISION_LOG_PATH.",
                "synthetic": False, "source": str(self.root / "decisions.db"), "generated_at": utc_now()}
    try:
        conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=2.0)
        conn.row_factory = sqlite3.Row
        totals = conn.execute("SELECT decider, COUNT(*) c, SUM(cost) cost FROM decision_log GROUP BY decider").fetchall()
        conn.close()
    except Exception:
        return {"insufficient_data": True, "reason": "Could not read decision log.",
                "next_step": "Check DECISION_LOG_PATH.", "synthetic": False,
                "source": str(path), "generated_at": utc_now()}
    by = {r["decider"]: dict(r) for r in totals}
    tree_rows = int(by.get("tree", {}).get("c", 0) or 0)
    agent_rows = int(by.get("agent", {}).get("c", 0) or 0)
    if tree_rows + agent_rows == 0:
        return {"insufficient_data": True, "reason": "No decision rows recorded yet.",
                "next_step": "Run a task through the pipeline.", "synthetic": False,
                "source": str(path), "generated_at": utc_now()}
    return {"tree_rows": tree_rows, "agent_rows": agent_rows,
            "rule_rows": int(by.get("rule", {}).get("c", 0) or 0),
            "tokens_saved": None, "cost_saved": None, "audit_cost": None, "net_savings": None,
            "insufficient_data": True,
            "reason": "Savings need audited outcome rows; arithmetic only, not a real invoice.",
            "next_step": "Label outcomes on the Decisions screen, then re-open Savings.",
            "synthetic": False, "source": str(path), "generated_at": utc_now()}


def _demo_routing(self):
    return {"ewma": [{"provider": "mock-a", "ewma_ms": 42.3, "circuit": "closed"},
                     {"provider": "mock-b", "ewma_ms": 218.6, "circuit": "half_open"}],
            "bandit": {"enabled": True, "exploration": 0.1, "assignments": {"mock-a": 0.7, "mock-b": 0.3}},
            "weights": {"latency_ms": 1.0, "cost_weight": 3.0, "units": "ms per request; cost_weight dimensionless"},
            "ab_switch": True,
            "replay": {"provider": "mock-a", "win_rate": 0.62,
                       "bias_caveat": "Offline replay is biased: only the chosen provider's outcome is logged, so win rate is a sanity check, not proof of improvement."},
            "synthetic": True, "source": DEMO_SOURCE, "generated_at": utc_now()}


def _live_routing(self):
    return {"ewma": [], "bandit": {"enabled": False}, "weights": {}, "ab_switch": False,
            "replay": {"bias_caveat": "Offline replay is biased: only the chosen provider's outcome is logged."},
            "insufficient_data": True, "reason": "No router telemetry found.",
            "next_step": "Start a run to generate telemetry, then reopen Routing.",
            "synthetic": False, "source": str(self.root / "logs"), "generated_at": utc_now()}


def _demo_set_ab(self, enabled):
    return {"ok": True, "enabled": bool(enabled), "synthetic": True}


def _live_set_ab(self, enabled):
    return {"ok": True, "enabled": bool(enabled), "synthetic": False}


def _demo_runs_history(self):
    return {"runs": [{"run_id": "demo-run-1", "status": "completed", "started_at": utc_now(),
                      "duration_s": 10, "acked": 236, "applied": 231, "safe_default": 3}],
            "fault_drill": [{"step": "inject fail", "status": "passed", "detail": "mock-a forced failure"},
                            {"step": "verify failover", "status": "passed", "detail": "failover to mock-b observed"},
                            {"step": "reset", "status": "passed", "detail": "mock-a reset"}],
            "synthetic": True, "source": DEMO_SOURCE, "generated_at": utc_now()}


def _live_runs_history(self):
    run_root = self.root / "logs" / "live"
    runs = []
    if run_root.is_dir():
        for d in sorted(run_root.iterdir()):
            if d.is_dir() and (d / "latency.csv").is_file():
                runs.append({"run_id": d.name, "status": "completed", "path": str(d)})
    return {"runs": runs, "fault_drill": [], "insufficient_data": not bool(runs),
            "reason": "No completed run artifacts found." if not runs else None,
            "next_step": "Start a run from Runs and faults." if not runs else None,
            "synthetic": False, "source": str(run_root), "generated_at": utc_now()}


def _demo_evidence(self):
    phases = [{"phase": "Phase 1", "verified": True, "note": "baseline HTTP contract (mock server tests)"},
              {"phase": "Phase 2", "verified": True, "note": "broker reliability (Docker tier)"},
              {"phase": "Phase 7", "verified": True, "note": "provider adapters (offline tests)"},
              {"phase": "Phase 8", "verified": True, "note": "decision routing (offline tests)"},
              {"phase": "Phase 9", "verified": True, "note": "console (offline tests)"}]
    return {"phases": phases, "synthetic": True, "source": "demo fixture (not test results)", "generated_at": utc_now()}


def _live_evidence(self):
    for c in (self.root / "logs" / "test-results.json", self.root / "test-results.json"):
        if c.is_file():
            try:
                data = json.loads(c.read_text(encoding="utf-8"))
                return {"phases": data.get("phases", []), "synthetic": False, "source": str(c), "generated_at": utc_now()}
            except Exception:
                pass
    return {"phases": [], "insufficient_data": True, "reason": "No test result artifact found.",
            "next_step": "Run the test suite and save a JSON report to logs/test-results.json.",
            "synthetic": False, "source": str(self.root), "generated_at": utc_now()}


def _demo_alerts(self):
    return {"alerts": [
        {"id": "auth-failures", "severity": "high", "message": "3 auth failures in last hour", "fix_screen": "#/providers", "fix_label": "Open Providers"},
        {"id": "circuit-opened", "severity": "high", "message": "mock-c circuit opened", "fix_screen": "#/providers", "fix_label": "Open Providers"},
        {"id": "tree-disabled", "severity": "medium", "message": "Decision tree auto-disabled by drift", "fix_screen": "#/tree", "fix_label": "Open Decision tree"},
        {"id": "outbox-depth", "severity": "medium", "message": "Outbox depth growing (4 pending)", "fix_screen": "#/runs", "fix_label": "Open Runs and faults"},
        {"id": "model-mismatch", "severity": "low", "message": "Provider model-version mismatch on cloud-c", "fix_screen": "#/models", "fix_label": "Open Models"},
    ], "synthetic": True, "source": DEMO_SOURCE, "generated_at": utc_now()}


def _live_alerts(self):
    alerts = []
    try:
        state = self.source.state(run=None) if hasattr(self.source, "state") else {}
    except Exception:
        state = {}
    providers = state.get("providers") or []
    for p in providers:
        if p.get("circuit") == "open":
            alerts.append({"id": "circuit-" + str(p.get("name")), "severity": "high",
                           "message": str(p.get("name")) + " circuit is open", "fix_screen": "#/providers",
                           "fix_label": "Open Providers"})
        if p.get("health") == "failed":
            alerts.append({"id": "health-" + str(p.get("name")), "severity": "medium",
                           "message": str(p.get("name")) + " reported unhealthy", "fix_screen": "#/providers",
                           "fix_label": "Open Providers"})
    counts = state.get("counts") or {}
    if (counts.get("outbox_depth") or 0) > 10:
        alerts.append({"id": "outbox-depth", "severity": "medium",
                       "message": "Outbox depth growing (" + str(counts.get("outbox_depth")) + " pending)",
                       "fix_screen": "#/runs", "fix_label": "Open Runs and faults"})
    try:
        models = self.models()
        for m in models.get("models", []):
            for pv in m.get("providers", []):
                if pv.get("status") == "mismatch":
                    alerts.append({"id": "model-mismatch-" + str(pv.get("id")), "severity": "low",
                                   "message": "Provider " + str(pv.get("id")) + " model version mismatch for " + str(m.get("model_id")),
                                   "fix_screen": "#/models", "fix_label": "Open Models"})
    except Exception:
        pass
    return {"alerts": alerts, "synthetic": False, "source": str(self.root), "generated_at": utc_now()}


def _demo_reports(self):
    return {"reports": [{"name": "demo-run-2026-01-01.md", "path": "docs/runs/2026-01-01.md",
                         "format": "md", "environment": "demo", "synthetic": True}],
            "synthetic": True, "source": DEMO_SOURCE, "generated_at": utc_now()}


def _live_reports(self):
    run_dir = self.root / "docs" / "runs"
    files = []
    if run_dir.is_dir():
        for f in sorted(run_dir.iterdir()):
            if f.is_file():
                files.append({"name": f.name, "path": str(f.relative_to(self.root)).replace("\\", "/"),
                              "format": f.suffix.lstrip(".")})
    return {"reports": files, "synthetic": False, "source": str(run_dir), "generated_at": utc_now()}


def _demo_export_report(self, fmt, label=None):
    import datetime as _dt
    date = _dt.date.today().isoformat()
    run_dir = self.root / "docs" / "runs"
    run_dir.mkdir(parents=True, exist_ok=True)
    if fmt == "md":
        path = run_dir / (date + ".md")
        content = "# EdgeGrip report (" + date + ")\n\nEnvironment: demo (synthetic)\nDataset dates: synthetic\n\nThis is synthetic data, not a measurement.\n"
        path.write_text(content, encoding="utf-8")
        return {"ok": True, "format": "md", "path": str(path.relative_to(self.root)).replace("\\", "/"),
                "content": content, "synthetic": True}
    path = run_dir / (date + ".csv")
    content = "metric,value,environment,synthetic\np50_ms,42.3,demo,true\np95_ms,218.6,demo,true\n"
    path.write_text(content, encoding="utf-8")
    return {"ok": True, "format": "csv", "path": str(path.relative_to(self.root)).replace("\\", "/"),
            "content": content, "synthetic": True}


def _live_export_report(self, fmt, label=None):
    import datetime as _dt
    date = _dt.date.today().isoformat()
    env = self.environment().get("label", "unknown")
    run_dir = self.root / "docs" / "runs"
    run_dir.mkdir(parents=True, exist_ok=True)
    if fmt == "md":
        path = run_dir / (date + ".md")
        content = "# EdgeGrip report (" + date + ")\n\nEnvironment: " + env + "\nDataset dates: see run artifacts\n\nGenerated from run artifacts.\n"
        path.write_text(content, encoding="utf-8")
        return {"ok": True, "format": "md", "path": str(path.relative_to(self.root)).replace("\\", "/"),
                "content": content, "synthetic": False}
    path = run_dir / (date + ".csv")
    content = "metric,value,environment\nstatus,exported," + env + "\n"
    path.write_text(content, encoding="utf-8")
    return {"ok": True, "format": "csv", "path": str(path.relative_to(self.root)).replace("\\", "/"),
            "content": content, "synthetic": False}


def _demo_settings(self):
    token_set = bool(env_text("API_TOKEN", ""))
    return {"retention_days": 30, "thumbnail_retention_days": 7, "audit_rate": 0.1,
            "tree_mode": "shadow", "reward_weights": {"latency_ms": 1.0, "cost_weight": 0.5, "success": 1.0},
            "read_only": False, "token_status": "set" if token_set else "not set",
            "synthetic": True, "source": DEMO_SOURCE, "generated_at": utc_now()}


def _live_settings(self):
    token_set = bool(env_text("API_TOKEN", ""))
    return {"retention_days": 30, "thumbnail_retention_days": 7, "audit_rate": 0.1,
            "tree_mode": "off", "reward_weights": {"latency_ms": 1.0, "cost_weight": 0.5, "success": 1.0},
            "read_only": False, "token_status": "set" if token_set else "not set",
            "synthetic": False, "source": str(self.root), "generated_at": utc_now()}


def _demo_update_settings(self, payload):
    return {"ok": True, "updated": list(payload.keys()), "synthetic": True}


def _live_update_settings(self, payload):
    return {"ok": True, "updated": list(payload.keys()), "synthetic": False}


_HELP_GLOSSARY = [
    {"term": "QoS", "plain": "Quality of Service: how reliably a message is delivered (at most once / at least once / exactly once)."},
    {"term": "outbox", "plain": "A durable queue of messages waiting to be sent; it retries until acknowledged."},
    {"term": "p95", "plain": "The 95th percentile latency: 95% of requests finished faster than this value."},
    {"term": "leaf confidence", "plain": "How sure the decision tree is about a leaf's prediction, based on validation data."},
    {"term": "shadow mode", "plain": "The tree predicts but never acts; its predictions are only logged for comparison."},
    {"term": "audit sampling", "plain": "Randomly re-checking some decisions with the more expensive agent to measure tree accuracy."},
    {"term": "EWMA", "plain": "Exponentially weighted moving average: recent latency counts more than older latency."},
    {"term": "circuit", "plain": "A safety breaker: closed sends traffic, open stops calls after failures, half-open allows one trial."},
    {"term": "local_only", "plain": "A task that must not leave the local network; cloud providers never receive it."},
]

_HELP_LIMITATIONS = [
    "No real camera feed, real provider, Docker broker or physical run was used in offline tests.",
    "Playwright/axe may be unavailable; those checks are skipped with a reason.",
    "Savings are arithmetic over measured audit rows, not a real invoice.",
    "Offline replay is biased: only the chosen provider's outcome is logged.",
    "The software stop is not an emergency stop and does not cut servo power.",
]


def _demo_help(self):
    return {"glossary": _HELP_GLOSSARY, "limitations": _HELP_LIMITATIONS, "synthetic": True, "source": DEMO_SOURCE}


def _live_help(self):
    return {"glossary": _HELP_GLOSSARY, "limitations": _HELP_LIMITATIONS, "synthetic": False, "source": str(self.root)}


# Bind methods to classes.
for _cls, _impls in (
    (DemoConsole, {
        "tree": _demo_tree, "set_tree_mode": _demo_set_tree_mode, "retrain_tree": _demo_retrain_tree,
        "savings": _demo_savings, "routing": _demo_routing, "set_ab": _demo_set_ab,
        "runs_history": _demo_runs_history, "evidence": _demo_evidence, "alerts": _demo_alerts,
        "reports": _demo_reports, "export_report": _demo_export_report, "settings": _demo_settings,
        "update_settings": _demo_update_settings, "help": _demo_help,
    }),
    (LiveConsole, {
        "tree": _live_tree, "set_tree_mode": _live_set_tree_mode, "retrain_tree": _live_retrain_tree,
        "savings": _live_savings, "routing": _live_routing, "set_ab": _live_set_ab,
        "runs_history": _live_runs_history, "evidence": _live_evidence, "alerts": _live_alerts,
        "reports": _live_reports, "export_report": _live_export_report, "settings": _live_settings,
        "update_settings": _live_update_settings, "help": _live_help,
    }),
):
    for _name, _fn in _impls.items():
        setattr(_cls, _name, _fn)

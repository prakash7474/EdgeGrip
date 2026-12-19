"""Three-tier local command router for EdgeGrip Robot Lab.

Cascade order:
  * Tier 1 (``tier1_fast``): Deterministic local parser (<1 ms, zero LLM cost).
  * Tier 2 (``tier2_tree``): Confidence & scene-availability check using the
    tracked inventory (and optional Decision Tree hook) before escalating.
  * Tier 3 (``tier3_llm``): Local OpenAI-compatible LLM (Ollama / llama.cpp)
    called ONLY when the instruction is ambiguous or perception confidence is
    below threshold and the local LLM is enabled.

Every action executes solely through :class:`RobotLabEngine`'s existing public
methods so ``SafetyController``, joint limits, collision checking and autonomy
modes (``OBSERVE_ONLY``, ``PLAN_ONLY``, ``ASSISTED``, ``AUTO_SIMULATION``)
remain mandatory gates.
"""

from __future__ import annotations

import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from edgegrip.robot_lab.tools import TOOL_CATALOG
from edgegrip.robot_lab.types import AutonomyMode, TaskState, utc_now

from .config import LocalControlConfig, load_local_control_config
from .llm_agent import LocalCommandIntent, LocalLLMAgent

_TIER_KEYS = ("tier1_fast", "tier2_tree", "tier3_llm", "fallback_hold")

_TOOL_ALIASES: tuple[tuple[str, str], ...] = tuple(
    sorted(
        [
            (spec.label.lower(), spec.label.lower())
            for spec in TOOL_CATALOG.values()
        ]
        + [
            (spec.name.lower(), spec.label.lower())
            for spec in TOOL_CATALOG.values()
        ]
        + [
            (spec.name.replace("_", " ").lower(), spec.label.lower())
            for spec in TOOL_CATALOG.values()
        ],
        key=lambda pair: len(pair[0]),
        reverse=True,
    )
)


def _match_deterministic(text: str) -> LocalCommandIntent | None:
    """Parse unambiguous direct commands locally with zero model latency."""
    low = re.sub(r"[^\w\s-]", " ", text.lower())
    low = re.sub(r"\s+", " ", low).strip()
    if not low:
        return LocalCommandIntent(action="hold", confidence=0.0, reason="Empty instruction.")

    # Safety / lifecycle commands (always highest priority)
    if re.fullmatch(r"(stop|halt|e ?stop|emergency stop|freeze)", low):
        return LocalCommandIntent(action="stop", confidence=1.0, reason="Direct stop command.")
    if re.fullmatch(r"(pause|hold motion)", low):
        return LocalCommandIntent(action="pause", confidence=1.0, reason="Direct pause command.")
    if re.fullmatch(r"(resume|continue|unpause)", low):
        return LocalCommandIntent(action="resume", confidence=1.0, reason="Direct resume command.")
    if re.fullmatch(r"(reset|reset world|reset sim|reset simulation)", low):
        return LocalCommandIntent(action="reset", confidence=1.0, reason="Direct reset command.")
    if re.fullmatch(r"(status|health|report status|show status)", low):
        return LocalCommandIntent(action="status", confidence=1.0, reason="Direct status query.")

    # Perception scan
    if re.search(r"\b(scan|detect|perceive|look|refresh scene|run perception)\b", low):
        return LocalCommandIntent(
            action="perceive", confidence=0.98, reason="Direct perception scan command."
        )

    # Named poses
    if re.search(r"\b(home|park)\b", low) and not re.search(r"\bpick|grab|grasp|take\b", low):
        return LocalCommandIntent(
            action="pose", pose="home", confidence=0.98, reason="Direct home pose command."
        )
    if re.search(r"\bready\b", low) and not re.search(r"\bpick|grab|grasp|take\b", low):
        return LocalCommandIntent(
            action="pose", pose="ready", confidence=0.98, reason="Direct ready pose command."
        )

    # Gripper open/close
    if re.search(r"\b(open)\b", low) and re.search(r"\b(gripper|jaw|jaws|hand|fingers)\b", low):
        return LocalCommandIntent(
            action="gripper",
            gripper_action="open",
            confidence=0.98,
            reason="Direct open gripper command.",
        )
    if re.search(r"\b(close|shut)\b", low) and re.search(
        r"\b(gripper|jaw|jaws|hand|fingers)\b", low
    ):
        return LocalCommandIntent(
            action="gripper",
            gripper_action="close",
            confidence=0.98,
            reason="Direct close gripper command.",
        )

    # Tool changer
    if re.search(r"\b(detach|remove|drop|unmount)\b", low) and re.search(
        r"\b(tool|gripper|end effector)\b", low
    ):
        return LocalCommandIntent(
            action="tool", tool=None, confidence=0.96, reason="Direct detach tool command."
        )
    if re.search(r"\b(attach|switch|mount|use|select)\b", low):
        if "three" in low or "3 finger" in low or "three_finger" in low or "adaptive" in low:
            return LocalCommandIntent(
                action="tool",
                tool="three_finger",
                confidence=0.97,
                reason="Direct three-finger gripper command.",
            )
        if "parallel" in low or "jaw" in low:
            return LocalCommandIntent(
                action="tool",
                tool="parallel",
                confidence=0.97,
                reason="Direct parallel-jaw gripper command.",
            )

    # Direct pick command for a known tool alias
    if re.search(r"\b(pick|grab|grasp|take|fetch|lift)\b", low):
        for alias, canonical in _TOOL_ALIASES:
            if re.search(rf"\b{re.escape(alias)}\b", low):
                return LocalCommandIntent(
                    action="pick",
                    target=canonical,
                    confidence=0.92,
                    reason=f"Direct pick command for '{canonical}'.",
                )

    return None


@dataclass
class LocalCommandRouter:
    """Executes free-text commands via the 3-tier local cascade."""

    engine: Any
    config: LocalControlConfig = field(default_factory=load_local_control_config)
    llm_agent: LocalLLMAgent | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _tier_counts: dict[str, int] = field(
        default_factory=lambda: {key: 0 for key in _TIER_KEYS}
    )
    _history: deque[dict[str, Any]] = field(init=False)
    _last_tier: str | None = None
    _last_latency_ms: float | None = None

    def __post_init__(self) -> None:
        if self.llm_agent is None:
            self.llm_agent = LocalLLMAgent(self.config)
        self._history = deque(maxlen=self.config.history_limit)

    def _record(self, entry: dict[str, Any]) -> None:
        with self._lock:
            tier = entry.get("tier", "fallback_hold")
            self._tier_counts[tier] = self._tier_counts.get(tier, 0) + 1
            self._last_tier = tier
            self._last_latency_ms = entry.get("latency_ms")
            self._history.appendleft(entry)

    def _perception_status(self) -> dict[str, Any]:
        perception = getattr(self.engine, "perception", None)
        status_fn = getattr(perception, "status", None)
        if callable(status_fn):
            return status_fn()
        return {
            "enabled": False,
            "model_id": str(getattr(perception, "model_id", "unknown")),
            "device": str(getattr(perception, "device", "unknown")),
            "stats": {
                "total_requests": 0,
                "cache_hits": 0,
                "cache_misses": 0,
                "hit_rate": 0.0,
            },
        }

    def status(self, *, probe_llm: bool = True) -> dict[str, Any]:
        llm_info = (
            self.llm_agent.health()
            if probe_llm
            else (self.llm_agent._last_health or self.llm_agent.health(timeout_s=0.5))
        )
        with self._lock:
            counts = dict(self._tier_counts)
            last_tier = self._last_tier
            last_latency = self._last_latency_ms
            history = list(self._history)
        return {
            "local_only": not self.config.llm_allow_remote,
            "config": self.config.to_dict(),
            "llm": llm_info,
            "perception_gate": self._perception_status(),
            "routing": {
                "tier_counts": counts,
                "last_tier": last_tier,
                "last_latency_ms": last_latency,
            },
            "history": history,
        }

    def clear_cache(self) -> dict[str, Any]:
        perception = getattr(self.engine, "perception", None)
        clear_fn = getattr(perception, "clear_cache", None)
        if callable(clear_fn):
            return clear_fn()
        return {"ok": True, "cleared": False, "detail": "no perception cache attached"}

    def _scene_objects(self) -> list[dict[str, Any]]:
        try:
            return list(self.engine.objects().get("objects", []))
        except Exception:
            return []

    def _resolve_intent(
        self, instruction: str, scene_objects: list[dict[str, Any]]
    ) -> tuple[str, LocalCommandIntent, dict[str, Any]]:
        # Tier 1: deterministic fast path
        intent = _match_deterministic(instruction)
        if intent is not None:
            # Tier 2 check for pick commands: verify target exists & meets confidence gate.
            if intent.action == "pick" and intent.target:
                matches = [
                    obj
                    for obj in scene_objects
                    if str(obj.get("label", "")).lower() == intent.target.lower()
                ]
                if len(matches) == 1:
                    conf = float(matches[0].get("confidence", 0.0))
                    if conf >= self.config.perception_min_confidence:
                        return "tier2_tree", intent.model_copy(
                            update={
                                "confidence": round(min(intent.confidence, conf), 4),
                                "reason": (
                                    f"Tier 2 confirmed single tracked '{intent.target}' "
                                    f"(conf={conf:.2f})."
                                ),
                            }
                        ), {"llm_called": False, "matches": 1, "confidence": conf}
                    # Low confidence -> escalate to Tier 3 if enabled, else keep cautious pick plan.
                    if self.config.llm_enabled:
                        llm_res = self.llm_agent.plan_intent(instruction, scene_objects)
                        if llm_res.ok:
                            return "tier3_llm", llm_res.intent, {
                                "llm_called": True,
                                "llm_latency_ms": llm_res.latency_ms,
                                "tokens_in": llm_res.tokens_in,
                                "tokens_out": llm_res.tokens_out,
                                "escalated_reason": f"low confidence {conf:.2f}",
                            }
                        return "fallback_hold", llm_res.intent, {
                            "llm_called": True,
                            "error": llm_res.error,
                        }
                return "tier1_fast", intent, {"llm_called": False, "matches": len(matches)}
            return "tier1_fast", intent, {"llm_called": False}

        # Tier 3: ambiguous free-text -> consult local LLM if enabled.
        if self.config.llm_enabled:
            llm_res = self.llm_agent.plan_intent(instruction, scene_objects)
            tier = "tier3_llm" if llm_res.ok else "fallback_hold"
            return tier, llm_res.intent, {
                "llm_called": True,
                "llm_latency_ms": llm_res.latency_ms,
                "tokens_in": llm_res.tokens_in,
                "tokens_out": llm_res.tokens_out,
                "error": llm_res.error,
            }

        return (
            "fallback_hold",
            LocalCommandIntent(
                action="hold",
                confidence=0.0,
                reason=(
                    "Command not matched by Tier 1 fast rules and Tier 3 local LLM "
                    "is disabled (set LOCAL_LLM_ENABLED=true)."
                ),
            ),
            {"llm_called": False},
        )

    def _run_perception(self, *, force: bool = False) -> dict[str, Any]:
        perception = getattr(self.engine, "perception", None)
        if force and hasattr(perception, "clear_cache"):
            perception.clear_cache()
        result = self.engine.infer()
        cache_state = result.get("perception", {}).get("labels", {}).get("perception_cache")
        return {"result": result, "cache_state": cache_state or "n/a"}

    def dispatch(
        self,
        instruction: str,
        *,
        execute: bool = False,
        force_perceive: bool = False,
    ) -> dict[str, Any]:
        """Run the 3-tier cascade on *instruction* through RobotLabEngine safety gates."""
        started = time.perf_counter()
        cleaned = (instruction or "").strip()
        perceive_info: dict[str, Any] | None = None

        if force_perceive:
            perceive_info = self._run_perception(force=True)

        scene_objects = self._scene_objects()
        tier, intent, meta = self._resolve_intent(cleaned, scene_objects)

        payload: dict[str, Any] = {}
        message = intent.reason
        executed = False
        blocked_by_mode = False
        ok = intent.action != "hold" or tier == "tier1_fast"

        if intent.action == "perceive":
            perceive_info = self._run_perception(force=force_perceive)
            count = len(perceive_info["result"].get("inventory", {}).get("objects", []))
            cache_tag = perceive_info["cache_state"]
            payload = {"perception_cache": cache_tag, "objects_detected": count}
            message = f"Perception scan complete: {count} object(s) (cache: {cache_tag})."
            executed = True
            ok = True

        elif intent.action == "status":
            payload = self.engine.status()
            message = "Returned current Robot Lab status."
            ok = True

        elif intent.action == "stop":
            payload = self.engine.stop()
            message = "Simulation stop latched (software only)."
            executed = True
            ok = True

        elif intent.action == "pause":
            payload = self.engine.pause()
            message = "Simulation paused."
            executed = True
            ok = True

        elif intent.action == "resume":
            payload = self.engine.resume()
            message = "Simulation resumed."
            executed = True
            ok = True

        elif intent.action == "reset":
            payload = self.engine.reset()
            self.clear_cache()
            message = "Simulated world reset and perception cache cleared."
            executed = True
            ok = True

        elif intent.action == "pose" and intent.pose:
            payload = self.engine.set_pose(intent.pose)
            message = f"Moved arm to '{intent.pose}' pose."
            executed = True
            ok = True

        elif intent.action == "tool":
            if intent.tool is None:
                payload = self.engine.detach_tool()
                message = "Detached active gripper tool."
            else:
                payload = self.engine.select_tool(intent.tool)
                message = f"Attached '{intent.tool}' gripper."
            executed = True
            ok = True

        elif intent.action == "gripper" and intent.gripper_action:
            payload = self.engine.gripper_command(action=intent.gripper_action)
            message = f"Gripper commanded to '{intent.gripper_action}'."
            executed = True
            ok = True

        elif intent.action == "pick":
            if not scene_objects:
                perceive_info = self._run_perception(force=False)
                scene_objects = self._scene_objects()
            pick_text = f"Pick the {intent.target}." if intent.target else cleaned
            task = self.engine.create_task(pick_text)
            payload = {"task": task.to_dict()}
            mode = self.engine.safety.mode
            if task.state != TaskState.OBJECT_SELECTED:
                ok = False
                message = f"{task.task_id}: {task.state.value} — {task.reasons[0] if task.reasons else 'no match'}"
            elif mode == AutonomyMode.OBSERVE_ONLY:
                blocked_by_mode = True
                ok = True
                message = (
                    f"{task.task_id}: target selected, stopped in OBSERVE_ONLY mode "
                    "(switch to PLAN_ONLY / ASSISTED / AUTO_SIMULATION to plan or pick)."
                )
            else:
                task = self.engine.plan_task(task.task_id)
                payload = {"task": task.to_dict()}
                if mode == AutonomyMode.PLAN_ONLY:
                    blocked_by_mode = True
                    ok = task.state == TaskState.AWAITING_APPROVAL
                    message = f"{task.task_id}: planned ({task.state.value}); PLAN_ONLY stops before motion."
                elif execute and task.state == TaskState.AWAITING_APPROVAL:
                    if mode == AutonomyMode.AUTO_SIMULATION:
                        task = self.engine.execute_task(task.task_id, approved=True)
                        payload = {"task": task.to_dict()}
                        executed = True
                        ok = task.state == TaskState.COMPLETED
                        message = f"{task.task_id}: {task.state.value}."
                    else:
                        blocked_by_mode = True
                        ok = True
                        message = (
                            f"{task.task_id}: awaiting approval in ASSISTED mode. "
                            "Click 'Approve + execute' to run."
                        )
                else:
                    ok = task.state == TaskState.AWAITING_APPROVAL
                    message = f"{task.task_id}: {task.state.value} — ready for approval."

        else:
            ok = False

        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        entry = {
            "timestamp": utc_now(),
            "instruction": cleaned[:200],
            "tier": tier,
            "action": intent.action,
            "target": intent.target,
            "confidence": intent.confidence,
            "ok": ok,
            "executed": executed,
            "blocked_by_mode": blocked_by_mode,
            "latency_ms": elapsed_ms,
            "perception_cache": perceive_info["cache_state"] if perceive_info else None,
            "message": message,
        }
        self._record(entry)
        return {
            "ok": ok,
            "tier": tier,
            "intent": intent.model_dump(),
            "executed": executed,
            "blocked_by_mode": blocked_by_mode,
            "latency_ms": elapsed_ms,
            "message": message,
            "meta": meta,
            "perception_cache": perceive_info["cache_state"] if perceive_info else None,
            "perception_gate": self._perception_status(),
            "result": payload,
            "safety": self.engine.safety.status(),
        }

"""Local OpenAI-compatible LLM adapter (Ollama / llama.cpp / vLLM).

Implements EdgeGrip's existing :class:`edgegrip.decisions.agent.DecisionAgent`
protocol and adds a strict JSON intent parser for Robot Lab natural-language
commands. Uses Python stdlib ``urllib`` so no extra packages are required.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Literal, Mapping

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from edgegrip.decisions.agent import DECISION_ACTIONS, AgentDecision

from .config import LocalControlConfig

ALLOWED_INTENT_ACTIONS = (
    "pick",
    "pose",
    "tool",
    "gripper",
    "perceive",
    "pause",
    "resume",
    "stop",
    "reset",
    "status",
    "hold",
)

_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)


class LocalCommandIntent(BaseModel):
    """Strictly validated command emitted by Tier 1 rules or Tier 3 local LLM."""

    model_config = ConfigDict(extra="forbid")

    action: Literal[
        "pick",
        "pose",
        "tool",
        "gripper",
        "perceive",
        "pause",
        "resume",
        "stop",
        "reset",
        "status",
        "hold",
    ]
    target: str | None = Field(None, max_length=64)
    pose: Literal["home", "ready"] | None = None
    tool: Literal["parallel", "three_finger"] | None = None
    gripper_action: Literal["open", "close"] | None = None
    confidence: float = Field(0.0, ge=0.0, le=1.0)
    reason: str = Field("", max_length=240)


def extract_json_object(text: str) -> dict[str, Any]:
    """Extract the first JSON object from raw model text (handles fences/think tags)."""
    cleaned = _THINK_RE.sub("", text or "").strip()
    fence = _FENCE_RE.search(cleaned)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        parsed = json.loads(cleaned[start : end + 1])
        if isinstance(parsed, dict):
            return parsed
    raise ValueError("model output did not contain a valid JSON object")


@dataclass
class IntentResponse:
    intent: LocalCommandIntent
    ok: bool
    latency_ms: float
    tokens_in: int = 0
    tokens_out: int = 0
    error: str = ""
    raw_model: str = ""


class LocalLLMAgent:
    """Zero-dependency local model client implementing ``DecisionAgent``."""

    name = "local-llm"

    def __init__(self, config: LocalControlConfig | None = None) -> None:
        self.config = config or LocalControlConfig()
        self._last_health: dict[str, Any] | None = None

    def _http_json(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        url = f"{self.config.llm_base_url}{path}"
        headers = {"Accept": "application/json"}
        data: bytes | None = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        with urllib.request.urlopen(
            request, timeout=timeout_s or self.config.llm_timeout_s
        ) as response:
            body = response.read().decode("utf-8", errors="replace")
            return json.loads(body) if body.strip() else {}

    def health(self, *, timeout_s: float = 1.5) -> dict[str, Any]:
        """Probe the local OpenAI-compatible ``/models`` endpoint quickly."""
        if not self.config.llm_enabled:
            info = {
                "enabled": False,
                "reachable": False,
                "status": "disabled",
                "base_url": self.config.llm_base_url,
                "model": self.config.llm_model,
                "latency_ms": None,
                "models": [],
                "error": "Set LOCAL_LLM_ENABLED=true to enable Tier 3 local LLM.",
            }
            self._last_health = info
            return info
        started = time.perf_counter()
        try:
            payload = self._http_json("GET", "/models", timeout_s=timeout_s)
            elapsed = (time.perf_counter() - started) * 1000.0
            models = [
                str(item.get("id"))
                for item in payload.get("data", [])
                if isinstance(item, dict) and item.get("id")
            ]
            info = {
                "enabled": True,
                "reachable": True,
                "status": "online",
                "base_url": self.config.llm_base_url,
                "model": self.config.llm_model,
                "latency_ms": round(elapsed, 2),
                "models": models[:16],
                "error": "",
            }
        except Exception as exc:
            elapsed = (time.perf_counter() - started) * 1000.0
            info = {
                "enabled": True,
                "reachable": False,
                "status": "offline",
                "base_url": self.config.llm_base_url,
                "model": self.config.llm_model,
                "latency_ms": round(elapsed, 2),
                "models": [],
                "error": f"{type(exc).__name__}: {exc}",
            }
        self._last_health = info
        return info

    def _chat(self, system_prompt: str, user_prompt: str) -> tuple[str, int, int, str]:
        body = {
            "model": self.config.llm_model,
            "temperature": self.config.llm_temperature,
            "max_tokens": self.config.llm_max_tokens,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        response = self._http_json("POST", "/chat/completions", body)
        choices = response.get("choices") or []
        content = ""
        if choices and isinstance(choices[0], dict):
            msg = choices[0].get("message") or {}
            content = str(msg.get("content") or "")
        usage = response.get("usage") or {}
        tokens_in = int(usage.get("prompt_tokens") or 0)
        tokens_out = int(usage.get("completion_tokens") or 0)
        model_id = str(response.get("model") or self.config.llm_model)
        return content, tokens_in, tokens_out, model_id

    # ------------------------------------------------- DecisionAgent protocol
    def decide(
        self,
        features: Mapping[str, Any],
        *,
        task_id: str | None = None,
    ) -> AgentDecision:
        """Choose one cascade action; safely returns ``hold`` on any failure."""
        started = time.perf_counter()
        if not self.config.llm_enabled:
            return AgentDecision(
                action="hold",
                confidence=0.0,
                explanation="local LLM disabled; safe hold fallback",
                model_version=self.config.llm_model,
            )
        system_prompt = (
            "You are EdgeGrip's local robotic decision controller. "
            "Respond with JSON ONLY using keys: action, confidence, reason. "
            f"action must be one of {list(DECISION_ACTIONS)}. "
            "confidence must be a float in [0, 1]. "
            "If uncertain, choose 'hold'."
        )
        user_prompt = json.dumps(
            {"task_id": task_id, "features": dict(features)}, ensure_ascii=True
        )
        try:
            content, tokens_in, tokens_out, model_id = self._chat(
                system_prompt, user_prompt
            )
            parsed = extract_json_object(content)
            action = str(parsed.get("action") or "hold").strip().lower()
            if action not in DECISION_ACTIONS:
                raise ValueError(f"disallowed action {action!r}")
            confidence = max(0.0, min(1.0, float(parsed.get("confidence", 0.0))))
            reason = str(parsed.get("reason") or "")[:240]
            return AgentDecision(
                action=action,
                confidence=round(confidence, 4),
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                cost=0.0,
                latency_ms=round((time.perf_counter() - started) * 1000.0, 2),
                explanation=reason or f"local-llm -> {action}",
                model_version=model_id,
            )
        except Exception as exc:
            return AgentDecision(
                action="hold",
                confidence=0.0,
                cost=0.0,
                latency_ms=round((time.perf_counter() - started) * 1000.0, 2),
                explanation=f"local-llm fallback hold: {exc}",
                model_version=self.config.llm_model,
            )

    # ------------------------------------------------- Natural-language router
    def plan_intent(
        self,
        instruction: str,
        scene_objects: list[dict[str, Any]],
    ) -> IntentResponse:
        """Map free-text operator instruction + compact scene JSON to a validated intent."""
        started = time.perf_counter()
        if not self.config.llm_enabled:
            return IntentResponse(
                intent=LocalCommandIntent(
                    action="hold",
                    confidence=0.0,
                    reason="Local LLM is disabled (LOCAL_LLM_ENABLED=false).",
                ),
                ok=False,
                latency_ms=0.0,
                error="disabled",
            )
        system_prompt = (
            "You translate a robot operator command into ONE strict JSON object. "
            "No markdown, no prose. Keys allowed: action, target, pose, tool, "
            "gripper_action, confidence, reason. "
            f"action must be one of {list(ALLOWED_INTENT_ACTIONS)}. "
            "pose: 'home' or 'ready' (only for action='pose'). "
            "tool: 'parallel' or 'three_finger' (only for action='tool'). "
            "gripper_action: 'open' or 'close' (only for action='gripper'). "
            "target: object label from the scene (only for action='pick'). "
            "If unclear or unsafe, return action='hold' with confidence=0.0."
        )
        compact_scene = [
            {
                "label": obj.get("label"),
                "conf": round(float(obj.get("confidence", 0.0)), 3),
                "reachable": bool(obj.get("reachable", False)),
            }
            for obj in scene_objects[:12]
        ]
        user_prompt = json.dumps(
            {"instruction": instruction.strip()[:200], "objects": compact_scene},
            ensure_ascii=True,
        )
        try:
            content, tokens_in, tokens_out, model_id = self._chat(
                system_prompt, user_prompt
            )
            parsed = extract_json_object(content)
            intent = LocalCommandIntent.model_validate(parsed)
            return IntentResponse(
                intent=intent,
                ok=True,
                latency_ms=round((time.perf_counter() - started) * 1000.0, 2),
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                raw_model=model_id,
            )
        except (urllib.error.URLError, TimeoutError, ValueError, ValidationError, OSError) as exc:
            return IntentResponse(
                intent=LocalCommandIntent(
                    action="hold",
                    confidence=0.0,
                    reason=f"Local LLM unavailable or invalid output: {exc}",
                ),
                ok=False,
                latency_ms=round((time.perf_counter() - started) * 1000.0, 2),
                error=str(exc),
            )

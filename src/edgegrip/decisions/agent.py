"""Pluggable decision agent interface used by the Phase 8 cascade.

The cascade does not depend on a particular VLM. It needs an object with a
``decide(features, task_id=...)`` method returning :class:`AgentDecision`. The
deterministic fake below is what the offline tests use: it never contacts a
network, never consumes real tokens, and returns the same answer for the same
input.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol, runtime_checkable

DECISION_ACTIONS = ("grip", "release", "move_to", "stop", "hold")


@dataclass(frozen=True)
class AgentDecision:
    """One agent answer, including measured usage when a real agent reports it."""

    action: str
    confidence: float
    label: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    cost: float = 0.0
    latency_ms: float = 0.0
    explanation: str = ""
    model_version: str | None = None

    def __post_init__(self) -> None:
        if self.action not in DECISION_ACTIONS:
            raise ValueError(
                f"agent action must be one of {', '.join(DECISION_ACTIONS)}; "
                f"got {self.action!r}"
            )
        if not 0.0 <= float(self.confidence) <= 1.0:
            raise ValueError("agent confidence must be between 0 and 1")
        if int(self.tokens_in) < 0 or int(self.tokens_out) < 0:
            raise ValueError("token counts cannot be negative")
        if float(self.cost) < 0:
            raise ValueError("cost cannot be negative")

    @property
    def tokens_total(self) -> int:
        return int(self.tokens_in) + int(self.tokens_out)


@runtime_checkable
class DecisionAgent(Protocol):
    """The interface the cascade calls when the tree cannot be trusted."""

    name: str

    def decide(self, features: Mapping[str, Any], *,
               task_id: str | None = None) -> AgentDecision:
        ...


class DeterministicFakeAgent:
    """Offline stand-in for a VLM agent.

    Inputs, in order of precedence:

    1. ``scripted`` — a list of decisions popped in call order (used to make the
       agent disagree on purpose in drift tests).
    2. ``responses[task_id]`` — a per-task decision.
    3. ``features["action_hint"]`` — an explicit action.
    4. score thresholds: ``>= grip_threshold`` → grip, ``<= release_threshold``
       → release, otherwise hold.

    Token counts and cost default to fixed values so a savings test can hand-
    compute the expected result. They are *fake* values and are labelled as
    such; no real token is consumed.
    """

    name = "deterministic-fake"

    def __init__(
        self,
        *,
        responses: Mapping[str, AgentDecision] | None = None,
        scripted: list[AgentDecision] | None = None,
        grip_threshold: float = 0.7,
        release_threshold: float = 0.3,
        tokens_in: int = 120,
        tokens_out: int = 24,
        cost: float = 0.0012,
        latency_ms: float = 5.0,
        model_version: str = "fake-agent-1",
    ) -> None:
        self.responses = dict(responses or {})
        self.scripted = list(scripted or [])
        self.grip_threshold = float(grip_threshold)
        self.release_threshold = float(release_threshold)
        self.tokens_in = int(tokens_in)
        self.tokens_out = int(tokens_out)
        self.cost = float(cost)
        self.latency_ms = float(latency_ms)
        self.model_version = model_version
        self.calls: list[dict[str, Any]] = []

    def decide(self, features: Mapping[str, Any], *,
               task_id: str | None = None) -> AgentDecision:
        if self.scripted:
            decision = self.scripted.pop(0)
        elif task_id is not None and task_id in self.responses:
            decision = self.responses[task_id]
        else:
            hint = features.get("action_hint")
            if hint in DECISION_ACTIONS:
                action = str(hint)
                confidence = 0.99
            else:
                score = float(features.get("score", 0.0) or 0.0)
                if score >= self.grip_threshold:
                    action = "grip"
                    confidence = score
                elif score <= self.release_threshold:
                    action = "release"
                    confidence = 1.0 - score
                else:
                    action = "hold"
                    confidence = max(score, 1.0 - score) * 0.5
            decision = AgentDecision(
                action=action,
                confidence=round(confidence, 6),
                label=None,
                tokens_in=self.tokens_in,
                tokens_out=self.tokens_out,
                cost=self.cost,
                latency_ms=self.latency_ms,
                explanation=f"fake-agent rule -> {action}",
                model_version=self.model_version,
            )
        self.calls.append({"task_id": task_id, "features": dict(features),
                           "action": decision.action})
        return decision

    @property
    def call_count(self) -> int:
        return len(self.calls)

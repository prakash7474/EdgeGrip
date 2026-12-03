"""Contextual bandit provider selection for Phase 8.

The bandit chooses among providers that are already allowed by the hard
constraints. It is not a replacement for safety logic:

* an unhealthy provider is never a candidate;
* a provider whose circuit breaker is open is never a candidate;
* a ``local_only`` task never sees a cloud provider (or one that is not
  ``local_only_ok``), even when that leaves no candidate.

Only after that filtering does the bandit apply exploration. The reward is the
negative of latency plus cost plus a failure penalty::

    reward = -latency_weight * latency_ms - cost_weight * cost
             - failure_penalty * (1 if failed else 0)

The three weights are configuration (``config/bandit.example.json``), with
fixed units: ``latency_weight`` is reward units per millisecond,
``cost_weight`` is reward units per cost unit (the same currency passed to
``observe(cost=...)``), and ``failure_penalty`` is reward units subtracted once
per failed attempt. Because latency, cost and failures share one reward, the
weights are how an operator expresses their relative cost; a weight of 1.0 for
latency means 1 ms is worth 1 reward unit. The units are exported by
``BanditConfig.to_mapping()`` under ``"units"`` so a saved config explains
itself.

A task deadline is also a hard constraint: both exploitation and exploration
skip any provider whose expected latency (measured mean once it has been
called, otherwise its declared ``ewma_ms``/``expected_latency_ms``) exceeds the
remaining deadline. An unknown expected latency is allowed, since it is not
evidence of being too slow.

Two policies are implemented:

* ``epsilon_greedy`` — exploit the best measured mean reward, explore a random
  allowed arm with probability ``epsilon``.
* ``thompson`` — sample from a Gaussian posterior per arm (normal approximation
  with a measured variance; unplayed arms are sampled optimistically).

``offline_replay`` compares the bandit with the Phase 3 EWMA preference using
logged per-provider outcomes. Those outcomes are **biased**: the log records
what the provider that was actually chosen returned, not what every candidate
would have returned. The replay is a sanity check of the reward arithmetic and
the hard constraints, not proof that the bandit improves routing; its report
carries that caveat. ``LiveABRouter`` splits live traffic deterministically by
task id between the bandit and EWMA arms, and can be switched to a single arm
at runtime.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_BANDIT_CONFIG = PROJECT_ROOT / "config" / "bandit.example.json"
STRATEGIES = ("epsilon_greedy", "thompson")
AB_MODES = ("bandit", "ewma", "ab")

#: Fixed units for the configurable reward weights. ``to_mapping()`` exports
#: this so a saved config says what each number means.
REWARD_UNITS = {
    "latency_weight": "reward units per millisecond of measured latency",
    "cost_weight": "reward units per unit of provider cost (the currency of observe(cost=...))",
    "failure_penalty": "reward units subtracted once for a failed attempt",
}


def reward_for(latency_ms: float, cost: float = 0.0, *,
               failed: bool = False, latency_weight: float = 1.0,
               cost_weight: float = 1.0,
               failure_penalty: float = 1.0) -> float:
    """Return the routing reward. Higher is better; failures are penalized.

    Units: ``latency_weight`` reward per millisecond, ``cost_weight`` reward per
    cost unit, ``failure_penalty`` reward per failed attempt. Defaults are 1.0.
    """
    return (
        -float(latency_weight) * float(latency_ms)
        - float(cost_weight) * float(cost)
        - (float(failure_penalty) if failed else 0.0)
    )


@dataclass
class BanditConfig:
    """Routing config, including the reward weights in documented units.

    ``latency_weight`` is reward units per millisecond of measured latency,
    ``cost_weight`` is reward units per unit of provider cost (the same
    currency passed to ``observe(cost=...)``), and ``failure_penalty`` is
    reward units subtracted once per failed attempt. All three are consumed by
    ``reward_for`` and by every exploration branch, so changing them here
    changes selection and not only reporting.
    """

    strategy: str = "epsilon_greedy"
    epsilon: float = 0.1
    exploration_sigma: float = 1.0
    failure_penalty: float = 1.0
    latency_weight: float = 1.0
    cost_weight: float = 1.0
    bandit_fraction: float = 0.5
    seed: int = 7

    def __post_init__(self) -> None:
        if self.strategy not in STRATEGIES:
            raise ValueError(f"strategy must be one of {', '.join(STRATEGIES)}")
        if not 0.0 <= float(self.epsilon) <= 1.0:
            raise ValueError("epsilon must be between 0 and 1")
        if float(self.exploration_sigma) < 0:
            raise ValueError("exploration_sigma cannot be negative")
        if float(self.failure_penalty) < 0:
            raise ValueError("failure_penalty cannot be negative")
        if float(self.latency_weight) < 0 or float(self.cost_weight) < 0:
            raise ValueError("reward weights cannot be negative")
        if not 0.0 <= float(self.bandit_fraction) <= 1.0:
            raise ValueError("bandit_fraction must be between 0 and 1")

    @classmethod
    def from_mapping(cls, raw: Any) -> "BanditConfig":
        if raw is None:
            return cls()
        if not isinstance(raw, Mapping):
            raise ValueError("bandit config must be an object")
        allowed = {
            "strategy", "epsilon", "exploration_sigma", "failure_penalty",
            "latency_weight", "cost_weight", "bandit_fraction", "seed",
            "units",
        }
        unknown = {str(key) for key in raw} - allowed
        if unknown:
            raise ValueError(
                f"bandit config has unknown keys: {', '.join(sorted(unknown))}"
            )
        return cls(
            strategy=str(raw.get("strategy", "epsilon_greedy")),
            epsilon=float(raw.get("epsilon", 0.1)),
            exploration_sigma=float(raw.get("exploration_sigma", 1.0)),
            failure_penalty=float(raw.get("failure_penalty", 1.0)),
            latency_weight=float(raw.get("latency_weight", 1.0)),
            cost_weight=float(raw.get("cost_weight", 1.0)),
            bandit_fraction=float(raw.get("bandit_fraction", 0.5)),
            seed=int(raw.get("seed", 7)),
        )

    def to_mapping(self) -> dict[str, Any]:
        """Return the config plus the documented units of the reward weights."""
        return {
            "strategy": self.strategy,
            "epsilon": float(self.epsilon),
            "exploration_sigma": float(self.exploration_sigma),
            "failure_penalty": float(self.failure_penalty),
            "latency_weight": float(self.latency_weight),
            "cost_weight": float(self.cost_weight),
            "bandit_fraction": float(self.bandit_fraction),
            "seed": int(self.seed),
            "units": dict(REWARD_UNITS),
        }

    @classmethod
    def from_file(cls, path: str | Path) -> "BanditConfig":
        try:
            raw = json.loads(Path(path).read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise ValueError(f"bandit config not found: {path}") from exc
        except json.JSONDecodeError as exc:
            raise ValueError(f"bandit config {path} is not valid JSON") from exc
        return cls.from_mapping(raw)


@dataclass
class ArmStats:
    """Measured reward and latency statistics for one (context, provider) arm."""

    pulls: int = 0
    reward_sum: float = 0.0
    mean_reward: float = 0.0
    m2: float = 0.0
    latency_pulls: int = 0
    latency_sum: float = 0.0

    def update(self, reward: float, latency_ms: float | None = None) -> None:
        self.pulls += 1
        self.reward_sum += float(reward)
        delta = float(reward) - self.mean_reward
        self.mean_reward += delta / self.pulls
        self.m2 += delta * (float(reward) - self.mean_reward)
        if latency_ms is not None:
            self.latency_pulls += 1
            self.latency_sum += float(latency_ms)

    @property
    def variance(self) -> float:
        if self.pulls < 2:
            return 0.0
        return self.m2 / float(self.pulls - 1)

    @property
    def mean_latency_ms(self) -> float | None:
        if self.latency_pulls <= 0:
            return None
        return self.latency_sum / float(self.latency_pulls)

    def sample(self, rng: random.Random, sigma_floor: float) -> float:
        if self.pulls == 0:
            # Optimistic: an unplayed arm is worth trying.
            return math.inf
        stderr = math.sqrt(max(self.variance, 0.0) / self.pulls)
        return rng.gauss(self.mean_reward, max(stderr, float(sigma_floor)))


class BanditRouter:
    """Contextual bandit over provider candidates after hard filtering."""

    def __init__(
        self,
        providers: Sequence[Any] | None = None,
        *,
        config: BanditConfig | None = None,
        strategy: str | None = None,
        epsilon: float | None = None,
        failure_penalty: float | None = None,
        latency_weight: float | None = None,
        cost_weight: float | None = None,
        seed: int | None = None,
        is_healthy: Callable[[Any], bool] | None = None,
        circuit_open: Callable[[Any], bool] | None = None,
    ):
        self.config = config or BanditConfig()
        self.providers = list(providers or [])
        self.strategy = str(strategy or self.config.strategy)
        if self.strategy not in STRATEGIES:
            raise ValueError(f"strategy must be one of {', '.join(STRATEGIES)}")
        self.epsilon = float(self.config.epsilon if epsilon is None else epsilon)
        self.failure_penalty = float(
            self.config.failure_penalty if failure_penalty is None else failure_penalty
        )
        self.latency_weight = float(
            self.config.latency_weight if latency_weight is None else latency_weight
        )
        self.cost_weight = float(
            self.config.cost_weight if cost_weight is None else cost_weight
        )
        self.seed = int(self.config.seed if seed is None else seed)
        self._rng = random.Random(self.seed)
        self._stats: dict[str, dict[str, ArmStats]] = {}
        self._is_healthy = is_healthy
        self._circuit_open = circuit_open
        self.history: list[dict[str, Any]] = []

    # -------------------------------------------------------------- constraints
    @classmethod
    def from_router(cls, router: Any, **kwargs: Any) -> "BanditRouter":
        """Bind hard constraints to an existing Phase 3 ``Router``."""
        def healthy(provider: Any) -> bool:
            return bool(router.is_healthy(provider))

        def circuit(provider: Any) -> bool:
            cb = getattr(router, "_cb", {}).get(getattr(provider, "name", ""))
            return bool(cb is not None and not cb.allow_request())

        return cls(
            list(getattr(router, "providers", [])),
            is_healthy=healthy,
            circuit_open=circuit,
            **kwargs,
        )

    def _provider_name(self, provider: Any) -> str:
        return str(getattr(provider, "name", provider))

    def _healthy(self, provider: Any) -> bool:
        if self._is_healthy is not None:
            return bool(self._is_healthy(provider))
        healthy = getattr(provider, "health", None)
        if callable(healthy):
            try:
                return bool(healthy())
            except Exception:
                return False
        return bool(getattr(provider, "healthy", True))

    def _open(self, provider: Any) -> bool:
        if self._circuit_open is not None:
            return bool(self._circuit_open(provider))
        flag = getattr(provider, "circuit_open", None)
        if isinstance(flag, bool):
            return flag
        breaker = (
            getattr(provider, "circuit_breaker", None)
            or getattr(provider, "circuit", None)
        )
        if breaker is not None:
            allow = getattr(breaker, "allow_request", None)
            if callable(allow):
                return not bool(allow())
            state = getattr(breaker, "state", None)
            if state is not None:
                return str(state) == "open"
        state = getattr(provider, "circuit_state", None)
        return str(state) == "open" if state is not None else False

    @staticmethod
    def _is_cloud(provider: Any) -> bool:
        return "cloud" in (getattr(provider, "tags", None) or [])

    def candidates(self, *, local_only: bool = False) -> list[Any]:
        """Apply the hard constraints before any bandit exploration."""
        result = []
        for provider in self.providers:
            if not self._healthy(provider):
                continue
            if self._open(provider):
                continue
            if local_only and (
                self._is_cloud(provider)
                or not bool(getattr(provider, "local_only_ok", True))
            ):
                continue
            result.append(provider)
        return result

    # ---------------------------------------------------------------- selection
    @staticmethod
    def context_key(task_context: Any = None, context: str | None = None) -> str:
        if context:
            return str(context)
        if task_context is None:
            return "default"
        if isinstance(task_context, Mapping):
            for key in ("context", "task_type", "task", "kind"):
                value = task_context.get(key)
                if value:
                    return str(value)
            if task_context.get("local_only"):
                return "local_only"
            return "default"
        for attribute in ("context", "task_type", "task", "kind"):
            value = getattr(task_context, attribute, None)
            if value:
                return str(value)
        if bool(getattr(task_context, "local_only", False)):
            return "local_only"
        return "default"

    def _arm(self, context: str, name: str) -> ArmStats:
        return self._stats.setdefault(context, {}).setdefault(name, ArmStats())

    def expected_latency_ms(self, provider: Any, context: str) -> float | None:
        """Best estimate of this provider's latency, or ``None`` if unknown.

        A measured mean from this router wins; otherwise the provider's own
        ``ewma_ms``/``expected_latency_ms`` is used. Unknown means the deadline
        cannot exclude it, not that it is fast.
        """
        measured = self._arm(context, self._provider_name(provider)).mean_latency_ms
        if measured is not None:
            return measured
        for attribute in ("ewma_ms", "expected_latency_ms"):
            value = getattr(provider, attribute, None)
            if value is not None:
                try:
                    return float(value)
                except (TypeError, ValueError):
                    continue
        return None

    def _within_deadline(self, allowed: Sequence[Any], context: str,
                         deadline_ms: float | None) -> tuple[list[Any], list[str]]:
        """Drop providers whose expected latency cannot fit the deadline."""
        if deadline_ms is None:
            return list(allowed), []
        remaining = float(deadline_ms)
        if remaining <= 0.0:
            return [], [self._provider_name(item) for item in allowed]
        kept: list[Any] = []
        rejected: list[str] = []
        for provider in allowed:
            expected = self.expected_latency_ms(provider, context)
            if expected is None or expected <= remaining:
                kept.append(provider)
            else:
                rejected.append(self._provider_name(provider))
        return kept, rejected

    def _pick(self, allowed: Sequence[Any], context: str) -> Any:
        if not allowed:
            return None
        if self.strategy == "thompson":
            best = None
            best_value = -math.inf
            for provider in allowed:
                name = self._provider_name(provider)
                sample = self._arm(context, name).sample(
                    self._rng, self.config.exploration_sigma
                )
                if best is None or sample > best_value:
                    best, best_value = provider, sample
            return best
        # Epsilon-greedy: unplayed arms first (deterministic), then explore.
        unplayed = [
            provider for provider in allowed
            if self._arm(context, self._provider_name(provider)).pulls == 0
        ]
        if unplayed:
            return unplayed[0]
        if self.epsilon > 0 and self._rng.random() < self.epsilon:
            return self._rng.choice(list(allowed))
        return max(
            allowed,
            key=lambda provider: self._arm(
                context, self._provider_name(provider)
            ).mean_reward,
        )

    def select(self, task_id: str | None = None, task_context: Any = None, *,
               local_only: bool | None = None, context: str | None = None,
               deadline_ms: float | None = None) -> Any:
        """Return the chosen provider, or ``None`` when nothing is allowed.

        ``deadline_ms`` is the remaining task budget. Exploration and
        exploitation both draw only from edgegrip.providers whose expected latency fits
        inside it, so a random draw can never spend the deadline on an arm
        known to be slower than the task allows.
        """
        if local_only is None:
            if isinstance(task_context, Mapping):
                local_only = bool(task_context.get("local_only"))
            else:
                local_only = bool(getattr(task_context, "local_only", False))
        allowed = self.candidates(local_only=bool(local_only))
        context_name = self.context_key(task_context, context)
        allowed, rejected = self._within_deadline(
            allowed, context_name, deadline_ms
        )
        provider = self._pick(allowed, context_name)
        self.history.append({
            "task_id": task_id,
            "context": context_name,
            "local_only": bool(local_only),
            "deadline_ms": None if deadline_ms is None else float(deadline_ms),
            "candidates": [self._provider_name(item) for item in allowed],
            "rejected_deadline": rejected,
            "selected": self._provider_name(provider) if provider else None,
            "strategy": self.strategy,
        })
        return provider

    def observe(self, provider: Any, latency_ms: float, *, cost: float = 0.0,
                failed: bool = False, context: str | None = None,
                task_context: Any = None) -> float:
        """Record one measured outcome and return its reward."""
        name = self._provider_name(provider)
        context_name = self.context_key(task_context, context)
        reward = reward_for(
            latency_ms, cost, failed=failed,
            latency_weight=self.latency_weight,
            cost_weight=self.cost_weight,
            failure_penalty=self.failure_penalty,
        )
        self._arm(context_name, name).update(reward, latency_ms=float(latency_ms))
        return reward

    def stats(self, context: str | None = None) -> dict[str, dict[str, Any]]:
        contexts = [context] if context is not None else list(self._stats)
        out: dict[str, dict[str, Any]] = {}
        for name in contexts:
            out[name] = {
                arm: {
                    "pulls": stats.pulls,
                    "mean_reward": round(stats.mean_reward, 6),
                    "variance": round(stats.variance, 6),
                    "mean_latency_ms": (
                        None if stats.mean_latency_ms is None
                        else round(stats.mean_latency_ms, 6)
                    ),
                }
                for arm, stats in self._stats.get(name, {}).items()
            }
        return out


# ------------------------------------------------------------------ offline replay
@dataclass(frozen=True)
class ReplayArm:
    """One provider's logged outcome for one task."""

    provider: str
    latency_ms: float
    cost: float = 0.0
    failed: bool = False
    healthy: bool = True
    circuit_open: bool = False
    cloud: bool = False
    local_only_ok: bool = True
    cost_weight: float = 1.0
    ewma_ms: float | None = None

    @property
    def tags(self) -> list[str]:
        return ["cloud"] if self.cloud else ["local"]


@dataclass(frozen=True)
class ReplayStep:
    """One logged task with an outcome for every provider that was available."""

    task_id: str
    arms: tuple[ReplayArm, ...] | list[ReplayArm]
    context: str = "default"
    local_only: bool = False

    def allowed(self) -> list[ReplayArm]:
        return [
            arm for arm in self.arms
            if arm.healthy
            and not arm.circuit_open
            and not (self.local_only and (arm.cloud or not arm.local_only_ok))
        ]


def _replay_provider(arm: ReplayArm) -> Any:
    from types import SimpleNamespace

    return SimpleNamespace(
        name=arm.provider,
        tags=list(arm.tags),
        local_only_ok=arm.local_only_ok,
        cost_weight=arm.cost_weight,
        ewma_ms=arm.ewma_ms,
    )


def _ewma_pick(arms: Iterable[ReplayArm],
               scores: Mapping[str, float] | None = None) -> ReplayArm | None:
    scores = scores or {}
    candidates = []
    for arm in arms:
        value = scores.get(arm.provider, arm.ewma_ms)
        if value is None:
            continue
        candidates.append((arm, float(value)))
    if not candidates:
        return None
    return min(
        candidates,
        key=lambda item: item[1] * float(item[0].cost_weight or 1.0),
    )[0]


def offline_replay(
    steps: Sequence[ReplayStep],
    *,
    strategy: str = "epsilon_greedy",
    epsilon: float = 0.1,
    failure_penalty: float = 1.0,
    latency_weight: float = 1.0,
    cost_weight: float = 1.0,
    seed: int = 7,
    ewma_alpha: float = 0.3,
) -> dict[str, Any]:
    """Replay logged per-provider outcomes through bandit and EWMA policies.

    **This comparison is biased and is only a sanity check.** Production logs
    record the outcome of the provider that was actually chosen, so a counter-
    factual outcome for a provider the policy did not call does not exist. The
    replay therefore either uses synthetic per-provider rows (as the tests do)
    or extrapolates from whatever rows were logged; neither proves that the
    bandit improves a real deployment. The returned ``caveat`` string says so,
    and ``bandit_better_steps``/``win_rate`` are arithmetic over this biased
    sample.

    Both policies see the same allowed arms (healthy, circuit closed, local
    rule) and the same observed reward. The bandit learns online from the arms
    it picks; EWMA picks the lowest ``ewma_ms * cost_weight`` and updates that
    provider's EWMA with the observed latency after each step.
    """
    providers: dict[str, Any] = {}
    for step in steps:
        for arm in step.arms:
            providers.setdefault(arm.provider, _replay_provider(arm))
    bandit = BanditRouter(
        list(providers.values()),
        strategy=strategy,
        epsilon=epsilon,
        failure_penalty=failure_penalty,
        latency_weight=latency_weight,
        cost_weight=cost_weight,
        seed=seed,
    )

    ewma: dict[str, float] = {}
    for arm in [arm for step in steps for arm in step.arms]:
        if arm.ewma_ms is not None:
            ewma.setdefault(arm.provider, float(arm.ewma_ms))

    totals = {
        "bandit": {"reward": 0.0, "steps": 0, "failures": 0, "selections": {}},
        "ewma": {"reward": 0.0, "steps": 0, "failures": 0, "selections": {}},
    }
    detail: list[dict[str, Any]] = []
    bandit_better = 0

    for step in steps:
        allowed = step.allowed()
        if not allowed:
            detail.append({"task_id": step.task_id, "bandit": None, "ewma": None})
            continue

        bandit_provider = bandit._pick([_replay_provider(arm) for arm in allowed],
                                       step.context)
        bandit_arm = next(
            (arm for arm in allowed if arm.provider == getattr(bandit_provider, "name", None)),
            None,
        )
        ewma_arm = _ewma_pick(allowed, ewma)
        if ewma_arm is None:
            ewma_arm = min(allowed, key=lambda arm: float(arm.latency_ms))

        def outcome(arm: ReplayArm) -> float:
            return reward_for(
                arm.latency_ms, arm.cost, failed=arm.failed,
                latency_weight=latency_weight, cost_weight=cost_weight,
                failure_penalty=failure_penalty,
            )

        bandit_reward = outcome(bandit_arm) if bandit_arm else None
        ewma_reward = outcome(ewma_arm)
        if bandit_arm is not None:
            bandit.observe(
                _replay_provider(bandit_arm), bandit_arm.latency_ms,
                cost=bandit_arm.cost, failed=bandit_arm.failed,
                context=step.context,
            )
            totals["bandit"]["reward"] += bandit_reward
            totals["bandit"]["steps"] += 1
            totals["bandit"]["failures"] += 1 if bandit_arm.failed else 0
            totals["bandit"]["selections"][bandit_arm.provider] = (
                totals["bandit"]["selections"].get(bandit_arm.provider, 0) + 1
            )
        totals["ewma"]["reward"] += ewma_reward
        totals["ewma"]["steps"] += 1
        totals["ewma"]["failures"] += 1 if ewma_arm.failed else 0
        totals["ewma"]["selections"][ewma_arm.provider] = (
            totals["ewma"]["selections"].get(ewma_arm.provider, 0) + 1
        )
        for chosen in (bandit_arm, ewma_arm):
            if chosen is None:
                continue
            ewma[chosen.provider] = (
                float(ewma_alpha) * float(chosen.latency_ms)
                + (1.0 - float(ewma_alpha)) * ewma.get(
                    chosen.provider, float(chosen.latency_ms)
                )
            )
        if bandit_reward is not None and bandit_reward > ewma_reward:
            bandit_better += 1
        detail.append({
            "task_id": step.task_id,
            "context": step.context,
            "allowed": [arm.provider for arm in allowed],
            "bandit": bandit_arm.provider if bandit_arm else None,
            "bandit_reward": round(bandit_reward, 6) if bandit_reward is not None else None,
            "ewma": ewma_arm.provider,
            "ewma_reward": round(ewma_reward, 6),
        })

    for name in ("bandit", "ewma"):
        entry = totals[name]
        entry["mean_reward"] = round(
            entry["reward"] / entry["steps"], 6
        ) if entry["steps"] else 0.0
        entry["reward"] = round(entry["reward"], 6)
    compared = len([item for item in detail if item.get("bandit") is not None])
    return {
        "steps": len(steps),
        "caveat": (
            "Offline replay is biased: only the chosen provider's outcome is "
            "logged, so counterfactual arms are extrapolated. Treat it as a "
            "sanity check of the reward arithmetic and constraints, not as "
            "proof that the bandit improves edgegrip.routing."
        ),
        "bandit": totals["bandit"],
        "ewma": totals["ewma"],
        "bandit_better_steps": bandit_better,
        "win_rate": round(bandit_better / compared, 6) if compared else 0.0,
        "detail": detail,
        "config": {
            "strategy": strategy,
            "epsilon": epsilon,
            "failure_penalty": failure_penalty,
            "latency_weight": latency_weight,
            "cost_weight": cost_weight,
            "seed": seed,
        },
    }


# ------------------------------------------------------------------- live A/B
class LiveABSwitch:
    """Deterministic task-id split between the bandit and EWMA arms."""

    def __init__(self, *, mode: str = "ab", bandit_fraction: float = 0.5,
                 seed: str = "phase8-ab"):
        if float(bandit_fraction) < 0 or float(bandit_fraction) > 1:
            raise ValueError("bandit_fraction must be between 0 and 1")
        self.mode = self._checked_mode(mode)
        self.bandit_fraction = float(bandit_fraction)
        self.seed = str(seed)

    @staticmethod
    def _checked_mode(mode: str) -> str:
        value = str(mode).strip().lower()
        if value not in AB_MODES:
            raise ValueError(f"mode must be one of {', '.join(AB_MODES)}")
        return value

    def set_mode(self, mode: str, *, bandit_fraction: float | None = None) -> None:
        """Flip live traffic without restarting the router."""
        self.mode = self._checked_mode(mode)
        if bandit_fraction is not None:
            if not 0.0 <= float(bandit_fraction) <= 1.0:
                raise ValueError("bandit_fraction must be between 0 and 1")
            self.bandit_fraction = float(bandit_fraction)

    def assign(self, task_id: str | None) -> str:
        if self.mode in {"bandit", "ewma"}:
            return self.mode
        if self.bandit_fraction <= 0.0:
            return "ewma"
        if self.bandit_fraction >= 1.0:
            return "bandit"
        token = str(task_id if task_id is not None else "anonymous")
        digest = hashlib.sha256(f"{self.seed}:{token}".encode("utf-8")).hexdigest()
        bucket = int(digest[:16], 16) / float(1 << 64)
        return "bandit" if bucket < self.bandit_fraction else "ewma"

    def status(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "bandit_fraction": self.bandit_fraction,
            "seed": self.seed,
        }


@dataclass
class ABChoice:
    arm: str
    provider: Any
    strategy: str

    @property
    def provider_name(self) -> str | None:
        return getattr(self.provider, "name", None) if self.provider is not None else None


class LiveABRouter:
    """Route each task to the bandit or the EWMA preference, per the switch."""

    def __init__(self, bandit: BanditRouter, switch: LiveABSwitch | None = None,
                 *, ewma_scores: Mapping[str, float] | None = None):
        self.bandit = bandit
        self.switch = switch or LiveABSwitch()
        self.ewma_scores = dict(ewma_scores or {})

    def _ewma_choice(self, local_only: bool, context: str | None = None,
                     deadline_ms: float | None = None) -> Any:
        allowed = self.bandit.candidates(local_only=local_only)
        context_name = self.bandit.context_key(context=context)
        allowed, _rejected = self.bandit._within_deadline(
            allowed, context_name, deadline_ms
        )
        if not allowed:
            return None
        def score(provider: Any) -> float:
            name = getattr(provider, "name", str(provider))
            ewma = self.ewma_scores.get(name)
            if ewma is None:
                ewma = getattr(provider, "ewma_ms", None)
            if ewma is None:
                ewma = math.inf
            cost = float(getattr(provider, "cost_weight", 1.0) or 1.0)
            return float(ewma) * cost
        return min(allowed, key=score)

    def choose(self, task_id: str | None = None, task_context: Any = None, *,
               local_only: bool | None = None, context: str | None = None,
               deadline_ms: float | None = None) -> ABChoice:
        if local_only is None:
            if isinstance(task_context, Mapping):
                local_only = bool(task_context.get("local_only"))
            else:
                local_only = bool(getattr(task_context, "local_only", False))
        arm = self.switch.assign(task_id)
        if arm == "bandit":
            provider = self.bandit.select(
                task_id, task_context, local_only=local_only, context=context,
                deadline_ms=deadline_ms,
            )
            return ABChoice("bandit", provider, "bandit")
        provider = self._ewma_choice(
            bool(local_only), context=context, deadline_ms=deadline_ms
        )
        if provider is None and arm == "ewma":
            # The switch must not silently fall back to the bandit; an empty
            # candidate set is reported as no provider.
            return ABChoice("ewma", None, "ewma")
        return ABChoice("ewma", provider, "ewma")

    def observe(self, choice: ABChoice, latency_ms: float, *, cost: float = 0.0,
                failed: bool = False, context: str | None = None,
                task_context: Any = None) -> float | None:
        """Only the bandit arm learns; the A/B comparison stays unbiased."""
        if choice.arm != "bandit" or choice.provider is None:
            return None
        return self.bandit.observe(
            choice.provider, latency_ms, cost=cost, failed=failed,
            context=context, task_context=task_context,
        )

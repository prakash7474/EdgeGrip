"""Optimized multi-provider router."""
from __future__ import annotations

import inspect
import logging
import os
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, List

from edgegrip.providers.base import Provider, ProviderResult

LOG = logging.getLogger("phase3.router")

DEFAULT_MIN_ATTEMPT_TIMEOUT_SEC = 0.2


@dataclass
class RouterResult:
    ok: bool
    label: str | None
    provider: str
    latency_ms: float
    attempts: int
    errors: List[str]
    failover_time_ms: float | None = None
    task_id: str | None = None
    decision: str | None = None
    attempt_timeouts_ms: List[float] | None = None
    # Confidence of the winning label, when the provider reports one. Kept for
    # the Phase 5b actuation policy; None means "not reported".
    score: float | None = None


class CircuitBreaker:
    def __init__(self, failure_threshold: int = 3, cooldown_sec: float = 10.0):
        self.failure_threshold = failure_threshold
        self.cooldown_sec = cooldown_sec
        self.failures = 0
        self.state = "closed"  # closed/open/half_open
        self.opened_at = 0.0
        self.lock = threading.Lock()

    def allow_request(self) -> bool:
        with self.lock:
            if self.state == "closed":
                return True
            if self.state == "open":
                if time.time() - self.opened_at >= self.cooldown_sec:
                    self.state = "half_open"
                    return True
                return False
            if self.state == "half_open":
                return True
            return True

    def record_success(self):
        with self.lock:
            self.failures = 0
            self.state = "closed"

    def record_failure(self):
        with self.lock:
            self.failures += 1
            if self.failures >= self.failure_threshold:
                self.state = "open"
                self.opened_at = time.time()

    def force_open(self):
        """Open immediately, e.g. after a credential failure that will not heal."""
        with self.lock:
            self.failures = max(self.failures, self.failure_threshold)
            self.state = "open"
            self.opened_at = time.time()


def _accepts_kwarg(fn: Any, name: str) -> bool:
    """Return True when ``fn`` can be called with keyword ``name``.

    Used instead of wrapping calls in ``except TypeError``: that pattern also
    catches TypeError raised *inside* the provider (for example by a bad
    string format) and silently retries the same slow provider.
    """
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return True
    return name in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


class Router:
    def __init__(self, providers: List[Provider], health_check: bool = True,
                 recheck_interval_sec: float = 5.0, window_size: int = 10,
                 failure_threshold: int = 3, cooldown_sec: float = 10.0,
                 ewma_alpha: float = 0.3, conflict_store: Any = None,
                 min_attempt_timeout_sec: float = DEFAULT_MIN_ATTEMPT_TIMEOUT_SEC,
                 rate_limit_backoff_sec: float = 0.25,
                 provider_filter: Any = None):
        if not providers:
            raise ValueError("No providers configured")
        self.providers = providers
        self.health_check = health_check
        self.recheck_interval_sec = float(recheck_interval_sec)
        self.window_size = int(window_size)
        self.ewma_alpha = float(ewma_alpha)
        self.conflict_store = conflict_store
        # Optional Phase 8 pinned-model filter. ``None`` keeps Phase 1-7
        # behavior exactly: every configured provider stays eligible.
        self.provider_filter = provider_filter
        self.min_attempt_timeout_sec = float(min_attempt_timeout_sec)
        self.rate_limit_backoff_sec = max(0.0, float(rate_limit_backoff_sec))
        self._rate_limit_delay = self.rate_limit_backoff_sec
        self._healthy_cache: Dict[str, bool] = {p.name: True for p in providers}
        self._last_check: Dict[str, float] = {p.name: 0.0 for p in providers}
        self._ewma: Dict[str, float] = {p.name: float('inf') for p in providers}
        self._cb: Dict[str, CircuitBreaker] = {p.name: CircuitBreaker(failure_threshold, cooldown_sec) for p in providers}
        self._ctx_ok: Dict[str, bool] = {}
        self._timeout_ok: Dict[str, bool] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        # Opt-in dashboard telemetry. Unset by default, so Phase 3 behavior is
        # unchanged; the writer drops events rather than blocking inference.
        self._telemetry = None
        telemetry_path = os.getenv("ROUTER_TELEMETRY_PATH", "").strip()
        if telemetry_path:
            try:
                from edgegrip.monitoring.telemetry import TelemetryWriter

                self._telemetry = TelemetryWriter(telemetry_path)
            except Exception:
                LOG.warning("Dashboard telemetry could not be enabled")
        if self.health_check:
            self._start_health_thread()

    def _emit(self, kind: str, **fields: Any) -> None:
        """Best-effort telemetry emit; never affects edgegrip.routing."""
        if self._telemetry is None:
            return
        try:
            self._telemetry.emit(kind, **fields)
        except Exception:
            pass

    def _start_health_thread(self):
        t = threading.Thread(target=self._health_loop, daemon=True)
        t.start()
        self._health_thread = t

    def _health_loop(self):
        while not self._stop.is_set():
            for p in self.providers:
                try:
                    ok = bool(p.health())
                except Exception:
                    ok = False
                with self._lock:
                    self._healthy_cache[p.name] = ok
                    self._last_check[p.name] = time.time()
                cb = self._cb.get(p.name)
                self._emit(
                    "provider_health", provider=p.name, healthy=ok,
                    circuit=cb.state if cb else "unknown",
                )
            time.sleep(self.recheck_interval_sec)

    def is_healthy(self, provider: Provider) -> bool:
        if not self.health_check:
            return True
        with self._lock:
            cached = self._healthy_cache.get(provider.name, True)
        return cached

    @staticmethod
    def _is_cloud(provider: Provider) -> bool:
        tags = getattr(provider, "tags", None) or []
        return "cloud" in tags

    def _order_providers(self, local_only: bool = False):
        healthy_list = []
        unhealthy_list = []
        for idx, p in enumerate(self.providers):
            # A local_only task never sees a cloud provider in its candidate
            # list, even when every local provider is unhealthy.
            if local_only and (self._is_cloud(p) or not getattr(p, "local_only_ok", True)):
                continue
            if self.is_healthy(p) and self._cb.get(p.name).allow_request():
                healthy_list.append((idx, p))
            else:
                unhealthy_list.append((idx, p))

        def healthy_key(item):
            idx, provider = item
            cost = float(getattr(provider, "cost_weight", 1.0) or 1.0)
            ewma = self._ewma.get(provider.name, float('inf'))
            # Healthy local providers always precede cloud edgegrip.providers. Within a
            # group, cost-weighted EWMA and then priority/declaration order win.
            return (
                1 if self._is_cloud(provider) else 0,
                ewma * cost,
                int(getattr(provider, "priority", 0) or 0),
                idx,
            )

        healthy_list_sorted = sorted(healthy_list, key=healthy_key)
        unhealthy_list_sorted = sorted(unhealthy_list, key=lambda x: x[0])
        return [p for _, p in healthy_list_sorted] + [p for _, p in unhealthy_list_sorted]

    @staticmethod
    def _task_is_local_only(task_context: Any) -> bool:
        if task_context is None:
            return False
        if isinstance(task_context, dict):
            if bool(task_context.get("local_only")):
                return True
            tags = task_context.get("tags") or []
            return "local_only" in tags
        if bool(getattr(task_context, "local_only", False)):
            return True
        tags = getattr(task_context, "tags", None) or []
        return "local_only" in tags

    def _attempt_timeout(self, deadline: float, remaining_providers: int) -> float | None:
        """Divide the remaining deadline across the providers still to try.

        The floor keeps an almost-expired deadline from producing a timeout so
        small that even a healthy local provider cannot answer.
        """
        if not deadline or remaining_providers <= 0:
            return None
        remaining = deadline - time.time()
        if remaining <= 0:
            return None
        return max(self.min_attempt_timeout_sec, remaining / remaining_providers)

    def _supports_context(self, provider: Provider) -> bool:
        cached = self._ctx_ok.get(provider.name)
        if cached is None:
            cached = _accepts_kwarg(provider.predict, "task_context")
            self._ctx_ok[provider.name] = cached
        return cached

    def _supports_timeout(self, provider: Provider) -> bool:
        cached = self._timeout_ok.get(provider.name)
        if cached is None:
            cached = _accepts_kwarg(provider.predict, "timeout")
            self._timeout_ok[provider.name] = cached
        return cached

    def _call_provider(self, provider: Provider, jpeg_bytes: bytes, task_context: Any,
                       attempt_timeout: float | None) -> ProviderResult:
        kwargs: dict[str, Any] = {}
        if task_context is not None and self._supports_context(provider):
            kwargs["task_context"] = task_context
        if attempt_timeout is not None and self._supports_timeout(provider):
            kwargs["timeout"] = attempt_timeout
        return provider.predict(jpeg_bytes, **kwargs)

    def predict(self, jpeg_bytes: bytes, task_context: Any = None) -> RouterResult:
        errors: List[str] = []
        total_start = time.perf_counter()
        attempts = 0
        failover_start = None
        failover_time_ms = None
        attempt_timeouts_ms: List[float] = []
        local_only = self._task_is_local_only(task_context)
        ordered = self._order_providers(local_only=local_only)
        if self.provider_filter is not None:
            allowed = []
            for provider in ordered:
                try:
                    ok = bool(self.provider_filter(provider))
                except Exception:
                    ok = False
                if ok:
                    allowed.append(provider)
                else:
                    errors.append(f"{provider.name}:provider_rejected")
            ordered = allowed
        req_task_id = None
        deadline = 0.0
        if task_context is not None:
            if isinstance(task_context, dict):
                req_task_id = task_context.get("task_id") or task_context.get("message_id")
                deadline = float(task_context.get("deadline", 0.0) or 0.0)
            else:
                req_task_id = getattr(task_context, "task_id", None)
                deadline = float(getattr(task_context, "deadline", 0.0) or 0.0)
        if local_only and not ordered:
            # The safe default path: never send a local_only task to cloud just
            # because no local provider is available.
            self._emit("provider_result", provider="none", ok=False,
                       error="local_only_no_local_provider", attempts=0)
            return RouterResult(
                ok=False, label=None, provider="none",
                latency_ms=round((time.perf_counter() - total_start) * 1000.0, 3),
                attempts=0, errors=["local_only_no_local_provider"],
                failover_time_ms=None,
                task_id=str(req_task_id) if req_task_id is not None else None,
                decision="safe_default", attempt_timeouts_ms=[],
            )
        if deadline and time.time() >= deadline:
            return RouterResult(
                ok=False, label=None, provider="none",
                latency_ms=round((time.perf_counter() - total_start) * 1000.0, 3),
                attempts=0, errors=["deadline_passed"], failover_time_ms=None,
                task_id=str(req_task_id) if req_task_id is not None else None,
                decision="safe_default", attempt_timeouts_ms=[],
            )
        for idx, provider in enumerate(ordered):
            if self.health_check and not self.is_healthy(provider):
                errors.append(f"{provider.name}:unhealthy")
                continue
            cb = self._cb.get(provider.name)
            if cb and not cb.allow_request():
                errors.append(f"{provider.name}:circuit_open")
                continue
            attempt_timeout = self._attempt_timeout(deadline, len(ordered) - idx)
            if attempt_timeout is not None:
                if deadline and time.time() >= deadline:
                    errors.append("deadline_passed_before_attempt")
                    break
                attempt_timeouts_ms.append(round(attempt_timeout * 1000.0, 3))
            attempts += 1
            if attempts >= 2 and failover_start is None:
                failover_start = time.perf_counter()
            try:
                res = self._call_provider(provider, jpeg_bytes, task_context, attempt_timeout)
                if res.ok:
                    # Phase 4: reject responses whose task_id does not match the request
                    if req_task_id is not None:
                        echoed = getattr(res, "task_id", None)
                        if echoed is not None and str(echoed) != str(req_task_id):
                            errors.append(f"{provider.name}:mismatch_task_id")
                            if self.conflict_store is not None:
                                try:
                                    self.conflict_store.record_discard(str(req_task_id), provider.name, "mismatch")
                                except Exception:
                                    LOG.warning("Failed to record mismatch discard for %s", req_task_id)
                            if cb:
                                cb.record_failure()
                            continue
                    if failover_start is not None:
                        failover_time_ms = round((time.perf_counter() - failover_start) * 1000.0, 3)
                    latency_ms = round((time.perf_counter() - total_start) * 1000.0, 3)
                    if cb:
                        cb.record_success()
                    self._rate_limit_delay = self.rate_limit_backoff_sec
                    with self._lock:
                        old = self._ewma.get(provider.name, latency_ms)
                        self._ewma[provider.name] = self.ewma_alpha * latency_ms + (1 - self.ewma_alpha) * old
                        ewma_ms = self._ewma[provider.name]
                    self._emit(
                        "provider_result", provider=provider.name, ok=True,
                        label=res.label, score=getattr(res, "score", None),
                        latency_ms=latency_ms, ewma_ms=ewma_ms,
                        circuit=cb.state if cb else "unknown", attempts=attempts,
                        task_id=str(req_task_id) if req_task_id is not None else None,
                    )
                    if failover_start is not None:
                        self._emit(
                            "failover", provider=provider.name, attempts=attempts,
                            failover_ms=failover_time_ms,
                            task_id=str(req_task_id) if req_task_id is not None else None,
                        )
                    return RouterResult(
                        ok=True,
                        label=res.label,
                        provider=res.provider_name or provider.name,
                        latency_ms=latency_ms,
                        attempts=attempts,
                        errors=errors,
                        failover_time_ms=failover_time_ms,
                        task_id=str(req_task_id) if req_task_id is not None else getattr(res, "task_id", None),
                        decision=res.label,
                        attempt_timeouts_ms=attempt_timeouts_ms,
                        score=getattr(res, "score", None),
                    )
                else:
                    error = str(res.error or "failed")
                    auth_failure = (
                        error == "auth_failure"
                        or getattr(res, "status_code", None) in (401, 403)
                    )
                    if auth_failure:
                        errors.append(f"{provider.name}:auth_failure")
                        if cb:
                            cb.force_open()
                        LOG.warning(
                            "Provider %s authentication failure (HTTP %s); circuit opened. "
                            "Check credential references and rotate, do not retry blindly.",
                            provider.name, getattr(res, "status_code", None),
                        )
                        self._emit(
                            "auth_failure", provider=provider.name,
                            status_code=getattr(res, "status_code", None),
                            severity="critical", attempts=attempts,
                            task_id=str(req_task_id) if req_task_id is not None else None,
                        )
                        continue
                    errors.append(f"{provider.name}:{error}")
                    if cb:
                        cb.record_failure()
                    self._emit(
                        "provider_result", provider=provider.name, ok=False,
                        error=error,
                        circuit=cb.state if cb else "unknown", attempts=attempts,
                    )
                    if error == "rate_limited":
                        # Back off before trying the next provider, bounded by
                        # the task deadline and a hard cap.
                        delay = min(self._rate_limit_delay, 5.0)
                        if deadline:
                            delay = min(delay, max(0.0, deadline - time.time()))
                        if idx < len(ordered) - 1 and delay > 0:
                            time.sleep(delay)
                        self._rate_limit_delay = min(
                            max(self.rate_limit_backoff_sec, self._rate_limit_delay * 2), 5.0
                        )
                    continue
            except Exception as e:
                errors.append(f"{provider.name}:{e}")
                if cb:
                    cb.record_failure()
                self._emit(
                    "provider_result", provider=provider.name, ok=False,
                    error=e.__class__.__name__,
                    circuit=cb.state if cb else "unknown", attempts=attempts,
                )
                continue
        latency_ms = round((time.perf_counter() - total_start) * 1000.0, 3)
        return RouterResult(ok=False, label=None, provider="none", latency_ms=latency_ms,
                            attempts=attempts, errors=errors, failover_time_ms=failover_time_ms,
                            task_id=str(req_task_id) if req_task_id is not None else None,
                            decision="safe_default" if local_only else None,
                            attempt_timeouts_ms=attempt_timeouts_ms)

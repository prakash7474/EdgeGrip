"""TC7.5–TC7.7 — local_only safety, auth failures, backoff and local-first."""

from __future__ import annotations

from dataclasses import dataclass, field

from edgegrip.providers.base import ProviderResult
from edgegrip.routing.router import Router


@dataclass
class FakeProvider:
    name: str
    tags: list[str] = field(default_factory=list)
    local_only_ok: bool = True
    cost_weight: float = 1.0
    priority: int = 0
    endpoint: str = "http://fake/predict"
    result: ProviderResult | None = None
    fail: bool = False
    calls: int = 0

    def health(self) -> bool:
        return True

    def predict(self, jpeg_bytes, task_context=None, timeout=None):
        self.calls += 1
        if self.fail:
            return ProviderResult(ok=False, error="http_503", provider_name=self.name)
        if self.result is not None:
            return self.result
        task_id = None
        if isinstance(task_context, dict):
            task_id = task_context.get("task_id")
        return ProviderResult(ok=True, label="bolt", latency_ms=5.0,
                              provider_name=self.name, task_id=task_id,
                              score=0.9)


class CaptureTelemetry:
    def __init__(self):
        self.events = []

    def emit(self, kind, **fields):
        self.events.append({"kind": kind, **fields})

    def close(self, timeout=1.0):
        pass


def test_tc7_5_local_only_never_reaches_a_cloud_provider():
    local = FakeProvider("local", tags=["local"], fail=True)
    cloud = FakeProvider("cloud", tags=["cloud"], local_only_ok=False)
    router = Router([cloud, local], health_check=False)

    result = router.predict(b"jpeg", {"task_id": "t-1", "local_only": True})
    assert not result.ok
    assert result.decision == "safe_default"
    assert local.calls == 1
    assert cloud.calls == 0
    assert "local_only_no_local_provider" not in result.errors


def test_tc7_5_local_only_with_only_cloud_takes_safe_default_without_a_call():
    cloud = FakeProvider("cloud", tags=["cloud"], local_only_ok=False)
    router = Router([cloud], health_check=False)

    result = router.predict(b"jpeg", {"task_id": "t-2", "local_only": True})
    assert not result.ok
    assert result.decision == "safe_default"
    assert result.attempts == 0
    assert "local_only_no_local_provider" in result.errors
    assert cloud.calls == 0


def test_tc7_6_401_and_403_are_auth_failures_not_blind_retries():
    telemetry = CaptureTelemetry()
    provider = FakeProvider(
        "needs-auth",
        tags=["local"],
        result=ProviderResult(ok=False, error="auth_failure", status_code=401,
                              provider_name="needs-auth"),
    )
    router = Router([provider], health_check=False)
    router._telemetry = telemetry

    first = router.predict(b"jpeg", {"task_id": "t-3"})
    assert not first.ok
    assert any("auth_failure" in error for error in first.errors)
    assert router._cb["needs-auth"].state == "open"
    assert any(event["kind"] == "auth_failure" for event in telemetry.events)
    assert provider.calls == 1

    # The open circuit makes the second task skip the provider: no blind retry.
    second = router.predict(b"jpeg", {"task_id": "t-4"})
    assert not second.ok
    assert provider.calls == 1
    assert any("circuit_open" in error for error in second.errors)


def test_tc7_6_403_is_classified_as_auth_failure():
    provider = FakeProvider(
        "forbidden",
        tags=["local"],
        result=ProviderResult(ok=False, error="forbidden-body", status_code=403,
                              provider_name="forbidden"),
    )
    router = Router([provider], health_check=False)
    result = router.predict(b"jpeg", {"task_id": "t-5"})
    assert any("auth_failure" in error for error in result.errors)
    assert router._cb["forbidden"].state == "open"


def test_tc7_6_429_backs_off_then_fails_over(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr("edgegrip.routing.router.time.sleep", sleeps.append)

    limited = FakeProvider(
        "limited",
        tags=["local"],
        result=ProviderResult(ok=False, error="rate_limited", status_code=429,
                              provider_name="limited"),
    )
    healthy = FakeProvider("healthy", tags=["local"])
    router = Router([limited, healthy], health_check=False,
                    rate_limit_backoff_sec=0.05)

    result = router.predict(b"jpeg", {"task_id": "t-6"})
    assert result.ok and result.provider == "healthy"
    assert sleeps and sleeps[0] > 0
    assert limited.calls == 1


def test_tc7_7_local_first_even_when_cloud_is_faster_then_fallback():
    cloud = FakeProvider("cloud", tags=["cloud"], local_only_ok=False)
    local = FakeProvider("local", tags=["local"])
    router = Router([cloud, local], health_check=False)
    router._ewma["cloud"] = 10.0
    router._ewma["local"] = 900.0

    first = router.predict(b"jpeg", {"task_id": "t-7"})
    assert first.ok and first.provider == "local"
    assert local.calls == 1 and cloud.calls == 0

    local.fail = True
    second = router.predict(b"jpeg", {"task_id": "t-8"})
    assert second.ok and second.provider == "cloud"
    assert local.calls == 2 and cloud.calls == 1


def test_tc7_7_cost_weight_orders_local_providers():
    cheap_slow = FakeProvider("cheap-slow", tags=["local"], cost_weight=1.0)
    expensive_fast = FakeProvider("expensive-fast", tags=["local"], cost_weight=5.0)
    router = Router([expensive_fast, cheap_slow], health_check=False)
    router._ewma["expensive-fast"] = 10.0   # 50 effective
    router._ewma["cheap-slow"] = 30.0       # 30 effective

    result = router.predict(b"jpeg", {"task_id": "t-9"})
    assert result.ok and result.provider == "cheap-slow"
    assert cheap_slow.calls == 1 and expensive_fast.calls == 0

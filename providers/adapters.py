"""Provider adapters for Phase 7.

Every adapter returns the existing normalized
:class:`phase3_router.providers.base.ProviderResult` and carries the task id in
the request body. The response body is checked for the echoed task id, because
managed services are free to strip custom headers.

``EdgeGripHTTPAdapter`` subclasses the existing
:class:`phase3_router.providers.http_provider.HTTPProvider`, so Phase 1-6
behaviour is unchanged for the edgegrip HTTP contract.
"""

from __future__ import annotations

import base64
import json
import time
from typing import Any, Mapping

import requests

from phase3_router.providers.base import ProviderResult
from phase3_router.providers.http_provider import HTTPProvider
from providers.auth import AuthError, AuthStrategy, make_auth_strategy
from providers.registry import ProviderConfig

_LABEL_KEYS = ("label", "prediction", "predicted_label", "class", "decision")
_SCORE_KEYS = ("confidence", "score", "probability", "confidence_score")


def task_id_of(task_context: Any) -> str | None:
    """Extract ``task_id`` from a dict or object task context."""
    if task_context is None:
        return None
    if isinstance(task_context, Mapping):
        value = task_context.get("task_id") or task_context.get("message_id")
    else:
        value = getattr(task_context, "task_id", None) or getattr(task_context, "message_id", None)
    return str(value) if value not in (None, "") else None


def _find_task_id(payload: Any, depth: int = 0) -> str | None:
    if depth > 4:
        return None
    if isinstance(payload, Mapping):
        value = payload.get("task_id")
        if value not in (None, ""):
            return str(value)
        for key in ("predictions", "prediction", "data", "result", "results",
                    "outputs", "instances"):
            if key in payload:
                found = _find_task_id(payload[key], depth + 1)
                if found is not None:
                    return found
    elif isinstance(payload, list):
        for item in payload:
            found = _find_task_id(item, depth + 1)
            if found is not None:
                return found
    return None


def _first_record(payload: Any, depth: int = 0) -> Mapping[str, Any] | None:
    if depth > 4:
        return None
    if isinstance(payload, list):
        for item in payload:
            found = _first_record(item, depth + 1)
            if found is not None:
                return found
        return None
    if not isinstance(payload, Mapping):
        return None
    if any(key in payload for key in _LABEL_KEYS):
        return payload
    for key in ("predictions", "prediction", "data", "result", "results",
                "outputs", "instances"):
        if key in payload:
            found = _first_record(payload[key], depth + 1)
            if found is not None:
                return found
    return None


def normalize_payload(payload: Any) -> tuple[str | None, float | None]:
    """Return ``(label, score)`` from a provider response body."""
    record = _first_record(payload)
    if record is None:
        return None, None
    label = None
    for key in _LABEL_KEYS:
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            label = value.strip()
            break
    score = None
    for key in _SCORE_KEYS:
        value = record.get(key)
        if value is None:
            continue
        try:
            score = float(value)
            break
        except (TypeError, ValueError):
            continue
    return label, score


def _retry_after(response: requests.Response) -> float | None:
    raw = response.headers.get("Retry-After", "").strip()
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        return None


class ProviderAdapter:
    """Interface shared by every Phase 7 provider adapter."""

    adapter_type = "base"

    def __init__(self, config: ProviderConfig, *,
                 session: requests.Session | None = None,
                 auth: AuthStrategy | None = None):
        self.config = config
        self.name = config.id
        self.endpoint = config.url
        self.tags = list(config.tags)
        self.priority = config.priority
        self.region = config.region
        self.local_only_ok = config.local_only_ok
        self.cost_weight = config.cost_weight
        self.timeout = float(config.timeout)
        self.health_url = config.health_url
        self._session = session or requests.Session()
        self._owns_session = session is None
        self.auth = auth or make_auth_strategy(
            config.auth, provider_region=config.region, session=self._session
        )
        self._last_auth_ok: bool | None = None
        self._last_auth_error: str | None = None

    # ------------------------------------------------------------------ core
    def predict(self, jpeg_bytes: bytes, task_context: Any = None,
                timeout: float | None = None) -> ProviderResult:
        raise NotImplementedError

    def health(self) -> bool:
        """Cheap liveness check; never sends a credential value in a log."""
        if not self.health_url:
            return self.auth.status().get("configured", False)
        try:
            headers = self.auth.headers("GET", self.health_url)
            response = self._session.get(
                self.health_url, headers=headers, timeout=(2.0, 2.0)
            )
            if response.status_code in (401, 403):
                self._last_auth_ok = False
                self._last_auth_error = f"HTTP {response.status_code} from health check"
                return False
            return response.status_code < 500
        except Exception:
            return False

    def refresh_credentials(self) -> bool:
        ok = bool(self.auth.refresh_credentials())
        self._last_auth_ok = ok
        self._last_auth_error = None if ok else "credential refresh failed"
        return ok

    def auth_status(self) -> dict[str, Any]:
        status = self.auth.status()
        if self._last_auth_ok is not None:
            status["last_auth_ok"] = self._last_auth_ok
        if self._last_auth_error and not status.get("last_error"):
            status["last_error"] = self._last_auth_error
        return status

    def test_connection(self) -> dict[str, Any]:
        """Test reachability and auth without returning any secret."""
        url = self.health_url or self._default_health_url()
        if not url:
            status = self.auth_status()
            return {
                "ok": bool(status.get("configured")),
                "provider": self.name,
                "auth": status,
                "detail": "no health URL configured; checked credentials only",
            }
        started = time.perf_counter()
        try:
            headers = self.auth.headers("GET", url)
            response = self._session.get(url, headers=headers, timeout=(3.0, 3.0))
            auth_ok = response.status_code not in (401, 403)
            self._last_auth_ok = auth_ok
            self._last_auth_error = (
                None if auth_ok else f"HTTP {response.status_code} from health check"
            )
            return {
                "ok": response.status_code < 500 and auth_ok,
                "provider": self.name,
                "status_code": response.status_code,
                "latency_ms": round((time.perf_counter() - started) * 1000.0, 3),
                "auth": self.auth_status(),
                "detail": "health check completed",
            }
        except AuthError as exc:
            self._last_auth_ok = False
            self._last_auth_error = str(exc)
            return {
                "ok": False,
                "provider": self.name,
                "auth": self.auth_status(),
                "detail": str(exc),
            }
        except requests.Timeout:
            return {
                "ok": False, "provider": self.name,
                "auth": self.auth_status(), "detail": "timeout",
            }
        except requests.RequestException as exc:
            return {
                "ok": False, "provider": self.name,
                "auth": self.auth_status(),
                "detail": f"connection failed: {exc.__class__.__name__}",
            }

    def close(self) -> None:
        if self._owns_session:
            self._session.close()

    # --------------------------------------------------------------- helpers
    def _default_health_url(self) -> str:
        return ""

    def _timeout_tuple(self, timeout: float | None) -> float | tuple[float, float]:
        if timeout is None:
            return (min(self.timeout, max(0.05, self.timeout * 0.25)), self.timeout)
        budget = max(0.05, float(timeout))
        connect = min(3.0, max(0.05, budget * 0.25))
        read = max(0.05, budget - connect)
        return (connect, read)

    @staticmethod
    def _fail(name: str, started: float, error: str,
              status_code: int | None = None, task_id: str | None = None,
              retry_after: float | None = None) -> ProviderResult:
        return ProviderResult(
            ok=False,
            latency_ms=round((time.perf_counter() - started) * 1000.0, 3),
            error=error,
            provider_name=name,
            status_code=status_code,
            task_id=task_id,
            retry_after=retry_after,
        )


class EdgeGripHTTPAdapter(HTTPProvider):
    """The existing edgegrip HTTP contract, with Phase 7 auth and metadata.

    The body stays raw JPEG bytes. The task id is sent in ``X-Task-Id`` and the
    response body is checked for the echo first (the response header is accepted
    for the legacy server). The server used for managed providers is free to
    strip headers; managed adapters therefore use JSON bodies instead.
    """

    adapter_type = "edgegrip_http"

    def __init__(self, config: ProviderConfig, *,
                 session: requests.Session | None = None,
                 auth: AuthStrategy | None = None):
        self.config = config
        self._phase7_session = session
        self.auth = auth or make_auth_strategy(
            config.auth, provider_region=config.region, session=session
        )
        super().__init__(
            config.id, config.url, timeout=config.timeout, session=session
        )
        self.tags = list(config.tags)
        self.priority = config.priority
        self.region = config.region
        self.local_only_ok = config.local_only_ok
        self.cost_weight = config.cost_weight
        self.health_url = config.health_url
        self._owns_session = session is None
        self._last_auth_ok: bool | None = None
        self._last_auth_error: str | None = None

    def _default_health_url(self) -> str:
        return self.endpoint.rsplit("/predict", 1)[0] + "/health"

    @staticmethod
    def _fail(name: str, started: float, error: str,
              status_code: int | None = None, task_id: str | None = None,
              retry_after: float | None = None) -> ProviderResult:
        return ProviderAdapter._fail(name, started, error, status_code, task_id,
                                     retry_after)

    def refresh_credentials(self) -> bool:
        ok = bool(self.auth.refresh_credentials())
        self._last_auth_ok = ok
        self._last_auth_error = None if ok else "credential refresh failed"
        return ok

    def health(self) -> bool:
        """Authenticated liveness probe for the edgegrip /health endpoint."""
        url = self.health_url or self._default_health_url()
        try:
            headers = self.auth.headers("GET", url)
            response = self._session.get(url, headers=headers, timeout=(2.0, 2.0))
            if response.status_code in (401, 403):
                self._last_auth_ok = False
                self._last_auth_error = f"HTTP {response.status_code} from health check"
                return False
            return response.status_code < 500
        except Exception:
            return False

    def auth_status(self) -> dict[str, Any]:
        status = self.auth.status()
        if self._last_auth_ok is not None:
            status["last_auth_ok"] = self._last_auth_ok
        if self._last_auth_error and not status.get("last_error"):
            status["last_error"] = self._last_auth_error
        return status

    def predict(self, jpeg_bytes: bytes, task_context: Any = None,
                timeout: float | None = None) -> ProviderResult:
        started = time.perf_counter()
        expected = task_id_of(task_context)
        try:
            headers = self.auth.headers("POST", self.endpoint, body=jpeg_bytes)
        except AuthError as exc:
            self._last_auth_ok = False
            self._last_auth_error = str(exc)
            return self._fail(self.name, started, "auth_failure", task_id=expected)
        if expected is not None:
            headers["X-Task-Id"] = expected
        effective = None
        if timeout is not None:
            budget = max(0.05, float(timeout))
            connect = min(self.connect_timeout, budget * 0.25)
            effective = (connect, max(0.05, budget - connect))
        try:
            response = self.client.predict(
                jpeg_bytes,
                image_name="router",
                task_context=task_context,
                extra_headers=headers,
                timeout_seconds=effective,
            )
        except Exception as exc:  # CloudClient normally catches these
            return self._fail(self.name, started, f"request:{exc.__class__.__name__}",
                              task_id=expected)

        status = response.status_code
        if status in (401, 403):
            self._last_auth_ok = False
            self._last_auth_error = f"HTTP {status}"
            return self._fail(self.name, started, "auth_failure",
                              status_code=status, task_id=response.task_id or expected)
        if status == 429:
            return self._fail(self.name, started, "rate_limited",
                              status_code=status, task_id=response.task_id)
        if status is not None and status >= 500:
            return self._fail(self.name, started, f"http_{status}",
                              status_code=status, task_id=response.task_id)
        if not response.ok:
            kind = response.error_kind or "request"
            if kind == "timeout":
                return self._fail(self.name, started, "timeout", status_code=status,
                                  task_id=response.task_id)
            return self._fail(self.name, started, kind, status_code=status,
                              task_id=response.task_id)

        # Check the response BODY first. The legacy endpoint also mirrors the
        # id in a header, but managed services may strip headers, so a missing
        # body echo is a failure rather than a fallback to the header.
        echoed = None
        prediction = getattr(response, "prediction", None)
        extra = getattr(prediction, "extra", None)
        if isinstance(extra, dict) and extra.get("task_id") not in (None, ""):
            echoed = str(extra["task_id"])
        if expected is not None:
            if echoed is None:
                return self._fail(self.name, started, "task_id_missing",
                                  status_code=status, task_id=response.task_id)
            if str(echoed) != str(expected):
                return self._fail(self.name, started, "task_id_mismatch",
                                  status_code=status, task_id=echoed)
        self._last_auth_ok = True
        self._last_auth_error = None
        return ProviderResult(
            ok=True,
            label=response.label,
            latency_ms=response.latency_ms,
            provider_name=self.name,
            status_code=status,
            task_id=echoed,
            score=response.confidence,
        )

    def test_connection(self) -> dict[str, Any]:
        return ProviderAdapter.test_connection(self)

    def close(self) -> None:
        if self._owns_session:
            try:
                self._session.close()
            except Exception:
                pass


class _JSONProviderAdapter(ProviderAdapter):
    """Base for managed services that accept a JSON body."""

    def build_payload(self, image_b64: str, task_id: str | None) -> dict[str, Any]:
        raise NotImplementedError

    def predict(self, jpeg_bytes: bytes, task_context: Any = None,
                timeout: float | None = None) -> ProviderResult:
        started = time.perf_counter()
        expected = task_id_of(task_context)
        payload = self.build_payload(base64.b64encode(jpeg_bytes).decode("ascii"), expected)
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        try:
            headers = {"Content-Type": "application/json", "Accept": "application/json"}
            headers.update(self.auth.headers("POST", self.endpoint, body=body,
                                             region=self.region))
        except AuthError as exc:
            self._last_auth_ok = False
            self._last_auth_error = str(exc)
            return self._fail(self.name, started, "auth_failure", task_id=expected)

        try:
            response = self._session.post(
                self.endpoint, data=body, headers=headers,
                timeout=self._timeout_tuple(timeout),
            )
        except requests.Timeout:
            return self._fail(self.name, started, "timeout", task_id=expected)
        except requests.ConnectionError:
            return self._fail(self.name, started, "connection", task_id=expected)
        except requests.RequestException as exc:
            return self._fail(self.name, started,
                              f"request:{exc.__class__.__name__}", task_id=expected)

        status = response.status_code
        if status in (401, 403):
            self._last_auth_ok = False
            self._last_auth_error = f"HTTP {status}"
            return self._fail(self.name, started, "auth_failure",
                              status_code=status, task_id=expected)
        if status == 429:
            return self._fail(self.name, started, "rate_limited", status_code=status,
                              task_id=expected, retry_after=_retry_after(response))
        if status >= 500:
            return self._fail(self.name, started, f"http_{status}",
                              status_code=status, task_id=expected)
        if status >= 400:
            return self._fail(self.name, started, f"http_{status}",
                              status_code=status, task_id=expected)
        try:
            response_payload = response.json()
        except ValueError:
            return self._fail(self.name, started, "invalid_response",
                              status_code=status, task_id=expected)

        echoed = _find_task_id(response_payload)
        if expected is not None:
            if echoed is None:
                return self._fail(self.name, started, "task_id_missing",
                                  status_code=status)
            if str(echoed) != str(expected):
                return self._fail(self.name, started, "task_id_mismatch",
                                  status_code=status, task_id=echoed)

        label, score = normalize_payload(response_payload)
        if not label:
            return self._fail(self.name, started, "invalid_response",
                              status_code=status, task_id=echoed)
        self._last_auth_ok = True
        self._last_auth_error = None
        return ProviderResult(
            ok=True,
            label=label,
            latency_ms=round((time.perf_counter() - started) * 1000.0, 3),
            provider_name=self.name,
            status_code=status,
            task_id=echoed,
            score=score,
        )


class SageMakerAdapter(_JSONProviderAdapter):
    """AWS SageMaker Runtime ``InvokeEndpoint`` with SigV4 per request."""

    adapter_type = "sagemaker"

    def build_payload(self, image_b64: str, task_id: str | None) -> dict[str, Any]:
        return {"image": image_b64, "image_encoding": "base64",
                "content_type": "image/jpeg", "task_id": task_id}


class AzureMLAdapter(_JSONProviderAdapter):
    """Azure ML online endpoint scoring URI with a key or Entra token."""

    adapter_type = "azureml"

    def build_payload(self, image_b64: str, task_id: str | None) -> dict[str, Any]:
        return {"image": image_b64, "image_encoding": "base64",
                "content_type": "image/jpeg", "task_id": task_id}


class VertexAdapter(_JSONProviderAdapter):
    """Vertex AI ``:predict`` with Google service-account credentials."""

    adapter_type = "vertex"

    def build_payload(self, image_b64: str, task_id: str | None) -> dict[str, Any]:
        return {
            "instances": [{
                "image_b64": image_b64,
                "image_encoding": "base64",
                "content_type": "image/jpeg",
                "task_id": task_id,
            }],
            "parameters": {},
        }


_ADAPTERS = {
    "edgegrip_http": EdgeGripHTTPAdapter,
    "sagemaker": SageMakerAdapter,
    "azureml": AzureMLAdapter,
    "vertex": VertexAdapter,
}


def build_adapter(config: ProviderConfig, *,
                  session: requests.Session | None = None,
                  auth: AuthStrategy | None = None) -> ProviderAdapter:
    try:
        adapter_class = _ADAPTERS[config.type]
    except KeyError as exc:
        raise ValueError(f"unsupported provider type: {config.type!r}") from exc
    return adapter_class(config, session=session, auth=auth)


def build_adapters(configs: list[ProviderConfig], **kwargs: Any) -> list[ProviderAdapter]:
    return [build_adapter(config, **kwargs) for config in configs]

"""HTTP checks against a deployed inference container.

These run from the dashboard process (not the browser) and are the only
network requests Phase 10 makes outside SSH. Phase 5a containers expose plain
HTTP, so the token travels unencrypted on this hop; the docs say so.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import requests

from .config import FleetConfig, Machine


def _host_for_url(machine: Machine) -> str:
    return f"[{machine.host}]" if ":" in machine.host else machine.host


class HttpChecks:
    def __init__(self, config: FleetConfig, *, sample_path: str | Path | None = None,
                 timeout_s: float = 8.0) -> None:
        self.config = config
        self.timeout_s = timeout_s
        self.sample_path = Path(sample_path) if sample_path else self._default_sample()

    @staticmethod
    def _default_sample() -> Path | None:
        candidates = sorted(Path("images").glob("*.jpg"))
        return candidates[0] if candidates else None

    def _session(self) -> requests.Session:
        session = requests.Session()
        session.trust_env = False  # never use ambient proxies for a fleet check
        return session

    def base_url(self, machine: Machine, port: int) -> str:
        return f"http://{_host_for_url(machine)}:{int(port)}"

    def _sample(self) -> tuple[str, bytes, str] | None:
        if not self.sample_path or not self.sample_path.is_file():
            return None
        return (self.sample_path.name, self.sample_path.read_bytes(), "image/jpeg")

    def health(self, machine: Machine, port: int) -> dict[str, Any]:
        started = time.perf_counter()
        try:
            response = self._session().get(
                self.base_url(machine, port) + "/health", timeout=self.timeout_s,
            )
        except requests.RequestException as exc:
            return {"ok": False, "status": 0, "error": exc.__class__.__name__,
                    "latency_ms": round((time.perf_counter() - started) * 1000, 1)}
        payload: Any = None
        try:
            payload = response.json()
        except ValueError:
            payload = None
        return {
            "ok": response.status_code == 200,
            "status": response.status_code,
            "payload": payload,
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
        }

    def _post_predict(self, machine: Machine, port: int, token: str = "") -> dict[str, Any]:
        sample = self._sample()
        started = time.perf_counter()
        headers = {"X-API-Token": token} if token else {}
        try:
            response = self._session().post(
                self.base_url(machine, port) + "/predict",
                headers=headers,
                files={"file": sample} if sample else None,
                timeout=self.timeout_s,
            )
        except requests.RequestException as exc:
            return {"ok": False, "status": 0, "error": exc.__class__.__name__,
                    "latency_ms": round((time.perf_counter() - started) * 1000, 1)}
        latency = round((time.perf_counter() - started) * 1000, 1)
        try:
            payload = response.json()
        except ValueError:
            payload = None
        return {"ok": True, "status": response.status_code, "payload": payload,
                "latency_ms": latency}

    def auth_without_token(self, machine: Machine, port: int) -> dict[str, Any]:
        result = self._post_predict(machine, port)
        result["rejected"] = result.get("status") == 401
        return result

    def inference(self, machine: Machine, port: int, token: str) -> dict[str, Any]:
        result = self._post_predict(machine, port, token=token)
        payload = result.get("payload") if isinstance(result.get("payload"), dict) else {}
        detections = payload.get("detections") if isinstance(payload.get("detections"), list) else []
        result["detection_count"] = len(detections)
        result["ok"] = bool(result.get("status") == 200 and result.get("ok"))
        return result

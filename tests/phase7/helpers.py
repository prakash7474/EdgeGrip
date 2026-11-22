"""Offline fake provider server and small test helpers for Phase 7."""

from __future__ import annotations

import contextlib
import json
import socket
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

TASK_ID_MISSING = object()


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_ready(host: str, port: int, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.25):
                return
        except OSError:
            time.sleep(0.03)
    raise RuntimeError(f"server did not start on {host}:{port}")


@dataclass
class FakeState:
    requests: list[dict[str, Any]] = field(default_factory=list)
    status: int = 200
    response: dict[str, Any] = field(default_factory=lambda: {"label": "bolt", "confidence": 0.91})
    echo_task_id: bool = True
    task_id_override: Any = None
    required_header: tuple[str, str] | None = None
    required_prefix: tuple[str, str] | None = None
    delay: float = 0.0
    retry_after: str = ""

    def check_auth(self, headers: dict[str, str]) -> bool:
        if self.required_header is not None:
            name, value = self.required_header
            if headers.get(name) != value:
                return False
        if self.required_prefix is not None:
            name, prefix = self.required_prefix
            if not str(headers.get(name) or "").startswith(prefix):
                return False
        return True


class _Handler(BaseHTTPRequestHandler):
    server_version = "FakeProvider/1.0"

    def log_message(self, *_args):  # silence test output
        return

    def _headers_dict(self) -> dict[str, str]:
        return {key: value for key, value in self.headers.items()}

    def _task_id(self, body: bytes, headers: dict[str, str]) -> str | None:
        try:
            payload = json.loads(body.decode("utf-8")) if body else {}
        except (ValueError, UnicodeDecodeError):
            payload = {}
        if isinstance(payload, dict):
            value = payload.get("task_id")
            if value:
                return str(value)
            instances = payload.get("instances")
            if isinstance(instances, list) and instances and isinstance(instances[0], dict):
                value = instances[0].get("task_id")
                if value:
                    return str(value)
        value = headers.get("X-Task-Id") or headers.get("x-task-id")
        return str(value) if value else None

    def _reply(self, body: bytes, headers: dict[str, str]) -> None:
        state: FakeState = self.server.state  # type: ignore[attr-defined]
        if state.delay:
            time.sleep(state.delay)
        if not state.check_auth(headers):
            self._send(401, {"detail": "Unauthorized"}, {})
            return
        if state.status != 200:
            extra = {"Retry-After": state.retry_after} if state.retry_after else {}
            self._send(state.status, {"detail": "forced failure"}, extra)
            return
        payload = dict(state.response)
        task_id = self._task_id(body, headers)
        if state.task_id_override is TASK_ID_MISSING:
            payload.pop("task_id", None)
        elif state.task_id_override is not None:
            payload["task_id"] = str(state.task_id_override)
        elif state.echo_task_id and task_id:
            payload["task_id"] = task_id
        extra = {"X-Task-Id": task_id} if task_id else {}
        self._send(200, payload, extra)

    def _send(self, status: int, payload: dict[str, Any], extra: dict[str, str]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for key, value in extra.items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        state: FakeState = self.server.state  # type: ignore[attr-defined]
        headers = self._headers_dict()
        state.requests.append({"method": "GET", "path": self.path,
                               "headers": headers, "body": b""})
        if not state.check_auth(headers):
            self._send(401, {"detail": "Unauthorized"}, {})
            return
        self._send(200, {"status": "ok"}, {})

    def do_POST(self):
        state: FakeState = self.server.state  # type: ignore[attr-defined]
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        headers = self._headers_dict()
        state.requests.append({"method": "POST", "path": self.path,
                               "headers": headers, "body": body})
        self._reply(body, headers)


class FakeProviderServer:
    def __init__(self) -> None:
        self.port = free_port()
        self.state = FakeState()
        self._server = ThreadingHTTPServer(("127.0.0.1", self.port), _Handler)
        self._server.state = self.state  # type: ignore[attr-defined]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def predict_url(self) -> str:
        return f"{self.base_url}/predict"

    def start(self) -> "FakeProviderServer":
        self._thread.start()
        wait_ready("127.0.0.1", self.port)
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    def requests(self, method: str | None = None) -> list[dict[str, Any]]:
        if method is None:
            return list(self.state.requests)
        return [item for item in self.state.requests if item["method"] == method]


@contextlib.contextmanager
def serve_fake_provider():
    server = FakeProviderServer().start()
    try:
        yield server
    finally:
        server.stop()


@contextlib.contextmanager
def serve_app(app):
    """Serve a FastAPI app on a free loopback port for API tests."""
    import uvicorn

    host, port = "127.0.0.1", free_port()
    server = uvicorn.Server(uvicorn.Config(
        app, host=host, port=port, log_level="warning", access_log=False,
    ))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        wait_ready(host, port)
        yield f"http://{host}:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)

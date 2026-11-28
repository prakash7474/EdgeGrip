"""Security helpers for the local web console.

The console is a local-only tool, but a browser on the same machine can still be
tricked into issuing a state-changing request by another page. This module adds:

* Host header validation (DNS rebinding),
* Origin validation for unsafe methods,
* a per-process CSRF token for unsafe methods,
* an append-only JSONL audit log of writes.

No request body is ever written to the audit log, so a secret cannot leak into
it. ``read_only`` blocks every unsafe method before the handler runs.
"""

from __future__ import annotations

import hmac
import json
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlsplit

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
LOOPBACK_HOSTNAMES = frozenset({"127.0.0.1", "localhost", "::1", "testserver"})
DEFAULT_AUDIT_PATH = Path(__file__).resolve().parent.parent / "logs" / "ui" / "ui_audit.jsonl"


def _hostname(value: str) -> str:
    """Return the lowercase hostname of a Host/Origin value, or ``""``."""
    text = str(value or "").strip()
    if not text:
        return ""
    if "://" not in text:
        text = "//" + text
    try:
        parsed = urlsplit(text)
        return (parsed.hostname or "").lower()
    except ValueError:
        return ""


def host_allowed(host_header: str, allowed: Iterable[str]) -> bool:
    """Accept loopback names, configured bind hosts and ``testserver``."""
    hostname = _hostname(host_header)
    if not hostname:
        # HTTP/1.1 requires Host, but a missing value is not a rebinding attack.
        return True
    if hostname in LOOPBACK_HOSTNAMES:
        return True
    return hostname in {str(item).strip().lower() for item in allowed}


def origin_allowed(origin: str, allowed: Iterable[str]) -> bool:
    """An Origin must be http(s) and resolve to an allowed host."""
    text = str(origin or "").strip()
    if text.lower() == "null":
        return False
    parsed_text = text if "://" in text else "//" + text
    try:
        parsed = urlsplit(parsed_text)
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"}:
        return False
    return host_allowed(parsed.netloc or parsed.path, allowed)


class AuditLog:
    """Append-only JSONL log: time, action, target, result. No bodies."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else DEFAULT_AUDIT_PATH
        self._lock = threading.Lock()

    def append(self, *, action: str, target: str, result: str) -> dict[str, Any]:
        record = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "action": str(action)[:120],
            "target": str(target)[:240],
            "result": str(result)[:120],
        }
        line = json.dumps(record, sort_keys=True, separators=(",", ":"))
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
            except OSError:
                # An audit failure must not turn a completed action into a 500,
                # but it must not be silent either: the caller can surface it.
                record["written"] = False
                return record
        record["written"] = True
        return record

    def rows(self, limit: int = 100) -> list[dict[str, Any]]:
        """Recent entries, newest last. A corrupt line is skipped."""
        if not self.path.is_file():
            return []
        rows: list[dict[str, Any]] = []
        try:
            with self.path.open("r", encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    try:
                        payload = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(payload, dict):
                        rows.append(payload)
        except OSError:
            return []
        return rows[-max(1, int(limit)):]


class SecurityPolicy:
    """Host/Origin/CSRF checks plus the read-only switch and audit log."""

    def __init__(
        self,
        *,
        allowed_hosts: Iterable[str] = (),
        csrf_mode: str = "browser",
        read_only: bool = False,
        audit_path: str | Path | None = None,
    ) -> None:
        if csrf_mode not in {"browser", "always"}:
            raise ValueError("csrf_mode must be 'browser' or 'always'")
        self.allowed_hosts = {
            str(item).strip().lower() for item in allowed_hosts if str(item).strip()
        } | set(LOOPBACK_HOSTNAMES)
        self.csrf_mode = csrf_mode
        self.read_only = bool(read_only)
        self.csrf_token = secrets.token_urlsafe(32)
        self.audit = AuditLog(audit_path)

    # ------------------------------------------------------------------ checks
    def browser_context(self, headers: Any) -> bool:
        """True when the request looks like a browser (so CSRF is reachable)."""
        return bool(
            headers.get("origin")
            or headers.get("sec-fetch-site")
            or headers.get("sec-fetch-mode")
        )

    def csrf_required(self, headers: Any) -> bool:
        return self.csrf_mode == "always" or self.browser_context(headers)

    def check_host(self, request: Any) -> tuple[int, str, dict[str, Any]] | None:
        """Reject an unexpected Host header (DNS rebinding)."""
        host = request.headers.get("host", "")
        if not host_allowed(host, self.allowed_hosts):
            return 400, "host", {
                "detail": "Host header is not accepted by this console.",
                "reason": "unexpected_host",
            }
        return None

    def check_write(self, request: Any) -> tuple[int, str, dict[str, Any]] | None:
        """Origin, CSRF and read-only checks for an unsafe method."""
        origin = request.headers.get("origin", "")
        if origin and not origin_allowed(origin, self.allowed_hosts):
            return 403, "origin", {
                "detail": "Origin is not this console; cross-origin writes are refused.",
                "reason": "bad_origin",
            }
        if self.csrf_required(request.headers):
            supplied = request.headers.get("x-csrf-token", "")
            if not hmac.compare_digest(supplied, self.csrf_token):
                return 403, "csrf", {
                    "detail": "CSRF token missing or wrong. Reload /api/session.",
                    "reason": "csrf",
                }
        if self.read_only:
            return 403, "read_only", {
                "detail": "This console is running in read-only mode; writes are disabled.",
                "reason": "read_only",
                "read_only": True,
            }
        return None

    def preflight(self, request: Any, *, unsafe: bool) -> tuple[int, str, dict[str, Any]] | None:
        """Host check plus the write checks when ``unsafe`` is true."""
        blocked = self.check_host(request)
        if blocked is not None:
            return blocked
        if not unsafe:
            return None
        return self.check_write(request)

    def audit_write(self, request: Any, *, result: str) -> dict[str, Any]:
        path = request.url.path
        target = path
        return self.audit.append(
            action=f"{request.method} {path}",
            target=target,
            result=result,
        )

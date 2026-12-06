"""SSH transport with explicit host-key confirmation.

Only the system OpenSSH client is used. Key material never enters Python: a
machine references a key path (opened by ``ssh``) or the ambient ``ssh-agent``.
A dedicated known-hosts file holds confirmed host keys. First contact returns
``fingerprint_required``; nothing is trusted until the caller confirms the
SHA256 fingerprint, and a changed key is refused.
"""

from __future__ import annotations

import base64
import hashlib
import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import FleetConfig, Machine


class FleetError(RuntimeError):
    code = "fleet_error"
    status_code = 400

    def __init__(self, message: str, *, detail: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.detail = detail or {}


class TransportUnavailable(FleetError):
    code = "transport_unavailable"
    status_code = 503


class FingerprintRequired(FleetError):
    code = "fingerprint_required"
    status_code = 409


class FingerprintMismatch(FleetError):
    code = "fingerprint_mismatch"
    status_code = 400


class HostKeyChanged(FleetError):
    code = "host_key_changed"
    status_code = 409


class SshFailure(FleetError):
    code = "ssh_failure"
    status_code = 502


@dataclass
class CommandResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""
    duration_ms: float = 0.0

    def ok(self) -> bool:
        return self.returncode == 0


@dataclass
class HostKey:
    host: str
    key_type: str
    blob: str
    fingerprint: str
    line: str = ""
    known: bool = False

    def public(self) -> dict[str, Any]:
        return {
            "key_type": self.key_type,
            "fingerprint": self.fingerprint,
            "known": self.known,
        }


def fingerprint_for_blob(blob: str) -> str:
    try:
        raw = base64.b64decode(blob.encode("ascii"), validate=True)
    except (ValueError, UnicodeError) as exc:
        raise ValueError("host key is not valid base64") from exc
    digest = hashlib.sha256(raw).digest()
    return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")


def known_host_token(machine: Machine) -> str:
    return machine.host if machine.port == 22 else f"[{machine.host}]:{machine.port}"


def parse_host_key_line(line: str, *, host_token: str, known: bool = False) -> HostKey | None:
    text = line.strip()
    if not text or text.startswith("#") or text.startswith("@"):
        return None
    parts = text.split()
    if len(parts) < 3:
        return None
    key_type, blob = parts[1], parts[2]
    try:
        fingerprint = fingerprint_for_blob(blob)
    except ValueError:
        return None
    return HostKey(
        host=host_token,
        key_type=key_type,
        blob=blob,
        fingerprint=fingerprint,
        line=f"{host_token} {key_type} {blob}".strip(),
        known=known,
    )


class KnownHosts:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def _ensure(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.write_text("", encoding="utf-8")
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass

    def entries(self, machine: Machine) -> list[HostKey]:
        if not self.path.is_file():
            return []
        token = known_host_token(machine)
        rows: list[HostKey] = []
        for line in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.split()
            if len(parts) < 3 or parts[0] != token:
                continue
            parsed = parse_host_key_line(line, host_token=token, known=True)
            if parsed is not None:
                rows.append(parsed)
        return rows

    def matches(self, machine: Machine, key: HostKey) -> bool:
        return any(
            entry.key_type == key.key_type and entry.blob == key.blob
            for entry in self.entries(machine)
        )

    def add(self, machine: Machine, keys: list[HostKey]) -> None:
        self._ensure()
        token = known_host_token(machine)
        existing = {(entry.key_type, entry.blob) for entry in self.entries(machine)}
        lines = [f"{token} {key.key_type} {key.blob}" for key in keys
                 if (key.key_type, key.blob) not in existing]
        if not lines:
            return
        with self.path.open("a", encoding="utf-8", newline="\n") as handle:
            for line in lines:
                handle.write(line + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass


class OpenSSHTransport:
    """Runs only validated step commands through the OpenSSH client."""

    def __init__(self, config: FleetConfig) -> None:
        self.config = config
        self.known_hosts = KnownHosts(config.known_hosts_path)

    # ------------------------------------------------------------- host keys
    def _run_local(self, argv: list[str], timeout: float) -> CommandResult:
        started = time.perf_counter()
        try:
            proc = subprocess.run(
                argv, capture_output=True, text=True, timeout=timeout,
                env={**os.environ, "LC_ALL": "C"},
            )
        except FileNotFoundError as exc:
            raise TransportUnavailable(f"{argv[0]} is not installed") from exc
        except subprocess.TimeoutExpired as exc:
            raise SshFailure("host key scan timed out") from exc
        return CommandResult(
            proc.returncode, proc.stdout, proc.stderr,
            (time.perf_counter() - started) * 1000.0,
        )

    def scan(self, machine: Machine) -> list[HostKey]:
        if not shutil.which(self.config.keyscan_bin):
            raise TransportUnavailable(
                f"{self.config.keyscan_bin} is not installed; host keys cannot be verified"
            )
        result = self._run_local(
            [self.config.keyscan_bin, "-T", "6", "-p", str(machine.port), machine.host],
            timeout=10.0,
        )
        token = known_host_token(machine)
        keys: list[HostKey] = []
        seen: set[str] = set()
        for line in result.stdout.splitlines():
            parsed = parse_host_key_line(line, host_token=token)
            if parsed is None or parsed.key_type in seen:
                continue
            seen.add(parsed.key_type)
            parsed.known = self.known_hosts.matches(machine, parsed)
            keys.append(parsed)
        order = {"ssh-ed25519": 0, "ecdsa-sha2-nistp256": 1, "ssh-rsa": 2}
        keys.sort(key=lambda key: (order.get(key.key_type, 9), key.key_type))
        if not keys:
            raise SshFailure(
                "no host key was returned; check the host, port and network path",
                detail={"stderr": result.stderr.strip()[:300]},
            )
        return keys

    def confirm(
        self, machine: Machine, fingerprint: str, *, trust: bool,
    ) -> list[HostKey]:
        keys = self.scan(machine)
        match = next((key for key in keys if key.fingerprint == fingerprint), None)
        if match is None:
            raise FingerprintMismatch(
                "the supplied fingerprint does not match any key the host presented",
                detail={"fingerprints": [key.fingerprint for key in keys]},
            )
        stored = self.known_hosts.entries(machine)
        if stored:
            if not self.known_hosts.matches(machine, match):
                raise HostKeyChanged(
                    "the host presented a key that differs from the saved known-hosts entry",
                    detail={"stored": [entry.fingerprint for entry in stored],
                            "presented": [key.fingerprint for key in keys]},
                )
        else:
            if not trust:
                raise FingerprintRequired(
                    "confirm the host key fingerprint before the first connection",
                    detail={"fingerprint": match.fingerprint, "key_type": match.key_type,
                            "fingerprints": [key.fingerprint for key in keys]},
                )
            self.known_hosts.add(machine, keys)
        return keys

    def assert_known(self, machine: Machine) -> None:
        stored = self.known_hosts.entries(machine)
        if not stored:
            keys = self.scan(machine)
            raise FingerprintRequired(
                "confirm the host key fingerprint before the first connection",
                detail={"fingerprint": keys[0].fingerprint, "key_type": keys[0].key_type,
                        "fingerprints": [key.fingerprint for key in keys]},
            )
        # A stored entry is required. `ssh` itself verifies the presented key
        # against known_hosts with StrictHostKeyChecking=yes, and `run()` maps
        # its "host key verification failed" exit to HostKeyChanged. Avoid a
        # second keyscan on every command; re-confirmation scans explicitly.
        return None

    # -------------------------------------------------------------- commands
    def run_bytes(
        self, machine: Machine, command: str, *, stdin: bytes | None = None,
        timeout_s: float = 30.0,
    ) -> tuple[int, bytes, bytes]:
        result = self.run(machine, command, stdin=stdin, timeout_s=timeout_s)
        return result.returncode, result.stdout.encode("utf-8"), result.stderr.encode("utf-8")

    def run(
        self, machine: Machine, command: str, *, stdin: bytes | None = None,
        timeout_s: float = 30.0,
    ) -> CommandResult:
        if not shutil.which(self.config.ssh_bin):
            raise TransportUnavailable(f"{self.config.ssh_bin} is not installed")
        self.assert_known(machine)
        argv = [
            self.config.ssh_bin,
            "-p", str(machine.port),
            "-o", "BatchMode=yes",
            "-o", "StrictHostKeyChecking=yes",
            "-o", f"UserKnownHostsFile={self.config.known_hosts_path}",
            "-o", "GlobalKnownHostsFile=/dev/null",
            "-o", "LogLevel=ERROR",
            "-o", f"ConnectTimeout={int(self.config.connect_timeout_s)}",
            "-o", "ServerAliveInterval=5",
            "-o", "ServerAliveCountMax=2",
        ]
        if machine.key_path:
            argv += ["-i", machine.key_path]
        argv += [f"{machine.user}@{machine.host}", command]
        started = time.perf_counter()
        try:
            proc = subprocess.run(
                argv, input=stdin, capture_output=True, timeout=timeout_s,
                env={**os.environ, "LC_ALL": "C"},
            )
        except subprocess.TimeoutExpired as exc:
            raise SshFailure(
                f"remote step timed out after {int(timeout_s)} s",
                detail={"code": "timeout"},
            ) from exc
        except FileNotFoundError as exc:
            raise TransportUnavailable(f"{self.config.ssh_bin} is not installed") from exc
        stdout = (proc.stdout or b"").decode("utf-8", errors="replace")
        stderr = (proc.stderr or b"").decode("utf-8", errors="replace")
        if proc.returncode != 0 and (
            "HOST IDENTIFICATION HAS CHANGED" in stderr
            or "host key verification failed" in stderr.lower()
        ):
            raise HostKeyChanged(
                "SSH refused the host key; it may have changed since confirmation",
                detail={"stderr": stderr.strip()[:300]},
            )
        return CommandResult(
            proc.returncode, stdout, stderr,
            (time.perf_counter() - started) * 1000.0,
        )


class LocalTransport:
    """The same allowlisted commands, executed on this machine without SSH."""

    def __init__(self) -> None:
        self._shell = shutil.which("sh") or shutil.which("bash")

    def assert_known(self, machine: Machine) -> None:
        return None

    def scan(self, machine: Machine) -> list[HostKey]:
        return []

    def confirm(self, machine: Machine, fingerprint: str, *, trust: bool) -> list[HostKey]:
        if fingerprint:
            raise FingerprintMismatch("the local machine has no SSH host key")
        return []

    def run(
        self, machine: Machine, command: str, *, stdin: bytes | None = None,
        timeout_s: float = 30.0,
    ) -> CommandResult:
        code, stdout, stderr = self.run_bytes(
            machine, command, stdin=stdin, timeout_s=timeout_s,
        )
        return CommandResult(code, stdout.decode("utf-8", errors="replace"),
                             stderr.decode("utf-8", errors="replace"))

    def run_bytes(
        self, machine: Machine, command: str, *, stdin: bytes | None = None,
        timeout_s: float = 30.0,
    ) -> tuple[int, bytes, bytes]:
        if not self._shell:
            raise TransportUnavailable(
                "a POSIX shell (sh) is required for the local runbook"
            )
        started = time.perf_counter()
        try:
            proc = subprocess.run(
                [self._shell, "-lc", command], input=stdin,
                capture_output=True, timeout=timeout_s,
                env={**os.environ, "LC_ALL": "C"},
            )
        except subprocess.TimeoutExpired as exc:
            raise SshFailure(
                f"local step timed out after {int(timeout_s)} s",
                detail={"code": "timeout"},
            ) from exc
        return proc.returncode, proc.stdout or b"", proc.stderr or b""

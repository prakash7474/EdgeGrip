"""Phase 10 fixtures: a deterministic fake SSH transport and checks."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from edgegrip.fleet.config import FleetConfig, MachineStore
from edgegrip.fleet.manager import FleetManager
from edgegrip.fleet.ssh import CommandResult, FingerprintRequired, HostKey

IMAGE = "registry.example/edgegrip@sha256:" + "a" * 64


class FakeTransport:
    def __init__(self) -> None:
        self.commands: list[str] = []
        self.stdin: list[bytes] = []
        self.known = False
        self.fingerprint = "SHA256:" + "f" * 43
        self.health_ok = True
        self.has_gpu = False
        self.pull_ok = True
        self.block: threading.Event | None = None
        self.started: threading.Event | None = None
        self.delay_s = 0.0

    def keys(self, known: bool = False) -> list[HostKey]:
        return [HostKey("10.0.0.5", "ssh-ed25519", "AAAA", self.fingerprint, known=known)]

    def scan(self, machine):
        return self.keys(self.known)

    def confirm(self, machine, fingerprint, *, trust):
        if fingerprint != self.fingerprint:
            from edgegrip.fleet.ssh import FingerprintMismatch

            raise FingerprintMismatch("wrong fingerprint")
        if not trust:
            raise FingerprintRequired("confirm first", detail={"fingerprint": fingerprint})
        self.known = True
        return self.keys(True)

    def assert_known(self, machine):
        if not self.known:
            raise FingerprintRequired(
                "confirm the host key fingerprint before the first connection",
                detail={"fingerprint": self.fingerprint},
            )

    def run(self, machine, command, *, stdin=None, timeout_s=30.0):
        self.commands.append(command)
        self.stdin.append(stdin or b"")
        if self.block is not None:
            if self.started is not None:
                self.started.set()
            self.block.wait(5)
        if command.startswith("printf 'os="):
            gpu = "NVIDIA A10G" if self.has_gpu else "none"
            return CommandResult(0, f"os=Ubuntu 22.04\ndocker=Docker version 29.0\n"
                                    f"disk=x 10% /\ngpu={gpu}\n")
        if command == "printf 'edgegrip-ok'":
            return CommandResult(0, "edgegrip-ok")
        if command.startswith("docker pull"):
            return CommandResult(0 if self.pull_ok else 1, "pulled" if self.pull_ok else "",
                                 "" if self.pull_ok else "pull failed")
        if command.startswith("docker save"):
            return CommandResult(1, "", "no local image")
        if command == "docker load":
            return CommandResult(0, "loaded")
        if command.startswith("LC_ALL=C vmstat"):
            return CommandResult(0, " 0 0 0 1000 100 200 0 0 0 0 100 200 10 5 75 0 0\n")
        if command.startswith("cat /proc/uptime"):
            return CommandResult(0, "7200.00 100.00\n")
        if command.startswith("LC_ALL=C free"):
            return CommandResult(0, "Mem: 1000000 250000 700000 0 0 0\n")
        if command.startswith("df -P"):
            return CommandResult(0, "Filesystem 1000000 400000 600000 40% /\n")
        if command.startswith("nvidia-smi"):
            if not self.has_gpu:
                return CommandResult(127, "", "nvidia-smi: not found")
            return CommandResult(0, "NVIDIA A10G, 23028, 1200, 12\n")
        if command.startswith("docker ps"):
            return CommandResult(0, "edgegrip-inference\timage\tUp 2 hours\n")
        if command.startswith("docker logs"):
            return CommandResult(0, "started API_TOKEN=super-secret-value\n")
        if command.startswith("docker inspect"):
            return CommandResult(0, f"sha256:{'b'*64}|image|running\n")
        return CommandResult(0, "ok")


class FakeChecks:
    def __init__(self) -> None:
        self.health_ok = True
        self.health_results: list[bool] = []
        self.token_seen = ""

    def base_url(self, machine, port):
        return f"http://{machine.host}:{port}"

    def health(self, machine, port):
        if self.health_results:
            ok = self.health_results.pop(0)
        else:
            ok = self.health_ok
        if not ok:
            return {"ok": False, "status": 503, "latency_ms": 4}
        return {"ok": True, "status": 200, "latency_ms": 8,
                "payload": {"model": "rtdetr", "version": "1.0"}}

    def auth_without_token(self, machine, port):
        return {"ok": True, "status": 401, "rejected": True}

    def inference(self, machine, port, token):
        self.token_seen = token
        return {"ok": bool(token), "status": 200 if token else 401,
                "latency_ms": 23, "detection_count": 1,
                "payload": {"detections": [{"label": "wrench"}]}}


class FakeProviders:
    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}

    def add(self, payload):
        self.rows[payload["id"]] = payload
        return payload

    def update(self, provider_id, payload):
        if provider_id not in self.rows:
            raise KeyError(provider_id)
        self.rows[provider_id] = payload
        return payload


@pytest.fixture
def config(tmp_path: Path) -> FleetConfig:
    return FleetConfig(
        root=tmp_path / "fleet",
        monitor_enabled=False,
        image_digest=IMAGE,
        retries=0,
    )


@pytest.fixture
def transport() -> FakeTransport:
    return FakeTransport()


@pytest.fixture
def checks() -> FakeChecks:
    return FakeChecks()


@pytest.fixture
def providers() -> FakeProviders:
    return FakeProviders()


@pytest.fixture
def manager(config, transport, checks, providers):
    store = MachineStore(config.machines_path)
    audit_path = config.root / "audit.jsonl"

    class Audit:
        def append(self, **row):
            audit_path.parent.mkdir(parents=True, exist_ok=True)
            with audit_path.open("a", encoding="utf-8") as handle:
                handle.write(str(row) + "\n")
            return row

    manager = FleetManager(
        config, store=store, transport=transport, checks=checks,
        provider_manager=providers, audit=Audit(), monitor=False,
    )
    manager.audit_path = audit_path
    return manager


@pytest.fixture
def machine(manager):
    return manager.add_machine({
        "name": "builder",
        "host": "10.0.0.5",
        "port": 22,
        "user": "edgegrip",
        "key_path": "",
        "tag": "aws",
        "region": "eu-west-1",
        "notes": "restricted to my IP",
    })

"""TC10.5–TC10.8 — deploy runbook, token hygiene, rollback and locking."""

from __future__ import annotations

import json
import os
import stat
import threading
import time

import pytest

from edgegrip.fleet.config import FleetConfig, MachineStore
from edgegrip.fleet.deploy import DeployParams
from edgegrip.fleet.manager import FleetBusy, FleetManager
from edgegrip.fleet.tokens import TokenStore


def _deploy(manager, machine, *, background=False):
    return manager.start_deploy(
        machine["id"],
        {"image": manager.config.image_digest, "container": "edgegrip-inference",
         "port": 8123, "gpu": False, "model_id": "PekingU/rtdetr_r18vd"},
        background=background,
    )


def test_tc10_5_deploy_runbook_steps_and_provider_registration(manager, machine, transport, providers):
    job = _deploy(manager, machine)
    assert job.status == "completed"
    assert job.verified is True
    ids = [step.id for step in job.steps]
    assert ids[:5] == ["deploy.preflight", "deploy.pull", "deploy.write_env",
                       "deploy.prepare", "deploy.start"]
    assert ids[-4:] == ["health", "auth", "inference", "provider"]
    assert job.rolled_back is False

    provider = providers.rows["fleet-" + machine["id"]]
    assert provider["type"] == "edgegrip_http"
    assert provider["auth"] == {
        "type": "static_token",
        "secret_env": "EDGEGRIP_FLEET_" + machine["id"].upper().replace("-", "_") + "_TOKEN",
    }
    assert provider["tags"] == ["cloud"]
    assert provider["url"].endswith(":8123/predict")


def test_tc10_6_token_is_never_in_commands_responses_logs_or_argv(manager, machine, transport):
    job = _deploy(manager, machine)
    assert job.token_written is True
    token_file = TokenStore(manager.config.tokens_dir).path_for(machine["id"])
    assert token_file.is_file()
    content = token_file.read_text(encoding="utf-8")
    token = next(line.split("=", 1)[1] for line in content.splitlines()
                 if line.startswith("API_TOKEN="))
    assert len(token) >= 32

    # The token reached SSH only through stdin for the env-file writer.
    assert all(token not in command for command in transport.commands)
    write_index = next(i for i, command in enumerate(transport.commands)
                       if command.startswith("umask 077"))
    assert token.encode() in transport.stdin[write_index]

    public = json.dumps(job.to_dict())
    status = json.dumps(manager.status())
    evidence = json.dumps(manager.evidence())
    for text in (public, status, evidence):
        assert token not in text
        assert "API_TOKEN=" not in text
    if manager.audit_path.is_file():
        audit = manager.audit_path.read_text(encoding="utf-8")
        assert token not in audit
        assert "fleet.deploy.step" in audit
        assert "deploy.write_env" in audit

    assert token_file.stat().st_size > 0


def test_tc10_6_token_file_is_owner_only_on_posix(manager, machine):
    if os.name == "nt":
        pytest.skip(
            "Windows cannot express POSIX mode 0600; the file is still created "
            "through os.open and is never served or logged"
        )
    job = _deploy(manager, machine)
    assert job.token_written is True
    token_file = TokenStore(manager.config.tokens_dir).path_for(machine["id"])
    assert stat.S_IMODE(token_file.stat().st_mode) == 0o600


def test_tc10_7_failed_health_triggers_rollback(manager, machine, transport, checks):
    checks.health_results = [False, False, False, True, True]
    job = _deploy(manager, machine)
    assert job.status == "failed"
    assert "health" in job.error
    assert job.rolled_back is True
    assert any(step.id == "deploy.rollback" and step.status == "ok" for step in job.steps)
    assert any("docker rename" in command and "edgegrip-inference-prev" in command
               for command in transport.commands)
    assert job.verified is None


def test_tc10_8_one_action_per_host_at_a_time(manager, machine, transport):
    transport.block = threading.Event()
    transport.started = threading.Event()
    job = _deploy(manager, machine, background=True)
    assert transport.started.wait(2), "deploy did not start"
    with pytest.raises(FleetBusy):
        _deploy(manager, machine)
    transport.block.set()
    deadline = time.time() + 5
    while job.status == "running" and time.time() < deadline:
        time.sleep(0.02)
    assert job.status == "completed"


def test_tc10_15_local_machine_runbook_does_not_use_ssh(config, providers, checks):
    class Local:
        def __init__(self):
            self.commands = []

        def run(self, machine, command, *, stdin=None, timeout_s=30.0):
            from edgegrip.fleet.ssh import CommandResult
            self.commands.append(command)
            if command.startswith("printf 'os="):
                return CommandResult(0, "os=Windows\ndocker=Docker 29\ndisk=x\ngpu=none\n")
            return CommandResult(0, "ok")

        def run_bytes(self, machine, command, *, timeout_s=30.0):
            return 1, b"", b"no image"

    local = Local()
    manager = FleetManager(
        config, store=MachineStore(config.machines_path), transport=None,
        local_transport=local, checks=checks, provider_manager=providers, monitor=False,
    )
    job = manager.start_deploy(
        "local", {"image": config.image_digest, "container": "edgegrip-inference",
                  "port": 8124, "gpu": False, "model_id": "m"},
        background=False,
    )
    assert job.status == "completed"
    assert not any("ssh" in command for command in local.commands)
    assert providers.rows["fleet-local"]["tags"] == ["local"]

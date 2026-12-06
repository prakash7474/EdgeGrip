"""TC10.1/TC10.2 — host-key trust and the command allowlist."""

from __future__ import annotations

import pytest

from edgegrip.fleet.config import FleetConfig, Machine
from edgegrip.fleet.ssh import (
    FingerprintMismatch,
    FingerprintRequired,
    HostKey,
    HostKeyChanged,
    KnownHosts,
    OpenSSHTransport,
    fingerprint_for_blob,
)
from edgegrip.fleet.steps import StepError, build_command, get_step

OLD = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOldKeyOldOldOldOldOldOldOldOldOldOld"
NEW = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAINewKeyNewNewNewNewNewNewNewNewNewNew"


def _key(blob: str, fingerprint: str, known: bool = False) -> HostKey:
    return HostKey("10.0.0.5", "ssh-ed25519", blob, fingerprint, known=known)


class ScanOnly(OpenSSHTransport):
    def __init__(self, config, keys):
        super().__init__(config)
        self._keys = keys

    def scan(self, machine):
        return list(self._keys)


def test_tc10_1_fingerprint_confirmation_and_changed_key_are_mandatory(tmp_path):
    config = FleetConfig(root=tmp_path, monitor_enabled=False)
    machine = Machine(id="vm", name="vm", host="10.0.0.5", user="edgegrip", tag="aws")
    old_fp = fingerprint_for_blob("AAAA")
    new_fp = fingerprint_for_blob("BBBB")

    first = ScanOnly(config, [_key("AAAA", old_fp)])
    with pytest.raises(FingerprintRequired) as required:
        first.assert_known(machine)
    assert required.value.code == "fingerprint_required"
    assert required.value.detail["fingerprint"] == old_fp

    with pytest.raises(FingerprintRequired):
        first.confirm(machine, old_fp, trust=False)
    first.confirm(machine, old_fp, trust=True)
    assert KnownHosts(config.known_hosts_path).entries(machine)

    with pytest.raises(FingerprintMismatch):
        ScanOnly(config, [_key("AAAA", old_fp)]).confirm(
            machine, "SHA256:not-the-host-key", trust=True,
        )

    changed = ScanOnly(config, [_key("BBBB", new_fp)])
    with pytest.raises(HostKeyChanged) as error:
        changed.confirm(machine, new_fp, trust=True)
    assert error.value.code == "host_key_changed"

    # The stored key is never overwritten by a changed host.
    stored = KnownHosts(config.known_hosts_path).entries(machine)
    assert stored[0].blob == "AAAA"


def test_tc10_2_allowlist_rejects_unknown_steps_and_unsafe_parameters():
    with pytest.raises(StepError) as unknown:
        build_command("shell.rm_rf", {})
    assert unknown.value.code == "unknown_step"

    with pytest.raises(StepError):
        build_command("host.cpu", {"extra": "1"})

    for image in ("edgegrip:latest", "registry/x:tag",
                  "x@sha256:abc", "x@sha256:" + "z" * 64):
        with pytest.raises(StepError):
            build_command("deploy.pull", {"image": image})

    for container in ("edgegrip; rm -rf /", "$(id)", "../../ect", "-rf"):
        with pytest.raises(StepError):
            build_command("deploy.start", {
                "container": container, "image": "registry/x@sha256:" + "a" * 64,
                "port": 8001, "env_path": "/etc/edgegrip/api.env", "gpu": False,
            })

    with pytest.raises(StepError):
        build_command("deploy.write_env", {"env_path": "/etc/edgegrip/$(id)"})
    with pytest.raises(StepError):
        build_command("deploy.start", {
            "container": "x", "image": "registry/x@sha256:" + "a" * 64,
            "port": 22, "env_path": "/etc/edgegrip/api.env", "gpu": False,
        })
    with pytest.raises(StepError):
        build_command("deploy.start", {
            "container": "x", "image": "registry/x@sha256:" + "a" * 64,
            "port": 8001, "env_path": "/etc/edgegrip/api.env", "gpu": "yes",
        })
    assert "deploy.start" in {step.id for step in [get_step("deploy.start")]}

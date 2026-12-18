"""TC10.14 — optional Docker sshd fake VM.

This test never fakes a real cloud VM. If Docker is absent, the daemon is not
running, or the fixture image cannot be built (no network), it skips with the
exact reason.
"""

from __future__ import annotations

import shutil
import socket
import subprocess
import time
from pathlib import Path

import pytest

from edgegrip.fleet.config import FleetConfig, Machine
from edgegrip.fleet.ssh import OpenSSHTransport


def _run(argv, **kwargs):
    return subprocess.run(argv, capture_output=True, text=True, **kwargs)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.mark.skipif(shutil.which("docker") is None, reason="docker CLI is not installed")
def test_tc10_14_docker_sshd_fake_vm(tmp_path):
    info = _run(["docker", "info", "--format", "{{.ServerVersion}}"])
    if info.returncode != 0:
        pytest.skip(f"docker daemon unavailable: {info.stderr.strip()[:200]}")
    if shutil.which("ssh-keygen") is None:
        pytest.skip("ssh-keygen is not installed")

    key = tmp_path / "id_ed25519"
    created = _run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)])
    if created.returncode != 0:
        pytest.skip(f"could not create the fixture key: {created.stderr[:200]}")
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text(
        "FROM alpine:3.20\n"
        "RUN apk add --no-cache openssh \\\n"
        "    && adduser -D -s /bin/ash edgegrip \\\n"
        # BusyBox adduser -D writes a locked '!' password in /etc/shadow.
        # Alpine OpenSSH has no PAM, so it refuses public-key login for a
        # locked account. Set an unusable '*' hash to unlock the account
        # without allowing password authentication, and keep the key-only login.
        "    && echo 'edgegrip:*' | chpasswd -e \\\n"
        "    && mkdir -p /home/edgegrip/.ssh /run/sshd \\\n"
        "    && chown edgegrip:edgegrip /home/edgegrip \\\n"
        "    && chmod 700 /home/edgegrip /home/edgegrip/.ssh\n"
        "COPY authorized_keys /home/edgegrip/.ssh/authorized_keys\n"
        "RUN chown -R edgegrip:edgegrip /home/edgegrip \\\n"
        "    && chmod 600 /home/edgegrip/.ssh/authorized_keys \\\n"
        "    && ssh-keygen -A \\\n"
        "    && printf '%s\\n' \\\n"
        "        'Port 22' \\\n"
        "        'HostKey /etc/ssh/ssh_host_ed25519_key' \\\n"
        "        'HostKey /etc/ssh/ssh_host_ecdsa_key' \\\n"
        "        'HostKey /etc/ssh/ssh_host_rsa_key' \\\n"
        "        'PubkeyAuthentication yes' \\\n"
        "        'AuthorizedKeysFile .ssh/authorized_keys' \\\n"
        "        'PasswordAuthentication no' \\\n"
        "        'KbdInteractiveAuthentication no' \\\n"
        "        'PermitRootLogin no' \\\n"
        "        'StrictModes yes' \\\n"
        "        'UsePAM no' \\\n"
        "        'PidFile /run/sshd.pid' \\\n"
        "        > /etc/ssh/sshd_config\n"
        "EXPOSE 22\n"
        "CMD [\"/usr/sbin/sshd\", \"-D\", \"-e\"]\n",
        encoding="utf-8",
    )
    shutil.copy(key.with_suffix(".pub"), tmp_path / "authorized_keys")
    image = "edgegrip-sshd-fixture:test"
    built = _run(["docker", "build", "-t", image, str(tmp_path)], timeout=300)
    if built.returncode != 0:
        pytest.skip(f"could not build the sshd fixture: {built.stderr.strip()[:200]}")

    port = _free_port()
    run = _run([
        "docker", "run", "-d", "--rm", "-p", f"127.0.0.1:{port}:22", image,
    ])
    if run.returncode != 0:
        pytest.skip(f"could not start the sshd fixture: {run.stderr.strip()[:200]}")
    container = run.stdout.strip()
    try:
        config = FleetConfig(root=tmp_path / "fleet", monitor_enabled=False)
        machine = Machine(id="sshd", name="sshd", host="127.0.0.1", port=port,
                          user="edgegrip", key_path=str(key), tag="other")
        transport = OpenSSHTransport(config)
        deadline = time.time() + 20
        keys = []
        while time.time() < deadline:
            try:
                keys = transport.scan(machine)
                if keys:
                    break
            except Exception:
                time.sleep(0.5)
        assert keys, "sshd fixture did not present a host key"
        fingerprint = keys[0].fingerprint
        transport.confirm(machine, fingerprint, trust=True)
        result = transport.run(machine, "printf 'edgegrip-ok'", timeout_s=10)
        assert result.returncode == 0, result.stderr
        assert "edgegrip-ok" in result.stdout
    finally:
        _run(["docker", "rm", "-f", container])

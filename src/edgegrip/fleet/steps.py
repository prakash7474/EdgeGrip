"""The only remote commands Phase 10 may run.

Each step ID maps to a fixed template. Parameters are validated by type and
pattern and shell-quoted; free-form text (notes, region, hostnames outside a
machine record) never reaches a command. Unknown step IDs and unknown parameter
keys are rejected.
"""

from __future__ import annotations

import shlex
from dataclasses import dataclass
from typing import Any, Callable

from .config import (
    FleetValidationError,
    validate_container,
    validate_image,
    validate_port,
    validate_remote_path,
)


class StepError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _only(params: dict[str, Any], allowed: set[str]) -> None:
    unknown = set(params) - allowed
    if unknown:
        raise StepError("unknown_parameter", f"step does not accept: {', '.join(sorted(unknown))}")


def _text(params: dict[str, Any], name: str) -> str:
    value = params.get(name)
    if not isinstance(value, str):
        raise StepError("invalid_parameter", f"{name} must be a string")
    return value


def _validated(fn: Callable[[str], str]) -> Callable[[str], str]:
    def wrapped(value: str) -> str:
        try:
            return fn(value)
        except FleetValidationError as exc:
            raise StepError("invalid_parameter", str(exc)) from exc
    return wrapped


_validate_container = _validated(validate_container)
_validate_image = _validated(validate_image)
_validate_path = _validated(validate_remote_path)


def _bool(params: dict[str, Any], name: str, default: bool = False) -> bool:
    value = params.get(name, default)
    if not isinstance(value, bool):
        raise StepError("invalid_parameter", f"{name} must be a boolean")
    return value


def _int(params: dict[str, Any], name: str, default: int) -> int:
    try:
        return validate_port(params.get(name, default), minimum=1024)
    except FleetValidationError as exc:
        raise StepError("invalid_parameter", str(exc)) from exc


@dataclass(frozen=True)
class Step:
    id: str
    title: str
    read_only: bool
    timeout_s: float
    build: Callable[[dict[str, Any]], str]
    params: tuple[str, ...] = ()


def _preflight(_: dict[str, Any]) -> str:
    return (
        "printf 'os='; (. /etc/os-release 2>/dev/null && echo \"$PRETTY_NAME\") "
        "|| uname -sr; "
        "printf 'docker='; (command -v docker >/dev/null 2>&1 && docker --version) "
        "|| echo missing; "
        "printf 'disk='; df -P -B1 / 2>/dev/null | tail -1; "
        "printf 'gpu='; (nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null "
        "| head -1) || echo none"
    )


def _write_env(params: dict[str, Any]) -> str:
    env_path = _validate_path(_text(params, "env_path"))
    return f"umask 077; mkdir -p {shlex.quote(str(env_path.rsplit('/', 1)[0] or '/'))}; " \
           f"cat > {shlex.quote(env_path)}; chmod 600 {shlex.quote(env_path)}"


def _start(params: dict[str, Any]) -> str:
    name = shlex.quote(_validate_container(_text(params, "container")))
    image = shlex.quote(_validate_image(_text(params, "image")))
    env_path = shlex.quote(_validate_path(_text(params, "env_path")))
    port = _int(params, "port", 8001)
    gpu = " --gpus all" if _bool(params, "gpu") else ""
    return (
        f"docker rm -f {name} >/dev/null 2>&1 || true; "
        f"docker run -d --name {name} --restart unless-stopped "
        f"-p {port}:8001 --env-file {env_path}{gpu} {image}"
    )


def _prepare(params: dict[str, Any]) -> str:
    name = _validate_container(_text(params, "container"))
    qname = shlex.quote(name)
    qprev = shlex.quote(name + "-prev")
    return (
        f"docker rm -f {qprev} >/dev/null 2>&1 || true; "
        f"if docker inspect {qname} >/dev/null 2>&1; then "
        f"docker stop {qname} >/dev/null 2>&1 || true; "
        f"docker rename {qname} {qprev} >/dev/null 2>&1 || true; fi; true"
    )


def _rollback(params: dict[str, Any]) -> str:
    name = _validate_container(_text(params, "container"))
    qname = shlex.quote(name)
    qprev = shlex.quote(name + "-prev")
    return (
        f"docker rm -f {qname} >/dev/null 2>&1 || true; "
        f"docker rename {qprev} {qname} && docker start {qname}"
    )


STEPS: dict[str, Step] = {
    "test.echo": Step("test.echo", "Connection check", True, 10.0, lambda _: "printf 'edgegrip-ok'"),
    "host.info": Step(
        "host.info", "Host information", True, 15.0,
        lambda _: "uname -sr; uptime -p 2>/dev/null || uptime",
    ),
    "host.cpu": Step(
        "host.cpu", "CPU load", True, 10.0,
        lambda _: "LC_ALL=C vmstat 1 2 | tail -1",
    ),
    "host.memory": Step(
        "host.memory", "Memory", True, 10.0,
        lambda _: "LC_ALL=C free -b | sed -n '2p'",
    ),
    "host.disk": Step(
        "host.disk", "Disk", True, 10.0,
        lambda _: "df -P -B1 / | tail -1",
    ),
    "host.uptime": Step("host.uptime", "Uptime", True, 10.0, lambda _: "cat /proc/uptime"),
    "host.gpu": Step(
        "host.gpu", "GPU", True, 10.0,
        lambda _: "nvidia-smi --query-gpu=name,memory.total,memory.used,"
                  "utilization.gpu --format=csv,noheader,nounits",
    ),
    "docker.ps": Step(
        "docker.ps", "Containers", True, 15.0,
        lambda _: "docker ps --format '{{.Names}}\\t{{.Image}}\\t{{.Status}}'",
    ),
    "docker.logs": Step(
        "docker.logs", "Redacted log tail", True, 15.0,
        lambda p: f"docker logs --tail 40 --timestamps {shlex.quote(_validate_container(_text(p, 'container')))} 2>&1",
        ("container",),
    ),
    "deploy.preflight": Step("deploy.preflight", "Preflight", True, 30.0, _preflight),
    "deploy.pull": Step(
        "deploy.pull", "Pull image by digest", False, 600.0,
        lambda p: f"docker pull {shlex.quote(_validate_image(_text(p, 'image')))}",
        ("image",),
    ),
    "deploy.save": Step(
        "deploy.save", "Save local image for transfer", True, 600.0,
        lambda p: f"docker save {shlex.quote(_validate_image(_text(p, 'image')))} ",
        ("image",),
    ),
    "deploy.load": Step(
        "deploy.load", "Load image from docker save", False, 600.0,
        lambda _: "docker load",
    ),
    "deploy.write_env": Step(
        "deploy.write_env", "Write owner-only env file", False, 20.0, _write_env, ("env_path",),
    ),
    "deploy.prepare": Step(
        "deploy.prepare", "Keep the previous container", False, 20.0, _prepare, ("container",),
    ),
    "deploy.start": Step(
        "deploy.start", "Start container", False, 120.0, _start,
        ("container", "image", "port", "env_path", "gpu"),
    ),
    "deploy.rollback": Step(
        "deploy.rollback", "Restore previous container", False, 60.0, _rollback, ("container",),
    ),
    "deploy.stop": Step(
        "deploy.stop", "Stop container", False, 60.0,
        lambda p: f"docker stop {shlex.quote(_validate_container(_text(p, 'container')))}",
        ("container",),
    ),
    "deploy.remove": Step(
        "deploy.remove", "Remove container", False, 60.0,
        lambda p: f"docker rm -f {shlex.quote(_validate_container(_text(p, 'container')))}",
        ("container",),
    ),
    "deploy.inspect": Step(
        "deploy.inspect", "Inspect container", True, 20.0,
        lambda p: (
            f"docker inspect --format '{{{{.Image}}}}|{{{{.Config.Image}}}}|"
            f"{{{{.State.Status}}}}' {shlex.quote(_validate_container(_text(p, 'container')))} "
            "2>/dev/null || true"
        ),
        ("container",),
    ),
}

READ_ONLY_STEPS = frozenset(step.id for step in STEPS.values() if step.read_only)
DEPLOY_STEPS = tuple(
    step for step in ("deploy.preflight", "deploy.pull", "deploy.write_env",
                      "deploy.prepare", "deploy.start")
)


def get_step(step_id: str) -> Step:
    try:
        return STEPS[step_id]
    except KeyError as exc:
        raise StepError("unknown_step", f"step {step_id!r} is not on the allowlist") from exc


def build_command(step_id: str, params: dict[str, Any] | None = None) -> str:
    step = get_step(step_id)
    cleaned = dict(params or {})
    _only(cleaned, set(step.params))
    return step.build(cleaned)


def validate_params(step_id: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validate by building the command; return a shallow copy for the caller."""
    build_command(step_id, params)
    return dict(params or {})

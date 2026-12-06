"""Fleet configuration: machine inventory and filesystem locations.

The machine inventory contains connection *references* only. Key contents and
passphrases are never stored here. Default paths live under ``logs/fleet`` so a
checkout does not accidentally commit host keys or tokens.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import secrets
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
MACHINE_TAGS = ("aws", "azure", "gcp", "other", "local")
LOCAL_MACHINE_ID = "local"
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
_USER_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
_HOST_RE = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?$")
_CONTAINER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")
_IMAGE_RE = re.compile(
    r"^[a-z0-9][a-z0-9._/-]{0,200}(?::[A-Za-z0-9._-]{1,128})?@sha256:[0-9a-f]{64}$"
)
_REMOTE_PATH_RE = re.compile(r"^/[A-Za-z0-9_.@/-]{1,200}$")


class FleetValidationError(ValueError):
    """A machine/action parameter is not acceptable."""


def _clean_text(value: Any, limit: int = 120) -> str:
    text = str(value or "").strip()
    if len(text) > limit:
        raise FleetValidationError(f"value is longer than {limit} characters")
    if any(ord(char) < 32 or ord(char) == 127 for char in text):
        raise FleetValidationError("value contains control characters")
    return text


def validate_host(host: str) -> str:
    text = _clean_text(host, 253)
    if not text or text.startswith("-"):
        raise FleetValidationError("host is required and cannot start with '-'")
    try:
        ipaddress.ip_address(text)
        return text
    except ValueError:
        pass
    if not _HOST_RE.match(text) or ".." in text:
        raise FleetValidationError("host must be an IP address or DNS name")
    return text


def validate_user(user: str) -> str:
    text = _clean_text(user, 32)
    if not _USER_RE.match(text):
        raise FleetValidationError("user must be a lowercase POSIX account name")
    return text


def validate_key_path(path: str) -> str:
    text = _clean_text(path, 500)
    if not text:
        return ""
    if "\n" in text or "\r" in text:
        raise FleetValidationError("key path contains a newline")
    expanded = Path(os.path.expanduser(text))
    if not expanded.is_file():
        raise FleetValidationError("key file was not found at the configured path")
    return str(expanded.resolve())


def validate_container(name: str) -> str:
    text = _clean_text(name, 63)
    if not _CONTAINER_RE.match(text):
        raise FleetValidationError("container name must match [A-Za-z0-9_.-]")
    return text


def validate_image(image: str) -> str:
    text = _clean_text(image, 400)
    if not _IMAGE_RE.match(text):
        raise FleetValidationError(
            "image must be digest-pinned, for example registry/name@sha256:<64 hex>"
        )
    return text


def validate_remote_path(path: str) -> str:
    text = _clean_text(path, 240)
    if not _REMOTE_PATH_RE.match(text) or ".." in text:
        raise FleetValidationError("remote path must be a simple absolute path")
    return text


def validate_port(port: Any, *, minimum: int = 1) -> int:
    try:
        value = int(port)
    except (TypeError, ValueError) as exc:
        raise FleetValidationError("port must be an integer") from exc
    if not minimum <= value <= 65535:
        raise FleetValidationError(f"port must be between {minimum} and 65535")
    return value


def validate_tag(tag: str) -> str:
    text = _clean_text(tag, 16).lower()
    if text not in MACHINE_TAGS:
        raise FleetValidationError(f"tag must be one of {', '.join(MACHINE_TAGS)}")
    return text


@dataclass
class Machine:
    id: str
    name: str
    host: str
    port: int = 22
    user: str = "edgegrip"
    key_path: str = ""
    tag: str = "other"
    region: str = ""
    notes: str = ""
    local: bool = False

    @property
    def key_present(self) -> bool:
        return bool(self.key_path) and Path(self.key_path).is_file()

    def public(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("key_path", None)
        data["key_path"] = self.key_path
        data["key_present"] = self.key_present
        data["uses_agent"] = not self.key_path
        return data

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def local_machine() -> Machine:
    return Machine(
        id=LOCAL_MACHINE_ID,
        name="This workstation",
        host="127.0.0.1",
        port=22,
        user="local",
        key_path="",
        tag="local",
        region="local",
        notes="Runs the same runbook against localhost without SSH.",
        local=True,
    )


def machine_from_mapping(payload: dict[str, Any], *, machine_id: str | None = None) -> Machine:
    if not isinstance(payload, dict):
        raise FleetValidationError("machine must be an object")
    name = _clean_text(payload.get("name") or "", 80)
    tag = validate_tag(payload.get("tag") or "other")
    is_local = bool(payload.get("local")) or machine_id == LOCAL_MACHINE_ID or tag == "local"
    if is_local and machine_id not in (None, LOCAL_MACHINE_ID):
        raise FleetValidationError("a local machine must use the reserved id 'local'")
    if is_local and not machine_id:
        machine_id = LOCAL_MACHINE_ID
    if machine_id is None:
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:24] or "machine"
        machine_id = f"{slug}-{secrets.token_hex(3)}"
    if not _ID_RE.match(machine_id):
        raise FleetValidationError("machine id must be lowercase letters, digits or '-'")
    host = validate_host(payload.get("host") or ("127.0.0.1" if is_local else ""))
    if is_local and host not in {"127.0.0.1", "::1", "localhost"}:
        raise FleetValidationError("the local machine must use a loopback host")
    return Machine(
        id=machine_id,
        name=name or host,
        host=host,
        port=validate_port(payload.get("port", 22)),
        user="local" if is_local else validate_user(payload.get("user") or "edgegrip"),
        key_path="" if is_local else validate_key_path(payload.get("key_path") or ""),
        tag=tag,
        region=_clean_text(payload.get("region") or "", 60),
        notes=_clean_text(payload.get("notes") or "", 500),
        local=is_local,
    )


@dataclass
class FleetConfig:
    root: Path = PROJECT_ROOT / "logs" / "fleet"
    machines_path: Path = field(default=None)  # type: ignore[assignment]
    known_hosts_path: Path = field(default=None)  # type: ignore[assignment]
    tokens_dir: Path = field(default=None)  # type: ignore[assignment]
    ssh_bin: str = "ssh"
    keyscan_bin: str = "ssh-keyscan"
    connect_timeout_s: float = 6.0
    command_timeout_s: float = 30.0
    deploy_timeout_s: float = 1800.0
    monitor_interval_s: float = 30.0
    stale_after_s: float = 90.0
    monitor_enabled: bool = True
    retries: int = 1
    remote_env_path: str = "/etc/edgegrip/api.env"
    container_port: int = 8001
    deploy_container: str = "edgegrip-inference"
    model_id: str = "PekingU/rtdetr_r18vd"
    token_env_name: str = "EDGEGRIP_FLEET_TOKEN"
    image_digest: str = ""

    def __post_init__(self) -> None:
        self.root = Path(self.root)
        self.machines_path = Path(self.machines_path or self.root / "machines.json")
        self.known_hosts_path = Path(self.known_hosts_path or self.root / "known_hosts")
        self.tokens_dir = Path(self.tokens_dir or self.root / "tokens")
        self.monitor_interval_s = max(5.0, float(self.monitor_interval_s))
        self.stale_after_s = max(self.monitor_interval_s, float(self.stale_after_s))
        self.retries = max(0, min(3, int(self.retries)))

    @classmethod
    def from_env(cls) -> "FleetConfig":
        def env(name: str, default: Any = "") -> Any:
            return os.getenv(name, default) or default

        return cls(
            root=Path(env("FLEET_ROOT", PROJECT_ROOT / "logs" / "fleet")),
            ssh_bin=str(env("FLEET_SSH_BIN", "ssh")),
            keyscan_bin=str(env("FLEET_KEYSCAN_BIN", "ssh-keyscan")),
            monitor_interval_s=float(env("FLEET_MONITOR_INTERVAL_S", 30)),
            stale_after_s=float(env("FLEET_STALE_AFTER_S", 90)),
            monitor_enabled=str(env("FLEET_MONITOR_ENABLED", "true")).lower()
            not in {"0", "false", "no"},
            remote_env_path=str(env("FLEET_REMOTE_ENV_PATH", "/etc/edgegrip/api.env")),
            container_port=int(env("FLEET_CONTAINER_PORT", 8001)),
            model_id=str(env("FLEET_MODEL_ID", "PekingU/rtdetr_r18vd")),
            image_digest=str(env("FLEET_IMAGE_DIGEST", "")),
        )


class MachineStore:
    """Atomic JSON machine inventory. The local entry always exists."""

    def __init__(self, path: str | Path, *, local: Machine | None = None) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._local = local or local_machine()
        self._machines: dict[str, Machine] = {}
        self._load()

    def _load(self) -> None:
        if self.path.is_file():
            try:
                payload = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise FleetValidationError(f"machine inventory cannot be read: {exc}") from exc
            rows = payload.get("machines") if isinstance(payload, dict) else None
            if not isinstance(rows, list):
                raise FleetValidationError("machine inventory must contain a machines list")
            for row in rows:
                if not isinstance(row, dict) or not row.get("id"):
                    continue
                try:
                    machine = machine_from_mapping(row, machine_id=str(row["id"]))
                except FleetValidationError:
                    continue
                self._machines[machine.id] = machine
        self._machines[self._local.id] = self._local
        # Do not write on a read: a read-only console may open Fleet without
        # creating an inventory file. The local entry exists in memory and is
        # persisted by the first real upsert.

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": 1, "machines": [m.to_dict() for m in self._machines.values()]}
        temp = self.path.with_suffix(self.path.suffix + ".tmp")
        temp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        try:
            os.chmod(temp, 0o600)
        except OSError:
            pass
        temp.replace(self.path)

    def all(self) -> list[Machine]:
        with self._lock:
            return sorted(self._machines.values(), key=lambda m: (m.id != LOCAL_MACHINE_ID, m.name.lower()))

    def get(self, machine_id: str) -> Machine:
        with self._lock:
            try:
                return self._machines[machine_id]
            except KeyError as exc:
                raise KeyError(f"machine {machine_id!r} not found") from exc

    def upsert(self, payload: dict[str, Any], machine_id: str | None = None) -> Machine:
        with self._lock:
            if machine_id and machine_id not in self._machines:
                raise KeyError(f"machine {machine_id!r} not found")
            if machine_id == LOCAL_MACHINE_ID:
                raise FleetValidationError("the local machine entry cannot be replaced")
            machine = machine_from_mapping(payload, machine_id=machine_id)
            clash = [m for m in self._machines.values() if m.id == machine.id]
            if clash and machine_id is None:
                raise FleetValidationError("machine id already exists")
            if not machine.local:
                others = {
                    (m.host.lower(), m.port, m.user)
                    for m in self._machines.values()
                    if m.id != machine.id and not m.local
                }
                if (machine.host.lower(), machine.port, machine.user) in others:
                    raise FleetValidationError("a machine with this host, port and user already exists")
            self._machines[machine.id] = machine
            self._save()
            return machine

    def remove(self, machine_id: str) -> Machine:
        with self._lock:
            if machine_id == LOCAL_MACHINE_ID:
                raise FleetValidationError("the local machine entry cannot be removed")
            machine = self.get(machine_id)
            del self._machines[machine_id]
            self._save()
            return machine


def parse_ps(output: str) -> list[dict[str, str]]:
    rows = []
    for line in (output or "").splitlines():
        parts = line.rstrip("\n").split("\t")
        if len(parts) >= 3 and parts[0] and parts[0] != "NAMES":
            rows.append({"name": parts[0], "image": parts[1], "status": parts[2]})
    return rows


def summarize(values: Iterable[float]) -> float | None:
    ordered = sorted(float(v) for v in values)
    if not ordered:
        return None
    return ordered[len(ordered) // 2]

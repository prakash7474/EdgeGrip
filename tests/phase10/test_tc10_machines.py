"""TC10.3/TC10.4 — machine inventory validation, monitoring and local GPU."""

from __future__ import annotations

import json
import os

import pytest

from edgegrip.fleet.config import (
    FleetConfig,
    FleetValidationError,
    MachineStore,
    local_machine,
    validate_host,
    validate_key_path,
)
from edgegrip.fleet.monitor import (
    build_alerts,
    parse_cpu,
    parse_disk,
    parse_gpu,
    parse_memory,
    parse_uptime,
    redact,
    uptime_hours,
)
from edgegrip.fleet.ssh import CommandResult
from edgegrip.fleet.manager import FleetManager


def test_tc10_3_machine_inventory_validates_and_persists(tmp_path):
    store = MachineStore(tmp_path / "machines.json")
    local = store.get("local")
    assert local.local is True and local.tag == "local"

    with pytest.raises(FleetValidationError):
        store.upsert({"name": "bad", "host": "evil host", "tag": "aws"})
    with pytest.raises(FleetValidationError):
        store.upsert({"name": "bad", "host": "example.com", "port": 70000, "tag": "aws"})
    with pytest.raises(FleetValidationError):
        store.upsert({"name": "bad", "host": "example.com", "tag": "unknown-cloud"})
    with pytest.raises(FleetValidationError):
        store.upsert({"name": "bad", "host": "example.com", "key_path": "missing-key"})
    with pytest.raises(FleetValidationError):
        store.upsert({"name": "bad", "host": "-oProxyCommand=evil", "tag": "other"})

    saved = store.upsert({
        "name": "gpu box", "host": "203.0.113.7", "port": 2222,
        "user": "edgegrip", "key_path": "", "tag": "gcp",
        "region": "europe-west4", "notes": "A100 quota approved",
    })
    assert saved.id.startswith("gpu-box-")
    roundtrip = json.loads((tmp_path / "machines.json").read_text(encoding="utf-8"))
    assert any(row["id"] == saved.id for row in roundtrip["machines"])
    assert "passphrase" not in json.dumps(roundtrip).lower()
    assert "PRIVATE KEY" not in json.dumps(roundtrip)
    assert validate_host("2001:db8::1") == "2001:db8::1"
    assert validate_key_path("") == ""

    with pytest.raises(FleetValidationError):
        store.remove("local")
    with pytest.raises(FleetValidationError):
        store.upsert({"name": "dupe", "host": "203.0.113.7", "port": 2222,
                      "user": "edgegrip", "tag": "gcp"})


def test_tc10_4_monitoring_parsers_and_local_gpu_absence(tmp_path):
    assert parse_cpu(" 0 0 0 1000 100 200 0 0 0 0 100 200 10 5 75 0 0") == 25.0
    assert parse_cpu("garbage") is None
    memory = parse_memory("Mem: 1000 250 700 0 0 0")
    assert memory["available"] and memory["percent"] == 25.0
    assert parse_memory("bad")["available"] is False
    disk = parse_disk("Filesystem 1000 400 600 40% /")
    assert disk["available"] and disk["percent"] == 40.0
    assert parse_uptime("7200.00 1") == 7200.0
    assert uptime_hours(7200) == 2.0
    assert parse_gpu("NVIDIA A10G, 23028, 1200, 12")["gpus"][0]["memory_percent"] == 5.2
    assert parse_gpu("") == {"available": False, "reason": "no NVIDIA GPU detected"}

    class Local:
        def run(self, machine, command, **kwargs):
            return CommandResult(127, "", "nvidia-smi: command not found")

    config = FleetConfig(root=tmp_path, monitor_enabled=False)
    manager = FleetManager(config, local_transport=Local(), monitor=False)
    gpu = manager.local_gpu()
    assert gpu["available"] is False
    assert gpu["reason"] == "no NVIDIA GPU detected"

    alerts = build_alerts(local_machine(), {
        "disk": {"available": True, "percent": 91},
        "gpu": {"available": True, "gpus": [{"name": "A10", "memory_percent": 95}]},
    }, stale=False)
    assert {row["code"] for row in alerts} == {"high_disk", "high_gpu_memory"}
    assert "super-secret" not in redact("API_TOKEN=super-secret\nBearer abcdefghijklmnop")


def test_tc10_4_monitor_once_redacts_logs(manager, machine):
    view = manager.monitor_once(machine["id"])
    assert view["monitor"]["available"] is True
    assert view["monitor"]["cpu_percent"] == 25.0
    assert view["monitor"]["memory"]["percent"] == 25.0
    assert view["monitor"]["disk"]["percent"] == 40.0
    assert view["monitor"]["gpu"]["available"] is False
    assert "super-secret-value" not in view["monitor"]["log_tail"]

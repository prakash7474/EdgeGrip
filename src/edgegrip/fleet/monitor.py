"""Read-only monitoring: parsers, redaction and alert rules.

Every value comes from an allowlisted read-only step. A missing tool (for
example no nvidia-smi) is reported as unavailable, never as zero. No price is
estimated; only the uptime needed for a cost reminder is shown.
"""

from __future__ import annotations

import re
import time
from typing import Any, Callable

from .config import Machine
from .ssh import CommandResult


def parse_cpu(vmstat_line: str) -> float | None:
    parts = (vmstat_line or "").split()
    if len(parts) < 15:
        return None
    try:
        idle = float(parts[14])
    except ValueError:
        return None
    return round(max(0.0, min(100.0, 100.0 - idle)), 1)


def parse_memory(line: str) -> dict[str, Any]:
    parts = (line or "").split()
    if len(parts) < 3 or parts[0] != "Mem:":
        return {"available": False, "reason": "free output was not understood"}
    try:
        total, used = int(parts[1]), int(parts[2])
    except ValueError:
        return {"available": False, "reason": "free output was not understood"}
    if total <= 0:
        return {"available": False, "reason": "reported memory total is zero"}
    return {
        "available": True,
        "total_bytes": total,
        "used_bytes": used,
        "percent": round(used * 100.0 / total, 1),
    }


def parse_disk(line: str) -> dict[str, Any]:
    parts = (line or "").split()
    if len(parts) < 5:
        return {"available": False, "reason": "df output was not understood"}
    usage = next((part for part in parts if part.endswith("%")), "")
    try:
        percent = float(usage.rstrip("%"))
        total = int(parts[1])
    except ValueError:
        return {"available": False, "reason": "df output was not understood"}
    return {"available": True, "total_bytes": total, "percent": percent}


def parse_uptime(text: str) -> float | None:
    try:
        return round(float((text or "").split()[0]), 1)
    except (ValueError, IndexError):
        return None


def parse_gpu(text: str) -> dict[str, Any]:
    rows = []
    for line in (text or "").splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) < 4 or not parts[0]:
            continue
        try:
            total = float(parts[1])
            used = float(parts[2])
            util = float(parts[3])
        except ValueError:
            continue
        rows.append({
            "name": parts[0],
            "memory_total_mb": int(total),
            "memory_used_mb": int(used),
            "memory_percent": round(used * 100.0 / total, 1) if total else None,
            "utilization_percent": util,
        })
    if not rows:
        return {"available": False, "reason": "no NVIDIA GPU detected"}
    return {"available": True, "gpus": rows}


_TOKEN_PATTERNS = (
    re.compile(r"(?i)(api[_-]?token|authorization|bearer|x-api-token)\s*[:=]\s*\S+"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{12,}"),
    re.compile(r"\b[A-Za-z0-9_-]{40,}\b"),
)


def redact(text: str, *, limit: int = 4000) -> str:
    """Remove token-like material from anything that can reach the UI."""
    value = str(text or "")[:limit]
    for pattern in _TOKEN_PATTERNS:
        value = pattern.sub(lambda match: match.group(0).split(":")[0].split("=")[0] + ":<redacted>"
                            if ":" in match.group(0) or "=" in match.group(0) else "<redacted>", value)
    return value


def local_gpu_payload(result: CommandResult | None) -> dict[str, Any]:
    if result is None or not result.ok() or not result.stdout.strip():
        return {"available": False, "reason": "no NVIDIA GPU detected"}
    payload = parse_gpu(result.stdout)
    return payload


def collect_metrics(
    machine: Machine,
    run: Callable[[str, dict[str, Any] | None], CommandResult],
    *,
    container: str = "",
) -> dict[str, Any]:
    """Run the read-only monitoring steps for one machine."""
    sampled_at = time.time()
    payload: dict[str, Any] = {
        "machine_id": machine.id,
        "sampled_at": sampled_at,
        "available": False,
        "errors": [],
    }
    cpu_result = run("host.cpu", None)
    uptime_result = run("host.uptime", None)
    if not cpu_result.ok() and not uptime_result.ok():
        payload["reason"] = "host did not answer the monitoring steps"
        payload["stderr"] = redact(cpu_result.stderr or uptime_result.stderr, limit=300)
        return payload
    payload["available"] = True
    payload["cpu_percent"] = parse_cpu(cpu_result.stdout)
    payload["uptime_s"] = parse_uptime(uptime_result.stdout)
    payload["memory"] = parse_memory(run("host.memory", None).stdout)
    payload["disk"] = parse_disk(run("host.disk", None).stdout)
    gpu_result = run("host.gpu", None)
    payload["gpu"] = parse_gpu(gpu_result.stdout) if gpu_result.ok() else {
        "available": False, "reason": "no NVIDIA GPU detected",
    }
    ps_result = run("docker.ps", None)
    if ps_result.ok():
        payload["containers"] = [
            {"line": redact(line, limit=200)} for line in ps_result.stdout.splitlines() if line.strip()
        ]
    else:
        payload["containers"] = []
        payload["docker_error"] = redact(ps_result.stderr, limit=200) or "docker is not available"
    if container:
        logs = run("docker.logs", {"container": container})
        payload["log_tail"] = redact(logs.stdout or logs.stderr, limit=2000)
    return payload


def uptime_hours(uptime_s: float | None) -> float | None:
    if uptime_s is None:
        return None
    return round(float(uptime_s) / 3600.0, 1)


def build_alerts(
    machine: Machine,
    snapshot: dict[str, Any],
    *,
    stale: bool,
    expected_image: str = "",
    running_image: str = "",
    last_deploy_verified: bool | None = None,
) -> list[dict[str, Any]]:
    alerts: list[dict[str, Any]] = []
    if stale:
        alerts.append({"machine_id": machine.id, "code": "unreachable",
                       "severity": "warning",
                       "message": "no successful monitoring sample within the stale window"})
    else:
        disk = snapshot.get("disk") or {}
        if disk.get("available") and float(disk.get("percent") or 0) >= 85:
            alerts.append({"machine_id": machine.id, "code": "high_disk",
                           "severity": "warning",
                           "message": f"disk is {disk['percent']}% full"})
        gpu = snapshot.get("gpu") or {}
        for card in gpu.get("gpus", []) if gpu.get("available") else []:
            percent = card.get("memory_percent")
            if percent is not None and percent >= 90:
                alerts.append({"machine_id": machine.id, "code": "high_gpu_memory",
                               "severity": "warning",
                               "message": f"{card['name']} memory is {percent}% used"})
    if last_deploy_verified is False:
        alerts.append({"machine_id": machine.id, "code": "health_failed",
                       "severity": "error",
                       "message": "the last deploy or health check failed"})
    if expected_image and running_image and expected_image != running_image:
        alerts.append({"machine_id": machine.id, "code": "version_mismatch",
                       "severity": "warning",
                       "message": "the running container image differs from the deployed digest"})
    return alerts

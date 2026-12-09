"""Robot telemetry and an append-only event log.

Telemetry is sampled periodically (API/status calls), never written to the
database on every physics step. Structured events are appended as JSON lines so
they can be inspected without a schema migration.
"""

from __future__ import annotations

import json
import statistics
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class EventLogger:
    def __init__(self, path: Path, *, memory_limit: int = 200) -> None:
        self.path = Path(path)
        self.memory: deque[dict[str, Any]] = deque(maxlen=memory_limit)
        self._lock = threading.Lock()
        self.write_errors = 0

    def log(self, kind: str, detail: str = "", **data: Any) -> dict[str, Any]:
        event = {
            "timestamp": _now(),
            "kind": kind,
            "detail": detail,
            **{key: value for key, value in data.items() if _jsonable(value)},
        }
        with self._lock:
            self.memory.append(event)
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(event, separators=(",", ":")) + "\n")
            except OSError:
                self.write_errors += 1
        return event

    def tail(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            return list(self.memory)[-limit:]

    def state(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "in_memory": len(self.memory),
            "write_errors": self.write_errors,
        }


def _jsonable(value: Any) -> bool:
    return isinstance(value, (str, int, float, bool)) or value is None


class Metrics:
    """Small latency ring buffer with p50/p95, no external dependency."""

    def __init__(self, limit: int = 200) -> None:
        self._samples: dict[str, deque[float]] = {}
        self.limit = limit
        self._lock = threading.Lock()

    def record(self, name: str, value_ms: float) -> None:
        with self._lock:
            series = self._samples.setdefault(name, deque(maxlen=self.limit))
            series.append(float(value_ms))

    def summary(self) -> dict[str, Any]:
        with self._lock:
            result = {}
            for name, values in sorted(self._samples.items()):
                ordered = sorted(values)
                if not ordered:
                    continue
                result[name] = {
                    "count": len(ordered),
                    "p50_ms": round(statistics.median(ordered), 3),
                    "p95_ms": round(ordered[int(round(0.95 * (len(ordered) - 1)))], 3),
                    "max_ms": round(ordered[-1], 3),
                }
            return result


class Timer:
    def __init__(self, metrics: Metrics, name: str) -> None:
        self.metrics = metrics
        self.name = name
        self.started = 0.0

    def __enter__(self) -> "Timer":
        self.started = time.perf_counter()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.metrics.record(self.name, (time.perf_counter() - self.started) * 1000.0)


def robot_telemetry(engine) -> dict[str, Any]:
    """Build the periodic robot telemetry payload."""

    with engine.lock:
        joints = engine.joint_controller.read()
        pose = engine.kinematics.get_end_effector_pose()
        base_pose = engine.kinematics.get_end_effector_pose_base_frame()
        objects = engine.objects.state()
        active = engine.tasks.active_task()
        return {
            "timestamp": _now(),
            "simulation": engine.manager.state() if engine.manager else {"connected": False},
            "joints": [state.to_dict() for state in joints],
            "end_effector": {
                "world": pose.to_dict(),
                "base_frame": base_pose.to_dict(),
            },
            "gripper": engine.gripper.status(),
            "objects": objects,
            "target": engine.last_target,
            "task": active.to_dict() if active else None,
            "safety": engine.safety.state(),
            "collision": engine.last_collision,
            "latency": engine.metrics.summary(),
            "events": engine.events.tail(10),
        }

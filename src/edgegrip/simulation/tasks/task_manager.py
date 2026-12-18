"""Task management for autonomous pick-and-place in simulation."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..telemetry.events import utc_now


@dataclass
class TaskRecord:
    task_id: str
    kind: str
    status: str = "CREATED"
    detail: str = ""
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)
    result: dict | None = None

    def to_dict(self) -> dict:
        return {
            "task_id": self.task_id,
            "kind": self.kind,
            "status": self.status,
            "detail": self.detail,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "result": self.result,
        }


class TaskManager:
    def __init__(self) -> None:
        self.tasks: dict[str, TaskRecord] = {}
        self._counter = 0

    def create(self, kind: str, detail: str = "") -> TaskRecord:
        self._counter += 1
        task_id = f"sim-task-{self._counter:03d}"
        task = TaskRecord(task_id=task_id, kind=kind, detail=detail)
        self.tasks[task_id] = task
        return task

    def update(self, task: TaskRecord, status: str, detail: str = "", result: dict | None = None) -> TaskRecord:
        task.status = status
        task.detail = detail
        task.updated_at = utc_now()
        if result is not None:
            task.result = result
        return task

    def get(self, task_id: str) -> TaskRecord:
        if task_id not in self.tasks:
            raise KeyError(f"unknown simulation task {task_id!r}")
        return self.tasks[task_id]

    def recent(self, limit: int = 20) -> list[dict]:
        items = list(self.tasks.values())[-limit:]
        return [task.to_dict() for task in reversed(items)]

    def clear(self) -> None:
        self.tasks.clear()

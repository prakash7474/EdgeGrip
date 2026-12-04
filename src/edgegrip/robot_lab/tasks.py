"""Task lifecycle store: unique ids, reservations and full state history."""

from __future__ import annotations

from .safety import SafetyController
from .types import TaskEvent, TaskRecord, TaskState, utc_now

ACTIVE_STATES = {
    TaskState.DETECTING,
    TaskState.OBJECT_SELECTED,
    TaskState.PLANNING,
    TaskState.VALIDATING,
    TaskState.AWAITING_APPROVAL,
    TaskState.EXECUTING,
    TaskState.VERIFYING,
}
FAILURE_STATES = {
    TaskState.NO_TARGET,
    TaskState.AMBIGUOUS_TARGET,
    TaskState.UNREACHABLE,
    TaskState.COLLISION,
    TaskState.GRASP_FAILED,
    TaskState.TIMEOUT,
    TaskState.CANCELLED,
    TaskState.SAFETY_STOP,
}


class TaskStore:
    def __init__(self) -> None:
        self._tasks: dict[str, TaskRecord] = {}
        self._order: list[str] = []
        self._next_id = 1

    def create(self, instruction: str) -> TaskRecord:
        task_id = f"task-{self._next_id:03d}"
        self._next_id += 1
        task = TaskRecord(task_id=task_id, instruction=instruction)
        self._tasks[task_id] = task
        self._order.append(task_id)
        self.transition(task, TaskState.IDLE, "task created")
        return task

    def get(self, task_id: str) -> TaskRecord:
        task = self._tasks.get(task_id)
        if task is None:
            raise KeyError(f"unknown task_id {task_id!r}")
        return task

    def transition(self, task: TaskRecord, state: TaskState, detail: str = "") -> TaskRecord:
        if task.state == state and task.history:
            return task
        task.state = state
        task.updated_at = utc_now()
        task.history.append(TaskEvent(state=state, timestamp=task.updated_at, detail=detail))
        return task

    def active_for_object(self, track_id: str) -> TaskRecord | None:
        for task_id in reversed(self._order):
            task = self._tasks[task_id]
            if task.track_id == track_id and task.state in ACTIVE_STATES:
                return task
        return None

    def recent(self, limit: int = 20) -> list[TaskRecord]:
        return [self._tasks[task_id] for task_id in reversed(self._order[-limit:])]

    def all(self) -> list[TaskRecord]:
        return [self._tasks[task_id] for task_id in self._order]

    def active(self) -> TaskRecord | None:
        for task in reversed(self.all()):
            if task.state in ACTIVE_STATES:
                return task
        return None

    def prune(self, keep: int = 100) -> None:
        while len(self._order) > keep:
            task_id = self._order.pop(0)
            self._tasks.pop(task_id, None)


def fail_task(task: TaskRecord, state: TaskState, reason: str) -> TaskRecord:
    task.state = state
    task.updated_at = utc_now()
    task.reasons.append(reason)
    task.history.append(TaskEvent(state=state, timestamp=task.updated_at, detail=reason))
    return task


def task_timed_out(task: TaskRecord, safety: SafetyController) -> bool:
    if task.created_at is None:
        return False
    fresh, _ = safety.task_is_fresh(task.created_at, timeout_s=safety.config.task_timeout_s)
    return not fresh

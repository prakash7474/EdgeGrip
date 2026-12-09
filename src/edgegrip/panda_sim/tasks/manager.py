"""Task registry and background execution for pick-and-place.

Only one task may own the arm at a time. Status polling is always available
while a task runs because the worker releases the engine lock between motion
segments.
"""

from __future__ import annotations

import threading
import uuid
from typing import Any

from ..errors import TaskConflict
from .pick_place import PickPlaceRecord, PickPlaceTask


class TaskManager:
    def __init__(self, engine, max_records: int = 20) -> None:
        self.engine = engine
        self.max_records = max_records
        self._records: dict[str, PickPlaceRecord] = {}
        self._order: list[str] = []
        self._active_id: str | None = None
        self._threads: dict[str, threading.Thread] = {}
        self._lock = threading.RLock()

    def start(
        self,
        instruction: str,
        *,
        place_position=None,
    ) -> PickPlaceRecord:
        with self._lock:
            active = self._records.get(self._active_id or "")
            if active is not None and not active.terminal:
                raise TaskConflict(
                    f"task {active.task_id} is already running ({active.state.value})"
                )
            task_id = f"panda-{uuid.uuid4().hex[:10]}"
            record = PickPlaceRecord(
                task_id=task_id,
                instruction=str(instruction),
                place_position=tuple(
                    float(value)
                    for value in (place_position or self.engine.config.place_position)
                ),
            )
            self._records[task_id] = record
            self._order.append(task_id)
            while len(self._order) > self.max_records:
                old = self._order.pop(0)
                self._records.pop(old, None)
                self._threads.pop(old, None)
            self._active_id = task_id
            self.engine.motion_busy = True
            self.engine.events.log(
                "task_created", instruction, task_id=task_id
            )
            thread = threading.Thread(
                target=self._run,
                args=(record,),
                name=f"panda-task-{task_id}",
                daemon=True,
            )
            self._threads[task_id] = thread
            thread.start()
            return record

    def _run(self, record: PickPlaceRecord) -> None:
        task = PickPlaceTask(self.engine, record)
        task.run()

    def get(self, task_id: str) -> PickPlaceRecord | None:
        with self._lock:
            return self._records.get(task_id)

    def list(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            ids = list(reversed(self._order))[:limit]
            return [self._records[task_id].to_dict() for task_id in ids if task_id in self._records]

    def active_task(self) -> PickPlaceRecord | None:
        with self._lock:
            record = self._records.get(self._active_id or "")
            return record if record is not None and not record.terminal else None

    def cancel(self, task_id: str | None = None) -> bool:
        with self._lock:
            record = self._records.get(task_id or self._active_id or "")
            if record is None or record.terminal:
                return False
            record.cancel_event.set()
            self.engine.events.log("task_cancelled", task_id=record.task_id)
            return True

    def cancel_all(self) -> None:
        with self._lock:
            for record in self._records.values():
                if not record.terminal:
                    record.cancel_event.set()

    def state(self) -> dict[str, Any]:
        with self._lock:
            active = self.active_task()
            return {
                "active_task_id": active.task_id if active else None,
                "active_state": active.state.value if active else None,
                "count": len(self._records),
                "tasks": self.list(limit=10),
            }

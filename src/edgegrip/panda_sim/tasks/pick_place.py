"""Autonomous pick-and-place state machine.

The task uses perception to choose a target and estimate its 3-D position, then
plans grasps, collision-checked Cartesian paths and trajectories. Success is
only reported after contact-based grasp verification and measured object lift,
and after a verified release at the destination.
"""

from __future__ import annotations

import math
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from ..errors import IKFailure, SafetyViolation


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class TaskState(str, Enum):
    IDLE = "IDLE"
    PERCEPTION = "PERCEPTION"
    TARGET_SELECTION = "TARGET_SELECTION"
    GRASP_PLANNING = "GRASP_PLANNING"
    PREGRASP = "PREGRASP"
    APPROACH = "APPROACH"
    GRASP = "GRASP"
    GRASP_VERIFICATION = "GRASP_VERIFICATION"
    LIFT = "LIFT"
    TRANSFER = "TRANSFER"
    PLACE_APPROACH = "PLACE_APPROACH"
    PLACE = "PLACE"
    RELEASE = "RELEASE"
    RELEASE_VERIFICATION = "RELEASE_VERIFICATION"
    RETREAT = "RETREAT"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    EMERGENCY_STOP = "EMERGENCY_STOP"


TERMINAL_STATES = {TaskState.COMPLETED, TaskState.FAILED, TaskState.EMERGENCY_STOP}


@dataclass
class TaskEvent:
    state: str
    timestamp: str
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"state": self.state, "timestamp": self.timestamp, "detail": self.detail}


@dataclass
class PerceivedGraspTarget:
    """The subset of an object the grasp planner needs (all perception-based)."""

    name: str
    position: tuple[float, float, float]
    orientation: tuple[float, float, float, float]
    grasp_width: float
    body_id: int = -1


@dataclass
class PickPlaceRecord:
    task_id: str
    instruction: str
    place_position: tuple[float, float, float]
    state: TaskState = TaskState.IDLE
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)
    history: list[TaskEvent] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    success: bool = False
    target: dict[str, Any] | None = None
    grasp_plan: dict[str, Any] | None = None
    perception: dict[str, Any] | None = None
    contacts: dict[str, Any] | None = None
    lift_m: float | None = None
    place_error_m: float | None = None
    retries: int = 0
    latencies: dict[str, float] = field(default_factory=dict)
    result: dict[str, Any] | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False)

    @property
    def terminal(self) -> bool:
        return self.state in TERMINAL_STATES

    def transition(self, state: TaskState, detail: str = "") -> None:
        with self.lock:
            self.state = state
            self.updated_at = _now()
            self.history.append(TaskEvent(state.value, self.updated_at, detail))

    def fail(self, reason: str) -> None:
        with self.lock:
            self.reasons.append(reason)
            self.success = False
            self.transition(TaskState.FAILED, reason)

    def to_dict(self) -> dict[str, Any]:
        with self.lock:
            return {
                "task_id": self.task_id,
                "instruction": self.instruction,
                "state": self.state.value,
                "created_at": self.created_at,
                "updated_at": self.updated_at,
                "success": self.success,
                "reasons": list(self.reasons),
                "history": [event.to_dict() for event in self.history],
                "target": self.target,
                "grasp_plan": self.grasp_plan,
                "perception": self.perception,
                "contacts": self.contacts,
                "lift_m": None if self.lift_m is None else round(self.lift_m, 5),
                "place_error_m": None if self.place_error_m is None else round(self.place_error_m, 5),
                "retries": self.retries,
                "latencies_ms": {key: round(value, 3) for key, value in self.latencies.items()},
                "result": self.result,
                "place_position": list(self.place_position),
            }


class PickPlaceTask:
    MAX_GRASP_RETRIES = 1

    def __init__(self, engine, record: PickPlaceRecord) -> None:
        self.engine = engine
        self.record = record
        self.config = engine.config
        self.ground_truth_object = None
        self.observation = None
        self._z_before_grasp: float | None = None

    # --------------------------------------------------------------- helpers
    def _check_abort(self) -> None:
        # Check the hardware-style latch first: an estop also sets the cancel
        # flag, and the task must report EMERGENCY_STOP rather than FAILED.
        if self.engine.safety.estop.latched:
            raise _EmergencyStop(self.engine.safety.estop.reason)
        if self.record.cancel_event.is_set():
            raise _TaskAborted("task cancelled")

    def _transition(self, state: TaskState, detail: str = "") -> None:
        self._check_abort()
        self.record.transition(state, detail)
        self.engine.events.log("task_state", detail, task_id=self.record.task_id, state=state.value)

    def _find_ground_truth(self):
        if self.observation is None:
            return None
        item = self.engine.objects.by_body(self.observation.body_id)
        if item is not None:
            return item
        # Evaluation-only fallback: nearest body to the estimated position.
        best = None
        best_distance = 0.10
        for candidate in self.engine.objects.all():
            distance = math.dist(candidate.position, self.observation.world_position)
            if distance < best_distance:
                best_distance = distance
                best = candidate
        return best

    def _object_z(self) -> float | None:
        if self.ground_truth_object is None:
            return None
        self.engine.objects.refresh()
        return self.ground_truth_object.position[2]

    # ------------------------------------------------------------ main flow
    def run(self) -> None:
        started = time.perf_counter()
        try:
            self._run()
        except _TaskAborted as exc:
            self.record.reasons.append(str(exc))
            self.record.transition(TaskState.FAILED, str(exc))
        except _EmergencyStop as exc:
            self.record.reasons.append(f"emergency stop: {exc}")
            self.record.transition(TaskState.EMERGENCY_STOP, str(exc))
        except SafetyViolation as exc:
            self.record.fail(f"safety rejection: {exc}")
        except Exception as exc:  # pragma: no cover - defensive
            self.record.fail(f"unexpected task error: {type(exc).__name__}: {exc}")
        finally:
            self.record.latencies["task_total_ms"] = (time.perf_counter() - started) * 1000.0
            self.record.result = {
                "success": self.record.success,
                "state": self.record.state.value,
                "reasons": list(self.record.reasons),
                "lift_m": self.record.lift_m,
                "place_error_m": self.record.place_error_m,
            }
            self.engine.events.log(
                "task_finished",
                f"{self.record.state.value} success={self.record.success}",
                task_id=self.record.task_id,
                lift_m=self.record.lift_m,
            )
            self._release_control()

    def _release_control(self) -> None:
        self.engine.motion_busy = False

    def _run(self) -> None:
        engine = self.engine
        record = self.record
        self._transition(TaskState.IDLE, "task accepted")

        # --- perception ----------------------------------------------------
        self._transition(TaskState.PERCEPTION, "capturing RGB-D and analysing")
        started = time.perf_counter()
        perception = engine.run_perception(record.instruction)
        record.perception = {
            "backend": perception.backend,
            "observations": [obs.to_dict() for obs in perception.observations],
            "warnings": perception.warnings,
            "selection_reason": perception.selection_reason,
            "inference_ms": round(perception.inference_ms, 3),
            "total_ms": round(perception.total_ms, 3),
        }
        record.latencies["perception_ms"] = (time.perf_counter() - started) * 1000.0
        self._check_abort()

        # --- target selection ---------------------------------------------
        self._transition(TaskState.TARGET_SELECTION, record.instruction)
        selected = perception.selected
        if selected is None:
            record.fail("no reliable target: " + (perception.selection_reason or "none detected"))
            return
        if not selected.valid:
            record.fail("selected observation has no reliable 3-D estimate: " + "; ".join(selected.reasons))
            return
        self.observation = selected
        self.ground_truth_object = self._find_ground_truth()
        record.target = {
            "label": selected.label,
            "confidence": selected.confidence,
            "world_position": list(selected.world_position),
            "uncertainty_m": selected.uncertainty_m,
            "segmentation_body_id": selected.body_id,
            "evaluation_body": self.ground_truth_object.name if self.ground_truth_object else None,
        }

        # --- grasp planning -----------------------------------------------
        self._transition(TaskState.GRASP_PLANNING, "generating and validating candidates")
        # The estimate is the visible top surface; aim slightly below it so the
        # pads straddle the object rather than pinch the top corner.
        grasp_target = PerceivedGraspTarget(
            name=selected.label,
            position=(
                selected.world_position[0],
                selected.world_position[1],
                selected.world_position[2] - 0.012,
            ),
            orientation=(0.0, 0.0, 0.0, 1.0),
            grasp_width=max(0.015, min(self.config.max_grasp_width_m - 0.005, selected.estimated_width_m)),
            body_id=selected.body_id,
        )
        plan_started = time.perf_counter()
        grasp_plan = engine.grasp_planner.plan(grasp_target)
        record.latencies["grasp_planning_ms"] = (time.perf_counter() - plan_started) * 1000.0
        record.grasp_plan = grasp_plan.to_dict()
        if not grasp_plan.ok:
            record.fail("no feasible grasp: " + "; ".join(grasp_plan.reasons))
            return
        candidate = grasp_plan.selected
        assert candidate is not None
        if self.ground_truth_object is not None:
            predicted = grasp_target.position
            truth = self.ground_truth_object.position
            record.target["estimate_error_m"] = round(math.dist(predicted, truth), 5)
        ignore = {candidate_body for candidate_body in (selected.body_id,) if candidate_body >= 0}

        # --- pregrasp ------------------------------------------------------
        self._transition(TaskState.PREGRASP, "opening gripper and moving above target")
        engine.gripper.open()
        result = engine.move_cartesian(
            candidate.pregrasp_position,
            candidate.orientation,
            ignore_bodies=ignore,
            task=record,
        )
        if not result.ok:
            record.fail(f"pregrasp motion failed: {result.status} {result.message}")
            return
        pregrasp_error = math.dist(
            engine.kinematics.get_end_effector_position(),
            candidate.pregrasp_position,
        )
        if pregrasp_error > 0.02:
            record.fail(f"pregrasp pose error {pregrasp_error * 1000:.1f} mm")
            return

        # --- approach ------------------------------------------------------
        for attempt in range(self.MAX_GRASP_RETRIES + 1):
            record.retries = attempt
            self._transition(TaskState.APPROACH, f"descending to grasp pose (attempt {attempt + 1})")
            result = engine.move_cartesian(
                candidate.position,
                candidate.orientation,
                ignore_bodies=ignore,
                task=record,
            )
            if not result.ok:
                record.fail(f"approach failed: {result.status} {result.message}")
                return
            distance = math.dist(
                engine.kinematics.get_end_effector_position(), candidate.position
            )
            if distance > 0.02:
                record.fail(f"approach pose error {distance * 1000:.1f} mm")
                return

            # --- grasp ----------------------------------------------------
            self._transition(TaskState.GRASP, "closing fingers")
            engine.gripper.close(object_id=selected.body_id)
            verification = engine.gripper.verify_grasp(selected.body_id)
            record.contacts = {"grasp": verification.to_dict()}

            # --- grasp verification --------------------------------------
            self._transition(
                TaskState.GRASP_VERIFICATION,
                "checking contacts and physical lift",
            )
            if not verification.grasped:
                record.reasons.append(f"grasp attempt {attempt + 1}: {verification.reason}")
                if attempt < self.MAX_GRASP_RETRIES:
                    engine.gripper.open()
                    engine.move_cartesian(
                        candidate.pregrasp_position,
                        candidate.orientation,
                        ignore_bodies=ignore,
                        task=record,
                    )
                    continue
                record.fail("grasp verification failed: " + verification.reason)
                return

            z_before = self._object_z()
            self._z_before_grasp = z_before
            lift_probe = engine.move_cartesian(
                (candidate.position[0], candidate.position[1], candidate.position[2] + 0.02),
                candidate.orientation,
                ignore_bodies=ignore,
                task=record,
            )
            engine.manager.step(60)
            z_after = self._object_z()
            lift = None if z_before is None or z_after is None else z_after - z_before
            record.lift_m = lift
            still_contact = engine.gripper.verify_grasp(selected.body_id)
            record.contacts = {
                "grasp": still_contact.to_dict(),
                "lift_contacts": still_contact.to_dict(),
            }
            if not lift_probe.ok or lift is None or lift < 0.012 or not still_contact.grasped:
                record.reasons.append(
                    f"grasp attempt {attempt + 1}: lift {lift if lift is None else round(lift, 4)} m, "
                    f"contacts {still_contact.reason}"
                )
                if attempt < self.MAX_GRASP_RETRIES:
                    engine.gripper.open()
                    engine.move_cartesian(
                        candidate.pregrasp_position,
                        candidate.orientation,
                        ignore_bodies=ignore,
                        task=record,
                    )
                    continue
                record.fail("object was not physically held through the verification lift")
                return
            break

        # --- lift ----------------------------------------------------------
        self._transition(TaskState.LIFT, "lifting to transfer height")
        lift_target = (
            candidate.position[0],
            candidate.position[1],
            candidate.position[2] + self.config.retreat_height_m,
        )
        result = engine.move_cartesian(
            lift_target, candidate.orientation, ignore_bodies=ignore, task=record
        )
        if not result.ok:
            record.fail(f"lift failed: {result.status} {result.message}")
            return
        lift_now = self._object_z()
        if lift_now is not None and self._z_before_grasp is not None:
            self.record.lift_m = lift_now - self._z_before_grasp

        # --- transfer ------------------------------------------------------
        self._transition(TaskState.TRANSFER, "moving to placement area")
        place = record.place_position
        above = (place[0], place[1], place[2] + 0.12)
        result = engine.move_cartesian(
            above, candidate.orientation, ignore_bodies=ignore, task=record
        )
        if not result.ok:
            record.fail(f"transfer failed: {result.status} {result.message}")
            return
        carried_z = self._object_z()

        # --- place ---------------------------------------------------------
        self._transition(TaskState.PLACE_APPROACH, "lowering the object")
        result = engine.move_cartesian(
            place, candidate.orientation, ignore_bodies=ignore, task=record
        )
        if not result.ok:
            record.fail(f"place approach failed: {result.status} {result.message}")
            return

        self._transition(TaskState.PLACE, "object at destination; releasing")
        if carried_z is None:
            record.reasons.append("object height could not be measured during transfer")

        # --- release -------------------------------------------------------
        self._transition(TaskState.RELEASE, "opening gripper")
        engine.gripper.open()
        engine.manager.step(90)
        after_release = self._object_z()
        contacts_after = engine.gripper.contacts(selected.body_id)
        record.contacts = {
            **(record.contacts or {}),
            "after_release": contacts_after,
            "object_z_after_release": after_release,
        }

        # --- release verification -----------------------------------------
        self._transition(TaskState.RELEASE_VERIFICATION, "confirming the object stayed behind")
        half_height = (
            self.ground_truth_object.half_height
            if self.ground_truth_object is not None
            else 0.02
        )
        expected_z = self.config.table_top_z + half_height
        place_error = None
        if after_release is not None:
            place_error = abs(after_release - expected_z)
        record.place_error_m = place_error
        if contacts_after > 0:
            record.fail("fingers still touch the object after release")
            return
        if after_release is None or place_error is None or place_error > 0.05:
            record.fail(
                "object did not settle at the destination "
                f"(z={after_release}, expected≈{expected_z:.3f})"
            )
            return

        # --- retreat -------------------------------------------------------
        self._transition(TaskState.RETREAT, "retreating and returning home")
        result = engine.move_cartesian(
            (place[0], place[1], place[2] + 0.14),
            candidate.orientation,
            ignore_bodies=ignore,
            task=record,
        )
        if not result.ok:
            record.fail(f"retreat failed: {result.status} {result.message}")
            return
        engine.manager.step(60)
        settled = self._object_z()
        moved = None if settled is None else abs(settled - after_release)
        if moved is not None and moved > 0.02:
            record.fail(
                f"object moved {moved * 1000:.1f} mm while retreating; release not stable"
            )
            return
        home = engine.move_home(task=record)
        if not home.ok:
            record.reasons.append(f"return home returned {home.status}: {home.message}")

        record.success = True
        record.result = {
            "success": True,
            "object": selected.label,
            "lift_m": record.lift_m,
            "place_error_m": record.place_error_m,
            "contacts": record.contacts,
            "verification": "contact + measured lift + stable release",
        }
        self._transition(TaskState.COMPLETED, "pick-and-place verified")


class _TaskAborted(Exception):
    pass


class _EmergencyStop(Exception):
    pass

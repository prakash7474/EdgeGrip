"""Robot Lab orchestration: perception -> decision -> grasp -> motion -> sim.

The engine owns a single simulation backend. All state mutations are guarded by
a re-entrant lock; an execution additionally holds a non-blocking motion lock so
duplicate executions are refused while ``stop``/``pause`` stay responsive.
"""

from __future__ import annotations

import io
import threading
import time
from dataclasses import dataclass, field

from .backend import BackendUnavailable, pybullet_available
from .calibration import TableCalibration, pinhole_homography
from .config import LabConfig, load_lab_config
from .grasp.planner import GraspPlanner
from .inventory import SceneInventory
from .mock_backend import MockBackend
from .motion.collision_checker import CollisionChecker
from .motion.executor import ExecutionResult, MotionExecutor
from .motion.kinematics import ArmKinematics
from .motion.planner import MotionPlanner
from .perception import (
    GroundingDinoPerception,
    PerceptionResult,
    PerceptionUnavailable,
    build_perception,
)
from .pybullet_backend import PyBulletBackend
from .safety import ExecutionInterrupted, SafetyController, SafetyViolation
from .target_selector import (
    SELECTION_AMBIGUOUS,
    SELECTION_NO_TARGET,
    SELECTION_SELECTED,
    TargetSelector,
)
from .tasks import FAILURE_STATES, TaskStore, fail_task
from .types import (
    AutonomyMode,
    PerceptionSource,
    TaskRecord,
    TaskState,
    utc_now,
)


class TaskConflict(RuntimeError):
    """Raised for duplicate or already-finished task operations."""


@dataclass
class LabMetrics:
    """Measured timings; mock/real and simulation/physical stay separate."""

    samples: dict[str, list[float]] = field(default_factory=dict)
    trials: int = 0
    successes: int = 0
    max_samples: int = 200

    def record(self, name: str, value_ms: float) -> None:
        series = self.samples.setdefault(name, [])
        series.append(float(value_ms))
        if len(series) > self.max_samples:
            del series[0 : len(series) - self.max_samples]

    def _percentile(self, values: list[float], fraction: float) -> float | None:
        if not values:
            return None
        ordered = sorted(values)
        index = min(len(ordered) - 1, max(0, int(round(fraction * (len(ordered) - 1)))))
        return round(ordered[index], 3)

    def summary(self) -> dict:
        metrics = {}
        for name, values in sorted(self.samples.items()):
            metrics[name] = {
                "count": len(values),
                "p50_ms": self._percentile(values, 0.5),
                "p95_ms": self._percentile(values, 0.95),
                "unit": "ms",
            }
        return {
            "metrics": metrics,
            "grasp_trials": self.trials,
            "grasp_successes": self.successes,
            "grasp_success_rate": (
                round(self.successes / self.trials, 4) if self.trials else None
            ),
            "scope": "simulation only; separate from physical robot metrics",
            "measurement_note": (
                "Mock perception timings measure local code only and are not model latency."
            ),
        }


class RobotLabEngine:
    def __init__(
        self,
        config: LabConfig | None = None,
        *,
        backend=None,
        perception=None,
        calibration: TableCalibration | None = None,
        detector=None,
        scripted_detections: list[dict] | None = None,
    ) -> None:
        self.config = config or load_lab_config()
        self.backend_error = ""
        if backend is None:
            backend = self._create_backend()
        self.backend = backend
        self.calibration = calibration or getattr(
            backend, "calibration", None
        ) or pinhole_homography(self.config.camera)

        self.arm_kinematics = ArmKinematics(self.config.arm)
        self.collision_checker = CollisionChecker(self.config, self.arm_kinematics)
        self.grasp_planner = GraspPlanner(
            self.config, self.arm_kinematics, self.collision_checker
        )
        self.motion_planner = MotionPlanner(
            self.config, self.arm_kinematics, self.collision_checker
        )
        self.safety = SafetyController(self.config, mode=self.config.autonomy)
        self.executor = MotionExecutor(self.backend, self.config, self.safety)
        self.inventory = SceneInventory(self.config, self.calibration)
        self.tasks = TaskStore()
        self.selector = TargetSelector(self.config)
        self.perception = perception or build_perception(
            self.config,
            self.calibration,
            detector=detector,
            scripted=scripted_detections,
        )
        self.metrics = LabMetrics()
        self.last_perception: PerceptionResult | None = None
        self.last_frame_at: str | None = None
        self._lock = threading.RLock()
        self._motion_lock = threading.Lock()
        self._frame_cache: tuple[float, bytes, int, int] | None = None
        self._warnings: list[str] = []
        if self.backend_error:
            self._warnings.append(self.backend_error)
        if self.config.perception_mode != PerceptionSource.MOCK:
            self._warnings.append(
                "Real model mode: inference needs the optional perception stack and "
                "returns 503 when it is unavailable. No result is fabricated."
            )

    # ------------------------------------------------------------------ setup
    def _create_backend(self):
        preference = self.config.backend_preference
        available, reason = pybullet_available()
        if preference == "mock":
            return MockBackend(self.config)
        if available:
            return PyBulletBackend(self.config)
        self.backend_error = (
            f"Requested backend {preference!r} is unavailable ({reason}); "
            "the deterministic mock backend is active instead."
        )
        return MockBackend(self.config)

    @property
    def backend_kind(self) -> str:
        return getattr(self.backend, "name", "unknown")

    @property
    def perception_label(self) -> str:
        if self.last_perception is not None:
            return self.last_perception.labels.get("perception", self.last_perception.source.value)
        return {
            PerceptionSource.MOCK: "MOCK PERCEPTION (fixture projection)",
            PerceptionSource.GROUNDING_DINO: "REAL MODEL (Grounding DINO)",
            PerceptionSource.SIMULATOR: "REAL MODEL on simulator RGB",
        }.get(self.config.perception_mode, self.config.perception_mode.value)

    # -------------------------------------------------------------- perception
    def _render_image_locked(self):
        self._ensure_backend_connected()
        return self.backend.render_frame()

    def _ensure_backend_connected(self) -> None:
        try:
            self.backend.connect()
        except BackendUnavailable:
            raise
        except Exception as exc:
            raise BackendUnavailable(f"simulation backend failed to start: {exc}") from exc

    def _infer_locked(self, image=None) -> PerceptionResult:
        resolved_image = image
        if resolved_image is None and isinstance(self.perception, GroundingDinoPerception):
            resolved_image = self._render_image_locked()
        result = self.perception.detect(resolved_image)
        tracking_started = time.perf_counter()
        self.inventory.apply_detections(result.detections, source=result.source)
        self.metrics.record(
            "tracking_ms", (time.perf_counter() - tracking_started) * 1000.0
        )
        source_key = "real" if result.source != PerceptionSource.MOCK else "mock"
        self.metrics.record(f"perception_{source_key}_ms", result.inference_ms)
        self.last_perception = result
        return result

    def infer(self, image=None) -> dict:
        with self._lock:
            result = self._infer_locked(image)
            snapshot = self.inventory.snapshot()
            return {
                "perception": result.to_dict(),
                "inventory": snapshot.to_dict(),
                "labels": {
                    "perception": result.labels.get("perception", result.source.value),
                    "source": result.source.value,
                },
            }

    # ------------------------------------------------------------------ status
    def status(self) -> dict:
        joints = tuple(self.backend.get_joint_positions()) if self.backend else tuple(
            self.config.arm.home_joints
        )
        try:
            tip = self.arm_kinematics.forward(joints)["tool_tip"]
        except Exception:
            tip = None
        backend_status = self.backend.status() if self.backend else {"backend": "none"}
        backend_status = dict(backend_status)
        backend_status["requested"] = self.config.backend_preference
        backend_status["error"] = self.backend_error or None
        objects = self.inventory.summary()
        return {
            "available": self.config.enabled,
            "simulation_only": True,
            "physical_actuation": "disabled",
            "backend": backend_status,
            "perception": {
                "mode": self.config.perception_mode.value,
                "label": self.perception_label,
                "source": self.config.perception_mode.value,
                "last_run": self.last_perception.to_dict() if self.last_perception else None,
                "segmentation_enabled": self.config.segmentation_enabled,
            },
            "safety": self.safety.status(),
            "arm": {
                "model": "EdgeGrip Industrial Arm V2",
                "dof": 6,
                "joint_names": list(self.config.arm.joint_names),
                "joint_positions": [round(value, 5) for value in joints],
                "joint_positions_deg": [
                    round(value * 57.29577951308232, 2) for value in joints
                ],
                "joint_states": self._joint_states(),
                "joint_limits": [list(limit) for limit in self.config.arm.joint_limits],
                "joint_limits_deg": [
                    [round(low * 57.29577951308232, 1), round(high * 57.29577951308232, 1)]
                    for low, high in self.config.arm.joint_limits
                ],
                "joint_velocity_limits": list(self.config.arm.joint_velocity_limits),
                "end_effector": self._end_effector_pose(joints),
                "payload_target_kg": 2.0,
                "hand": {
                    "finger_count": self.config.hand.finger_count,
                    "min_opening_m": self.config.hand.min_opening_m,
                    "max_opening_m": self.config.hand.max_opening_m,
                    "preshape": self.config.hand.preshape_open,
                },
                "tool_tip": tip,
                "home_joints": list(self.config.arm.home_joints),
            },
            "tool": self._tool_status(),
            "telemetry": {
                "events": list(self.safety.events[-10:]),
                "metrics": self.metrics.summary(),
                "joint_effort": [
                    state.get("applied_torque", 0.0) for state in self._joint_states()
                ],
            },
            "workspace": self.config.workspace.to_dict(),
            "camera": {
                **self.config.camera.to_dict(),
                "calibration": self.calibration.to_dict(),
            },
            "inventory": objects,
            "tasks": {
                "count": len(self.tasks.all()),
                "active": self.tasks.active().to_dict() if self.tasks.active() else None,
            },
            "frame": self.frame_meta(),
            "metrics": self.metrics.summary(),
            "warnings": list(self._warnings),
            "ground_truth": {
                "available": True,
                "usage": "evaluation and lift verification only; never a perception input",
            },
        }

    def scene(self) -> dict:
        with self._lock:
            evaluation = None
            try:
                evaluation = self.backend.scene()
            except Exception as exc:
                evaluation = {
                    "backend": self.backend_kind,
                    "available": False,
                    "error": str(exc),
                    "evaluation_only": True,
                }
            return {
                "inventory": self.inventory.snapshot().to_dict(),
                "evaluation": evaluation,
                "labels": {
                    "inventory": self.perception_label,
                    "evaluation": "SIMULATOR GROUND TRUTH - EVALUATION ONLY",
                },
                "overlay": self.overlay(),
                "safety": self.safety.status(),
            }

    def overlay(self) -> dict:
        """Image-space helpers for the dashboard overlay (no ground truth)."""

        task = self.tasks.active()
        if task is None:
            recent = self.tasks.recent(1)
            task = recent[0] if recent else None
        payload = {
            "task_id": task.task_id if task else None,
            "track_id": task.track_id if task else None,
            "grasp_point_px": None,
            "approach_point_px": None,
            "lift_point_px": None,
        }
        selected = task.grasp_plan.selected if task and task.grasp_plan else None
        if selected is not None:
            try:
                payload["grasp_point_px"] = list(self.calibration.table_point_to_image(
                    selected.grasp_x, selected.grasp_y,
                ))
                approach = self.calibration.table_point_to_image(
                    selected.grasp_x, selected.grasp_y,
                )
                lift = self.calibration.table_point_to_image(
                    selected.grasp_x, selected.grasp_y,
                )
                payload["approach_point_px"] = [approach[0], approach[1]]
                payload["lift_point_px"] = [lift[0], lift[1]]
            except Exception:
                payload["grasp_point_px"] = None
        return payload

    def objects(self) -> dict:
        summary = self.inventory.summary()
        return {
            **summary,
            "threshold": self.config.confidence_threshold,
            "perception": {
                "mode": self.config.perception_mode.value,
                "label": self.perception_label,
            },
            "coordinates": "table metres, z from the planar calibration (RGB only)",
        }

    def tasks_payload(self, limit: int = 20) -> dict:
        return {
            "tasks": [task.to_dict() for task in self.tasks.recent(limit)],
            "active_task_id": (self.tasks.active().task_id if self.tasks.active() else None),
            "autonomy": self.safety.mode.value,
        }

    def task(self, task_id: str) -> dict:
        return self.tasks.get(task_id).to_dict()

    # ------------------------------------------------------------------- tasks
    def create_task(self, instruction: str) -> TaskRecord:
        with self._lock:
            if not self.config.enabled:
                raise SafetyViolation("Robot Lab is disabled", status="SAFETY_STOP")
            task = self.tasks.create(instruction)
            self.tasks.transition(task, TaskState.OBSERVING, "reading the current scene inventory")
            if not self.inventory.objects and self.config.perception_mode == PerceptionSource.MOCK:
                self._infer_locked()
            self.tasks.transition(task, TaskState.DETECTING, "inventory snapshot taken")
            selection_started = time.perf_counter()
            request = self.selector.parse(instruction)
            selection = self.selector.select(request, self.inventory)
            self.metrics.record(
                "object_selection_ms",
                (time.perf_counter() - selection_started) * 1000.0,
            )
            task.selection = selection.to_dict()

            if selection.status == SELECTION_NO_TARGET:
                fail_task(task, TaskState.NO_TARGET, selection.reason)
                return task
            if selection.status == SELECTION_AMBIGUOUS:
                fail_task(task, TaskState.AMBIGUOUS_TARGET, selection.reason)
                return task
            if request.intent == "find_all":
                task.result = {
                    "objects": [item.to_dict() for item in selection.candidates],
                    "count": len(selection.candidates),
                }
                self.tasks.transition(task, TaskState.COMPLETED, "inventory request completed")
                return task

            assert selection.selected is not None
            obj = selection.selected
            active = self.tasks.active_for_object(obj.track_id)
            if active is not None:
                raise TaskConflict(
                    f"{obj.track_id} is already reserved by active task {active.task_id}"
                )
            self.inventory.reserve(obj.track_id)
            task.track_id = obj.track_id
            task.label = obj.label
            self.tasks.transition(
                task, TaskState.OBJECT_SELECTED,
                f"selected {obj.label} ({obj.track_id}); {selection.reason}".strip("; "),
            )
            return task

    def _require_open_task(self, task_id: str) -> TaskRecord:
        task = self.tasks.get(task_id)
        if task.state in {
            TaskState.COMPLETED, TaskState.NO_TARGET, TaskState.AMBIGUOUS_TARGET,
            TaskState.UNREACHABLE, TaskState.COLLISION, TaskState.GRASP_FAILED,
            TaskState.TIMEOUT, TaskState.CANCELLED, TaskState.SAFETY_STOP,
        }:
            raise TaskConflict(f"task {task_id} is already finished ({task.state.value})")
        fresh, reason = self.safety.task_is_fresh(
            task.created_at, timeout_s=self.config.task_timeout_s
        )
        if not fresh:
            fail_task(task, TaskState.TIMEOUT, reason)
            raise TaskConflict(reason)
        return task

    def plan_task(self, task_id: str, *, approved: bool = False) -> TaskRecord:
        with self._lock:
            task = self._require_open_task(task_id)
            allowed, reason = self.safety.plan_allowed()
            if not allowed:
                raise SafetyViolation(reason, status="PLAN_REFUSED")
            if task.track_id is None:
                raise ValueError("task has no selected object to plan for")
            obj = self.inventory.get(task.track_id)
            if obj is None:
                fail_task(task, TaskState.NO_TARGET, "selected object is no longer in the inventory")
                return task
            if obj.state.value == "lost":
                fail_task(task, TaskState.NO_TARGET, "selected object was lost from view")
                return task

            self.tasks.transition(task, TaskState.PLANNING, "grasp planning started")
            geometry = self.grasp_planner.geometry_for(
                obj.box, self.calibration, label=obj.label,
            )
            grab = self.grasp_planner.plan(
                track_id=obj.track_id, label=obj.label,
                geometry=geometry, confidence=obj.confidence,
            )
            task.grasp_plan = grab
            self.metrics.record("grasp_planning_ms", grab.planning_ms)
            if grab.status != "VALID":
                state = (
                    TaskState.COLLISION
                    if any("collision" in reason.lower() for reason in grab.reasons)
                    else TaskState.UNREACHABLE
                )
                fail_task(task, state, "; ".join(grab.reasons) or "no valid grasp candidate")
                return task

            self.tasks.transition(task, TaskState.VALIDATING, "validating motion path")
            motion = self.motion_planner.plan_pick(
                task.task_id, grab, current_joints=tuple(self.backend.get_joint_positions()),
            )
            task.motion_plan = motion
            self.metrics.record("motion_planning_ms", motion.planning_ms)
            self.metrics.record("ik_ms", motion.ik_ms)
            if motion.status != "VALID":
                state = (
                    TaskState.COLLISION
                    if motion.status == "COLLISION"
                    else TaskState.UNREACHABLE
                )
                fail_task(
                    task, state,
                    "; ".join(motion.reasons) or f"motion plan rejected: {motion.status}",
                )
                return task

            self.tasks.transition(
                task, TaskState.AWAITING_APPROVAL,
                "grasp and motion plan validated; simulation execution has not started",
            )
            return task

    def execute_task(self, task_id: str, *, approved: bool = False) -> TaskRecord:
        task = self.tasks.get(task_id)
        if task.state == TaskState.COMPLETED or task.state in FAILURE_STATES:
            raise TaskConflict(f"task {task_id} is already finished ({task.state.value})")
        if task.motion_plan is None or task.state in {TaskState.OBJECT_SELECTED, TaskState.IDLE}:
            task = self.plan_task(task_id, approved=approved)

        allowed, reason = self.safety.execution_allowed(approved=approved)
        if not allowed:
            raise SafetyViolation(reason, status="EXECUTION_REFUSED")
        if task.state == TaskState.EXECUTING:
            raise TaskConflict("this task is already executing")
        if task.motion_plan is None or task.motion_plan.status != "VALID":
            raise ValueError("task has no validated motion plan")
        fresh, reason = self.safety.task_is_fresh(
            task.created_at, timeout_s=self.config.task_timeout_s
        )
        if not fresh:
            fail_task(task, TaskState.TIMEOUT, reason)
            raise TaskConflict(reason)
        if not self._motion_lock.acquire(blocking=False):
            raise TaskConflict("another simulated execution is already running")

        started = time.perf_counter()
        try:
            self.tasks.transition(task, TaskState.EXECUTING, "joint-space execution started")
            point = None
            if task.grasp_plan is not None and task.grasp_plan.selected is not None:
                point = (
                    task.grasp_plan.selected.grasp_x,
                    task.grasp_plan.selected.grasp_y,
                )
            try:
                execution = self.executor.execute(
                    task.motion_plan, track_id=task.track_id, approved=approved,
                    verification_point=point,
                )
            except ExecutionInterrupted as exc:
                state = (
                    TaskState.SAFETY_STOP if exc.status == "SAFETY_STOP" else TaskState.CANCELLED
                )
                fail_task(task, state, exc.reason)
                self._record_execution(started, False)
                return task
            except SafetyViolation as exc:
                fail_task(task, TaskState.SAFETY_STOP, exc.reason)
                self._record_execution(started, False)
                return task

            self.tasks.transition(task, TaskState.VERIFYING, "verifying contact and lift")
            task.result = {"execution": execution.to_dict()}
            success = execution.status == "COMPLETED" and execution.lift_verified
            if success:
                self.inventory.mark_grasped(task.track_id or "")
                self.tasks.transition(
                    task, TaskState.COMPLETED,
                    f"grasp verified in simulation; lift {execution.object_above_m * 1000:.1f} mm",
                )
            else:
                if task.track_id:
                    self.inventory.unrestrict(task.track_id)
                fail_task(
                    task, TaskState.GRASP_FAILED,
                    execution.detail or "simulated grasp did not lift the object",
                )
            self._record_execution(started, success)
            return task
        finally:
            self._motion_lock.release()

    def _record_execution(self, started: float, success: bool) -> None:
        self.metrics.record("simulation_task_ms", (time.perf_counter() - started) * 1000.0)
        self.metrics.trials += 1
        if success:
            self.metrics.successes += 1

    # -------------------------------------------------------------- frame/cache
    def frame_meta(self) -> dict:
        return {
            "cached": self._frame_cache is not None,
            "captured_at": self.last_frame_at,
            "width": self.config.camera.width,
            "height": self.config.camera.height,
            "endpoint": "/api/robot-lab/frame",
            "source": f"{self.backend_kind} camera",
        }

    def frame_jpeg(self) -> bytes:
        now = time.monotonic()
        if (
            self._frame_cache is not None
            and (now - self._frame_cache[0]) * 1000.0 <= self.config.frame_cache_ms
        ):
            return self._frame_cache[1]
        with self._lock:
            self._ensure_backend_connected()
            image = self.backend.render_frame()
            buffer = io.BytesIO()
            image.convert("RGB").save(buffer, format="JPEG", quality=82)
            payload = buffer.getvalue()
            self._frame_cache = (now, payload, image.width, image.height)
            self.last_frame_at = utc_now()
            return payload

    # ------------------------------------------------------- hardware-facing
    def _joint_states(self) -> list[dict]:
        getter = getattr(self.backend, "joint_states", None)
        if callable(getter):
            try:
                return list(getter())
            except Exception:
                pass
        joints = tuple(self.backend.get_joint_positions())
        return [
            {
                "name": name,
                "index": index,
                "position": round(float(value), 5),
                "position_deg": round(float(value) * 57.29577951308232, 2),
                "velocity": 0.0,
                "applied_torque": 0.0,
            }
            for index, (name, value) in enumerate(
                zip(self.config.arm.joint_names, joints)
            )
        ]

    def _end_effector_pose(self, joints) -> dict:
        getter = getattr(self.backend, "end_effector_pose", None)
        if callable(getter):
            try:
                return dict(getter())
            except Exception:
                pass
        try:
            return self.arm_kinematics.end_effector_pose(tuple(joints))
        except Exception:
            return {}

    def _tool_status(self) -> dict:
        getter = getattr(self.backend, "tool_status", None)
        if callable(getter):
            try:
                return dict(getter())
            except Exception:
                pass
        return {
            "attached": False,
            "tool_name": None,
            "available_tools": list(self.config.supported_tools),
            "attachment_valid": False,
            "gripper": None,
        }

    def set_joints(self, joints) -> dict:
        """Direct six-joint control in simulation (operator jog)."""

        with self._lock:
            if self.safety.estop:
                raise SafetyViolation(
                    f"emergency stop is latched: {self.safety.estop_reason}"
                )
            values = tuple(float(v) for v in joints)
            allowed, problems = self.arm_kinematics.within_limits(values)
            if not allowed:
                raise ValueError("; ".join(problems))
            self._ensure_backend_connected()
            self.backend.command_joints(values)
            if getattr(self.backend, "physics", False):
                self.backend.step(self.config.motion_samples_per_phase)
            return {
                "ok": True,
                "arm": {
                    "joint_names": list(self.config.arm.joint_names),
                    "joint_positions": [round(v, 5) for v in values],
                },
                "tool": self._tool_status(),
                "safety": self.safety.status(),
            }

    def select_tool(self, tool_name: str) -> dict:
        """Attach one of the interchangeable grippers through the tool changer."""

        if tool_name not in self.config.supported_tools:
            raise ValueError(
                f"unknown tool {tool_name!r}; choose one of {list(self.config.supported_tools)}"
            )
        with self._lock:
            if self.safety.estop:
                raise SafetyViolation(
                    f"emergency stop is latched: {self.safety.estop_reason}"
                )
            self._ensure_backend_connected()
            setter = getattr(self.backend, "set_tool", None)
            if callable(setter):
                tool = setter(tool_name)
            else:
                raise BackendUnavailable("the simulation backend does not support tool changing")
            return {"ok": True, "tool": tool, "safety": self.safety.status()}

    def detach_tool(self) -> dict:
        with self._lock:
            self._ensure_backend_connected()
            detach = getattr(self.backend, "detach_tool", None)
            if callable(detach):
                tool = detach()
            else:
                raise BackendUnavailable("the simulation backend does not support tool changing")
            return {"ok": True, "tool": tool, "safety": self.safety.status()}

    def gripper_command(
        self, *, action: str | None = None, opening_m: float | None = None
    ) -> dict:
        with self._lock:
            if self.safety.estop:
                raise SafetyViolation(
                    f"emergency stop is latched: {self.safety.estop_reason}"
                )
            tool = self._tool_status()
            if not tool.get("attached"):
                raise ValueError("attach a gripper before commanding it")
            if opening_m is not None:
                opening = float(opening_m)
            elif action == "close":
                opening = self.config.hand.min_opening_m
            elif action in {"open", None}:
                opening = self.config.hand.open_position_m
            else:
                raise ValueError("gripper action must be open or close")
            if not self.config.hand.min_opening_m <= opening <= self.config.hand.max_opening_m:
                raise ValueError(
                    f"opening {opening:.4f} m outside "
                    f"[{self.config.hand.min_opening_m:.4f}, {self.config.hand.max_opening_m:.4f}] m"
                )
            self._ensure_backend_connected()
            self.backend.command_fingers(opening)
            self._frame_cache = None
            return {
                "ok": True,
                "opening_m": opening,
                "tool": self._tool_status(),
                "finger_contacts": int(self.backend.finger_contacts()),
            }

    def telemetry(self) -> dict:
        return {
            "simulation_only": True,
            "events": list(self.safety.events[-20:]),
            "metrics": self.metrics.summary(),
            "warnings": list(self._warnings),
            "safety": self.safety.status(),
            "tool": self._tool_status(),
        }

    # -------------------------------------------------------------- controls
    def stop(self) -> dict:
        self.safety.trigger_estop("operator stop from Robot Lab (simulation only)")
        return self.safety.status()

    def pause(self) -> dict:
        self.safety.pause("operator pause")
        return self.safety.status()

    def resume(self) -> dict:
        self.safety.resume()
        return self.safety.status()

    def clear_estop(self) -> dict:
        self.safety.clear_estop()
        return self.safety.status()

    def set_mode(self, mode: AutonomyMode | str) -> dict:
        with self._lock:
            resolved = self.safety.set_mode(mode)
            return {"ok": True, "mode": resolved.value, "safety": self.safety.status()}

    def close(self) -> None:
        """Release the simulation backend; safe to call when already idle."""

        close = getattr(self.backend, "close", None)
        if callable(close):
            close()

    def reset(self) -> dict:
        with self._lock:
            for task in self.tasks.all():
                if task.state not in {
                    TaskState.COMPLETED, TaskState.NO_TARGET, TaskState.AMBIGUOUS_TARGET,
                    TaskState.UNREACHABLE, TaskState.COLLISION, TaskState.GRASP_FAILED,
                    TaskState.TIMEOUT, TaskState.CANCELLED, TaskState.SAFETY_STOP,
                }:
                    fail_task(task, TaskState.CANCELLED, "simulation reset")
            self.safety.reset()
            try:
                self.backend.reset()
            except Exception as exc:
                self._warnings.append(f"backend reset failed: {exc}")
            self.inventory.reset()
            self.last_perception = None
            self._frame_cache = None
            self.last_frame_at = None
            return {
                "ok": True,
                "backend": self.backend.status(),
                "safety": self.safety.status(),
                "inventory": self.inventory.summary(),
            }


def build_default_engine(**kwargs) -> RobotLabEngine:
    """Entry point used by the dashboard when no engine is injected."""

    return RobotLabEngine(**kwargs)


__all__ = [
    "LabMetrics",
    "RobotLabEngine",
    "TaskConflict",
    "ExecutionResult",
    "PerceptionUnavailable",
    "SafetyViolation",
    "build_default_engine",
]

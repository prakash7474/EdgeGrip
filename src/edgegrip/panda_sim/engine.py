"""Panda simulation orchestration.

One engine owns one physics client and all robot services. The engine is lazy:
importing it never starts PyBullet, and ``start()`` is the only path that
connects. Every public motion method validates through the safety controller
and serialises access with a re-entrant lock.
"""

from __future__ import annotations

import math
import threading
import time
from typing import Any

from .config import PandaSimConfig, load_config
from .errors import PandaSimError, SimulationUnavailable, TaskConflict
from .perception.mirage import PerceptionPipeline, build_detector
from .planning.cartesian import CartesianController, CartesianResult
from .planning.collision import CollisionChecker
from .planning.grasp import GraspPlanner
from .planning.ik import IKSolver
from .planning.motion_planner import MotionPlanner
from .robot.gripper import GripperController
from .robot.joints import JointController
from .robot.kinematics import Kinematics
from .robot.loader import PandaRobotConfig, load_panda
from .robot.workspace import Workspace
from .safety.controller import SafetyController
from .simulation.camera import CameraFrame, RGBDCamera
from .simulation.environment import Workcell, build_workcell
from .simulation.manager import SimulationManager
from .simulation.object_manager import ObjectManager, SimObject
from .tasks.manager import TaskManager
from .telemetry.state import EventLogger, Metrics, Timer, robot_telemetry


class PandaSimEngine:
    def __init__(self, config: PandaSimConfig | None = None) -> None:
        self.config = config or load_config()
        self.lock = threading.RLock()
        self.started = False
        self.motion_busy = False
        self.metrics = Metrics()
        self.events = EventLogger(self.config.event_log_path, memory_limit=self.config.max_telemetry_events)
        self.manager: SimulationManager | None = None
        self.workcell: Workcell | None = None
        self.robot: PandaRobotConfig | None = None
        self.joint_controller: JointController | None = None
        self.gripper: GripperController | None = None
        self.kinematics: Kinematics | None = None
        self.workspace: Workspace | None = None
        self.ik: IKSolver | None = None
        self.collision: CollisionChecker | None = None
        self.planner: MotionPlanner | None = None
        self.cartesian: CartesianController | None = None
        self.grasp_planner: GraspPlanner | None = None
        self.camera: RGBDCamera | None = None
        self.perception: PerceptionPipeline | None = None
        self.safety: SafetyController | None = None
        self.objects: ObjectManager | None = None
        self.tasks: TaskManager | None = None
        self.last_target: dict[str, Any] | None = None
        self.last_collision: dict[str, Any] | None = None
        self.last_perception: dict[str, Any] | None = None
        self._initial_objects: list[dict[str, Any]] = []
        self.started_at: float | None = None

    # ------------------------------------------------------------- lifecycle
    def start(self) -> dict[str, Any]:
        with self.lock:
            if self.started and self.manager is not None and self.manager.connected:
                return self.state()
            self.manager = SimulationManager(self.config)
            self.manager.connect()
            self.workcell = build_workcell(self.manager, self.config)
            self.robot = load_panda(self.manager, self.config)
            self.joint_controller = JointController(self.manager, self.robot, self.config)
            self.gripper = GripperController(self.manager, self.robot, self.config)
            self.kinematics = Kinematics(self.manager, self.robot)
            self.workspace = Workspace(self.config.workspace, self.config.table_top_z)
            self.ik = IKSolver(self.manager, self.robot, self.kinematics, self.config)
            self.collision = CollisionChecker(self.manager, self.robot, self.config)
            world_bodies = {
                "ground": self.workcell.ground_id,
                "table": self.workcell.table_id,
                "pedestal": self.workcell.pedestal_id,
                **self.workcell.obstacle_ids,
            }
            self.collision.register_world(world_bodies)
            self.planner = MotionPlanner(self.robot, self.collision, self.config)
            self.safety = SafetyController(self.manager, self.robot, self.workspace, self.config)
            self.cartesian = CartesianController(
                self.manager,
                self.kinematics,
                self.joint_controller,
                self.ik,
                self.planner,
                self.workspace,
                self.config,
                self.safety,
            )
            self.objects = ObjectManager(self.manager, self.config.table_top_z)
            self.camera = RGBDCamera(self.manager, self.config.camera)
            self.perception = PerceptionPipeline(self.camera, self.config, build_detector(self.config))
            self.grasp_planner = GraspPlanner(
                self.manager,
                self.kinematics,
                self.ik,
                self.collision,
                self.workspace,
                self.config,
            )
            self.tasks = TaskManager(self)
            self._move_to_initial_pose()
            self.started = True
            self.started_at = time.perf_counter()
            self.events.log(
                "simulation_started",
                f"Panda loaded with {len(self.robot.arm_joint_indices)} DOF",
                mode="GUI" if self.config.gui else "DIRECT",
            )
            self._respawn_initial_objects()
            return self.state()

    def _move_to_initial_pose(self) -> None:
        assert self.joint_controller is not None
        assert self.gripper is not None
        self.gripper.set_width(self.config.gripper.open_width_m, steps=1)
        result = self.joint_controller.move_to(
            self.config.home_joints, timeout_s=4.0, tolerance=0.03
        )
        if not result.ok:
            self.events.log("start_warning", f"home pose settled at {result.final_error:.3f} rad")
        self.manager.step(120)

    def stop(self) -> dict[str, Any]:
        with self.lock:
            if self.tasks is not None:
                self.tasks.cancel_all()
            if self.manager is not None:
                self.manager.close()
            self.started = False
            self.motion_busy = False
            self.events.log("simulation_stopped", "physics client disconnected")
            return self.state()

    def reset(self) -> dict[str, Any]:
        with self.lock:
            if self.tasks is not None:
                self.tasks.cancel_all()
            self.started = False
            if self.manager is not None:
                self.manager.disconnect()
            self.last_target = None
            self.last_collision = None
            self.last_perception = None
            state = self.start()
            self.events.log("simulation_reset", "deterministic reset complete")
            return state

    def ensure_started(self) -> None:
        if not self.started:
            self.start()

    # ------------------------------------------------------------- snapshots
    def telemetry(self) -> dict[str, Any]:
        self.ensure_started()
        with self.lock:
            return robot_telemetry(self)

    def state(self) -> dict[str, Any]:
        with self.lock:
            connected = bool(self.manager is not None and self.manager.connected)
            payload: dict[str, Any] = {
                "started": self.started,
                "simulation": self.manager.state() if self.manager else {"connected": False},
                "config": self.config.to_dict(),
                "robot": self.robot.to_dict() if self.robot else None,
                "workspace": self.workspace.state() if self.workspace else None,
                "safety": self.safety.state() if self.safety else {"estop": False},
                "perception": self.perception.status() if self.perception else None,
                "planner": {
                    "motion": self.planner.state() if self.planner else None,
                    "cartesian": self.cartesian.state() if self.cartesian else None,
                    "collision": self.collision.state() if self.collision else None,
                },
                "metrics": self.metrics.summary(),
                "events": self.events.tail(12),
                "objects": self.objects.state() if self.objects else [],
                "tasks": self.tasks.state() if self.tasks else {"tasks": []},
                "last_target": self.last_target,
                "last_collision": self.last_collision,
                "last_perception": self.last_perception,
                "motion_busy": self.motion_busy,
                "event_log": self.events.state(),
            }
            if connected and self.joint_controller and self.kinematics and self.gripper:
                payload["joints"] = [state.to_dict() for state in self.joint_controller.read()]
                pose = self.kinematics.get_end_effector_pose()
                base_pose = self.kinematics.get_end_effector_pose_base_frame()
                payload["end_effector"] = {
                    "world": pose.to_dict(),
                    "base_frame": base_pose.to_dict(),
                    "euler_deg": list(self.kinematics.state()["euler_deg"]),
                }
                payload["gripper"] = self.gripper.status()
            else:
                payload["joints"] = []
                payload["end_effector"] = None
                payload["gripper"] = None
            return payload

    def scene(self) -> dict[str, Any]:
        self.ensure_started()
        with self.lock:
            return {
                "objects": self.objects.state() if self.objects else [],
                "joints": self.kinematics.state() if self.kinematics else None,
                "gripper": self.gripper.status() if self.gripper else None,
                "table_top_z": self.config.table_top_z,
                "ground_truth": True,
                "evaluation_only": True,
            }

    # -------------------------------------------------------------- movement
    def _assert_can_move(self, task=None) -> None:
        self.safety.assert_ready()
        if task is None and self.tasks is not None and self.tasks.active_task() is not None:
            raise TaskConflict("a pick-and-place task currently owns the arm")

    def _abort_event(self, task=None):
        if task is not None:
            return task.cancel_event
        return self.safety.estop.cancel_event

    def move_cartesian(
        self,
        position,
        orientation=None,
        *,
        ignore_bodies=(),
        task=None,
    ) -> CartesianResult:
        with self.lock:
            self.ensure_started()
            self._assert_can_move(task)
            self.safety.begin_motion()
            started = time.perf_counter()
            try:
                result = self.cartesian.move_to_pose(
                    position,
                    orientation,
                    ignore_bodies=ignore_bodies,
                    abort_event=self._abort_event(task),
                )
            finally:
                self.safety.end_motion()
            self.metrics.record("cartesian_motion_ms", (time.perf_counter() - started) * 1000.0)
            self._record_motion(position, result)
            if result.status == "SAFETY":
                from .errors import SafetyViolation

                raise SafetyViolation(result.message, code=result.code or "SAFETY_VIOLATION")
            return result

    def move_joints(self, target, *, task=None) -> CartesianResult:
        with self.lock:
            self.ensure_started()
            self._assert_can_move(task)
            self.safety.begin_motion()
            try:
                result = self.cartesian.move_joints(
                    target, abort_event=self._abort_event(task)
                )
            finally:
                self.safety.end_motion()
            self._record_motion(target, result)
            if result.status == "SAFETY":
                from .errors import SafetyViolation

                raise SafetyViolation(result.message, code=result.code or "SAFETY_VIOLATION")
            return result

    def move_home(self, *, task=None) -> CartesianResult:
        with self.lock:
            self.ensure_started()
            self._assert_can_move(task)
            self.safety.begin_motion()
            try:
                result = self.cartesian.move_home(abort_event=self._abort_event(task))
            finally:
                self.safety.end_motion()
            self._record_motion(self.config.home_joints, result)
            return result

    def _record_motion(self, target, result: CartesianResult) -> None:
        self.last_target = {
            "target": list(target),
            "status": result.status,
            "message": result.message,
            "waypoints": result.waypoints,
        }
        if result.status in {"COLLISION", "UNREACHABLE"}:
            self.last_collision = {"status": result.status, "message": result.message}
        elif result.ok:
            self.last_collision = None
        self.events.log(
            "motion",
            f"{result.status} {result.message}".strip(),
            status=result.status,
            waypoints=result.waypoints,
        )

    # ---------------------------------------------------------------- gripper
    def gripper_open(self) -> dict[str, Any]:
        with self.lock:
            self.ensure_started()
            self.safety.assert_ready()
            width = self.gripper.open()
            self.events.log("gripper", "open", width_m=width)
            return self.gripper.status()

    def gripper_close(self, object_id: int | None = None) -> dict[str, Any]:
        with self.lock:
            self.ensure_started()
            self.safety.assert_ready()
            self.gripper.close(object_id=object_id)
            verification = (
                self.gripper.verify_grasp(object_id).to_dict()
                if object_id is not None
                else None
            )
            self.events.log("gripper", "closed", width_m=self.gripper.width_m())
            return {"state": self.gripper.status(), "verification": verification}

    def gripper_set_width(self, width_m: float) -> dict[str, Any]:
        with self.lock:
            self.ensure_started()
            self.safety.assert_ready()
            self.gripper.set_width(width_m)
            return self.gripper.status()

    # ---------------------------------------------------------------- objects
    def spawn_object(
        self,
        kind: str,
        *,
        position=None,
        yaw_deg: float = 0.0,
        size=None,
        mass: float = 0.10,
        color=None,
        friction: float = 1.8,
        name: str | None = None,
        remember: bool = True,
    ) -> SimObject:
        with self.lock:
            self.ensure_started()
            if position is None:
                raise PandaSimError("position is required")
            item = self.objects.spawn(
                kind,
                position=tuple(float(value) for value in position),
                yaw_deg=yaw_deg,
                dims=size,
                mass=mass,
                color=color or (0.85, 0.22, 0.18, 1.0),
                friction=friction,
                name=name,
            )
            if remember:
                self._initial_objects.append(
                    {
                        "kind": kind,
                        "position": list(item.position),
                        "yaw_deg": yaw_deg,
                        "dims": list(item.size),
                        "mass": mass,
                        "color": list(item.color),
                        "friction": friction,
                        "name": item.name,
                    }
                )
            self.events.log("object_spawned", item.name, position=list(item.position))
            return item

    def remove_object(self, name: str) -> bool:
        with self.lock:
            self.ensure_started()
            removed = self.objects.remove(name)
            self._initial_objects = [
                spec for spec in self._initial_objects if spec.get("name") != name
            ]
            if removed:
                self.events.log("object_removed", name)
            return removed

    def _respawn_initial_objects(self) -> None:
        if not self._initial_objects or self.objects is None:
            return
        specs = list(self._initial_objects)
        self.objects.clear()
        for spec in specs:
            self.objects.spawn(
                spec["kind"],
                position=tuple(spec["position"]),
                yaw_deg=spec["yaw_deg"],
                dims=tuple(spec["dims"]),
                mass=spec["mass"],
                color=tuple(spec["color"]),
                friction=spec["friction"],
                name=spec["name"],
            )

    # -------------------------------------------------------------- perception
    def capture(self) -> CameraFrame:
        with self.lock:
            self.ensure_started()
            with Timer(self.metrics, "camera_capture_ms"):
                return self.camera.capture_rgbd()

    def frame_jpeg(self) -> bytes:
        return self.capture().jpeg()

    def depth_metrics(self) -> dict[str, Any]:
        frame = self.capture()
        return frame.to_dict()

    def run_perception(self, instruction: str | None = None):
        with self.lock:
            self.ensure_started()
            with Timer(self.metrics, "perception_ms"):
                result = self.perception.observe(instruction)
            self.last_perception = {
                "backend": result.backend,
                "observations": [item.to_dict() for item in result.observations],
                "warnings": result.warnings,
                "selection_reason": result.selection_reason,
            }
            for observation in result.observations:
                self.events.log(
                    "perception",
                    f"{observation.label} valid={observation.valid}",
                    confidence=observation.confidence,
                    uncertainty_m=observation.uncertainty_m,
                )
            return result

    # ------------------------------------------------------------------ tasks
    def run_pick(self, instruction: str, place_position=None):
        with self.lock:
            self.ensure_started()
            self._assert_can_move()
            # Perception must succeed before a task is created, so an empty
            # scene returns a clear 422-style error rather than a failed task.
            perception = self.run_perception(instruction)
            if perception.selected is None:
                raise PandaSimError(
                    "no reliable target for this instruction: "
                    + (perception.selection_reason or "nothing detected")
                )
            record = self.tasks.start(instruction, place_position=place_position)
            self.events.log("pick_started", instruction, task_id=record.task_id)
            return record

    def wait_for_task(self, task_id: str, timeout: float | None = None) -> dict[str, Any]:
        limit = self.config.task_timeout_s if timeout is None else timeout
        deadline = time.perf_counter() + limit
        while True:
            record = self.tasks.get(task_id)
            if record is None:
                raise KeyError(task_id)
            if record.terminal:
                return record.to_dict()
            if time.perf_counter() > deadline:
                return record.to_dict()
            time.sleep(0.05)

    # ----------------------------------------------------------------- safety
    def pause(self) -> dict[str, Any]:
        with self.lock:
            self.ensure_started()
            paused = self.manager.set_paused(True)
            self.events.log("pause", "simulation paused")
            return {"paused": paused}

    def resume(self) -> dict[str, Any]:
        with self.lock:
            self.ensure_started()
            if self.safety.estop.latched:
                raise PandaSimError("clear the emergency stop before resuming")
            paused = self.manager.set_paused(False)
            self.events.log("resume", "simulation resumed")
            return {"paused": paused}

    def set_speed(self, speed: float) -> dict[str, Any]:
        with self.lock:
            self.ensure_started()
            return {"speed": self.manager.set_speed(speed)}

    def emergency_stop(self, reason: str = "operator emergency stop") -> dict[str, Any]:
        with self.lock:
            if self.tasks is not None:
                self.tasks.cancel_all()
            if self.safety is not None:
                self.safety.trigger_estop(reason)
            return self.safety.state() if self.safety else {"estop": True, "reason": reason}

    def clear_emergency_stop(self) -> dict[str, Any]:
        with self.lock:
            self.ensure_started()
            self.safety.clear_estop()
            return self.safety.state()

    def status(self) -> dict[str, Any]:
        return self.telemetry()

    def robot_details(self) -> dict[str, Any]:
        self.ensure_started()
        return {
            "robot": self.robot.to_dict(),
            "gripper": self.gripper.status(),
            "ik": self.ik.state(),
            "planner": self.planner.state(),
            "camera": self.camera.status(),
            "perception": self.perception.status(),
            "workspace": self.workspace.state(),
        }

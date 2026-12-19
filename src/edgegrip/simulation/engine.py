"""Top-level EdgeGrip Simulation V2 engine.

The engine owns the PyBullet world, the six-axis arm, the interchangeable
grippers and tool changer, sensors, workcell objects, controllers, planners,
safety and telemetry. Robot Lab and the dashboard use this engine through the
Robot Lab backend boundary.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

import numpy as np

from .config import (
    ARM_URDF,
    GRIPPER_URDFS,
    CameraConfig,
    SimulationConfig,
    load_robot_spec,
)
from .control.gripper_controller import GripperController
from .control.joint_controller import JointController
from .control.trajectory_controller import TrajectoryController
from .environment.objects import ObjectSpec
from .environment.workcell import Workcell
from .grippers.tool_changer import ToolChanger
from .physics.dynamics import JointDynamics, apply_link_dynamics
from .physics.world import PhysicsWorld
from .planning.collision_checker import CollisionChecker
from .planning.motion_planner import CartesianPlanner, RRTConnectPlanner
from .planning.trajectory import waypoint_trajectory
from .robot.kinematics import RobotKinematics, matrix_to_quaternion
from .robot.loader import load_arm_model
from .safety.emergency_stop import EmergencyStop
from .sensors.sensor_manager import SensorManager
from .tasks.place import PlacePose, plan_place
from .tasks.pick import PickPose, plan_pick
from .tasks.task_manager import TaskManager
from .telemetry.events import EventLog
from .telemetry.metrics import Metrics


@dataclass
class EngineStatus:
    started: bool
    backend: str = "pybullet"
    physics: bool = False


class SimulationEngine:
    def __init__(
        self,
        config: SimulationConfig | None = None,
        *,
        gui: bool | None = None,
    ) -> None:
        self.config = config or SimulationConfig(robot=load_robot_spec(), camera=CameraConfig())
        self.gui = self.config.physics.gui if gui is None else bool(gui)
        self.world = PhysicsWorld(
            config=type(self.config.physics)(
                time_step_s=self.config.physics.time_step_s,
                solver_iterations=self.config.physics.solver_iterations,
                gravity=self.config.physics.gravity,
                gui=self.gui,
            )
        )
        self.model = load_arm_model()
        self.kinematics = RobotKinematics(
            self.model,
            base_position=self.config.base_position,
            tool_length=self.config.tool_tip_offset_m,
        )
        self.workcell = Workcell(
            table_top_z=self.config.table_top_z,
            table_half_extents=self.config.table_half_extents,
            pedestal_center=self.config.pedestal_center,
            pedestal_half_extents=self.config.pedestal_half_extents,
            tray_center=self.config.tray_center,
            tray_half_extents=self.config.tray_half_extents,
        )
        self.sensors = SensorManager(self.config.camera)
        self.tool_changer = ToolChanger(self.kinematics, self.config.grippers, world=self.world)
        self.joint_controller = JointController(self.kinematics, world=self.world)
        self.gripper_controller = GripperController(self.tool_changer)
        self.safety = EmergencyStop()
        self.events = EventLog()
        self.metrics = Metrics()
        self.task_manager = TaskManager()
        obstacles = tuple(obstacle.to_box() for obstacle in self.workcell.obstacles)
        self.collision_checker = CollisionChecker(
            self.kinematics,
            table_top_z=self.config.table_top_z,
            obstacles=obstacles,
        )
        self.rrt_planner = RRTConnectPlanner(self.kinematics, self.collision_checker)
        self.cartesian_planner = CartesianPlanner(
            self.kinematics, self.collision_checker, rrt=self.rrt_planner
        )
        self.arm_body_id = -1
        self.arm_joint_indices: tuple[int, ...] = ()
        self.flange_link_index = -1
        self.urdf_objects: dict[str, dict] = {}
        self.started = False
        self._object_constraints: dict[str, int] = {}

    # ------------------------------------------------------------------ setup
    def start(self) -> "SimulationEngine":
        if self.started:
            return self
        started_at = time.perf_counter()
        try:
            self.world.config = type(self.config.physics)(
                time_step_s=self.config.physics.time_step_s,
                solver_iterations=self.config.physics.solver_iterations,
                gravity=self.config.physics.gravity,
                gui=self.gui,
            )
            self.world.connect()
        except Exception as exc:
            self.events.record("start_failed", str(exc))
            raise
        self.arm_body_id = self.world.load_urdf(
            ARM_URDF,
            base_position=self.config.base_position,
            fixed_base=True,
        )
        info = self.world.joint_info(self.arm_body_id)
        by_name = {item["name"]: item for item in info}
        missing = [name for name in self.kinematics.joint_names if name not in by_name]
        if missing:
            raise RuntimeError(f"arm URDF is missing joints: {missing}")
        self.arm_joint_indices = tuple(by_name[name]["index"] for name in self.kinematics.joint_names)
        flange = next((item for item in info if item["link_name"] == "tool_flange"), None)
        if flange is None:
            raise RuntimeError("arm URDF is missing the tool_flange link")
        self.flange_link_index = flange["index"]
        dynamics = [
            JointDynamics(
                damping=joint.damping,
                friction=joint.friction,
                max_force=float(joint.effort or 0.0),
                max_velocity=float(joint.velocity or 0.0),
            )
            for joint in self.model.chain
            if joint.joint_type == "revolute"
        ]
        apply_link_dynamics(self.world, self.arm_body_id, [by_name[n] for n in self.kinematics.joint_names], dynamics)
        self.joint_controller = JointController(
            self.kinematics,
            world=self.world,
            body_id=self.arm_body_id,
            joint_indices=self.arm_joint_indices,
        )
        self.workcell.build(self.world)
        self.tool_changer = ToolChanger(
            self.kinematics,
            self.config.grippers,
            world=self.world,
            arm_body_id=self.arm_body_id,
            flange_link_index=self.flange_link_index,
        )
        self.gripper_controller = GripperController(self.tool_changer)
        if self.config.default_tool:
            self.tool_changer.attach(self.config.default_tool)
        self.sensors = SensorManager(self.config.camera)
        if self.gui:
            self.world.p.resetDebugVisualizerCamera(
                1.55, 48, -28, [0.05, 0.0, self.config.table_top_z + 0.15],
                physicsClientId=self.world.client_id,
            )
        self.started = True
        self.events.record("started", self.config.robot.name)
        self.metrics.record("startup_ms", (time.perf_counter() - started_at) * 1000.0)
        return self

    def close(self) -> None:
        self.tool_changer.detach(reason="engine close")
        self.world.disconnect()
        self.started = False
        self.arm_body_id = -1
        self._object_constraints.clear()

    def reset(self) -> dict:
        self.close()
        self.workcell.objects.clear()
        self.urdf_objects.clear()
        self.safety.clear()
        self.events.record("reset", "simulation world rebuilt")
        self.start()
        return self.status()

    # ---------------------------------------------------------------- objects
    def add_object(self, spec: ObjectSpec):
        if not self.started:
            raise RuntimeError("start the simulation before adding objects")
        return self.workcell.add_object(self.world, spec)

    def add_urdf_object(
        self,
        name: str,
        urdf_path,
        *,
        position=(0.0, 0.0, 0.8),
        yaw: float = 0.0,
        mass: float = 0.35,
        friction: float = 1.2,
        label: str | None = None,
    ) -> int:
        if not self.started:
            raise RuntimeError("start the simulation before adding objects")
        orientation = self.world.p.getQuaternionFromEuler([0.0, 0.0, yaw])
        body = self.world.load_urdf(
            urdf_path,
            base_position=position,
            base_orientation=orientation,
            fixed_base=False,
        )
        self.world.change_dynamics(
            body,
            -1,
            mass=mass,
            lateralFriction=friction,
            spinningFriction=0.02,
            rollingFriction=0.02,
            restitution=0.0,
        )
        self.urdf_objects[name] = {
            "body_id": body,
            "label": label or name,
            "urdf": str(urdf_path),
            "attached": False,
        }
        return body

    def object_body_ids(self) -> list[int]:
        bodies = self.workcell.objects.body_ids()
        bodies.extend(item["body_id"] for item in self.urdf_objects.values())
        return bodies

    def object_position(self, name: str) -> tuple[float, float, float] | None:
        obj = self.workcell.objects.get(name)
        if obj is not None:
            return self.workcell.objects.current_pose(self.world, obj)
        entry = self.urdf_objects.get(name)
        if entry is not None:
            position, _ = self.world.body_pose(entry["body_id"])
            return tuple(float(v) for v in position)
        return None

    def object_height_near(self, x: float, y: float, tolerance_m: float = 0.06) -> float | None:
        best = None
        best_distance = tolerance_m
        for name in list(self.workcell.objects.objects) + list(self.urdf_objects):
            position = self.object_position(name)
            if position is None:
                continue
            distance = math.hypot(position[0] - x, position[1] - y)
            if distance <= best_distance:
                best_distance = distance
                best = float(position[2])
        return best

    # --------------------------------------------------------------- commands
    def command_joints(self, joints) -> dict:
        self._require_started()
        target = self.joint_controller.command(joints)
        self.events.record("joints_commanded", str([round(v, 4) for v in target]))
        return {"ok": True, "joints": list(target)}

    def joint_states(self) -> list[dict]:
        return [state.to_dict() for state in self.joint_controller.feedback()]

    def joint_positions(self) -> tuple[float, ...]:
        return self.joint_controller.joint_positions()

    def end_effector_pose(self) -> dict:
        return self.joint_controller.end_effector()

    def step(self, steps: int = 1) -> dict:
        if not self.started:
            return {"ok": False, "detail": "simulation is not started"}
        self.world.step(steps)
        self.tool_changer.synchronize()
        return {"ok": True, "steps": int(steps)}

    def select_tool(self, tool_name: str) -> dict:
        self._require_started()
        result = self.tool_changer.attach(tool_name, joints=self.joint_positions())
        collisions = self.tool_changer.check_attachment_collision(
            self.workcell.environment_bodies()
        )
        result["collision_warnings"] = collisions
        self.events.record("tool_attached", tool_name)
        return result

    def detach_tool(self, reason: str = "operator detach") -> dict:
        result = self.tool_changer.detach(reason=reason)
        self.events.record("tool_detached", reason)
        return result

    def gripper_open(self) -> dict:
        return self.gripper_controller.open()

    def gripper_close(self) -> dict:
        return self.gripper_controller.close()

    def gripper_command(self, opening_m: float, *, steps: int = 20) -> dict:
        result = self.gripper_controller.set_opening(opening_m)
        if self.started:
            self.world.step(steps)
            self.tool_changer.synchronize()
            self.tool_changer.update_contacts(self.object_body_ids())
            result = self.tool_changer.status()
        return result

    # ---------------------------------------------------------------- sensors
    def capture_rgb(self) -> dict:
        self._require_started()
        return self.sensors.capture_rgb(self.world)

    def capture_rgbd(self) -> dict:
        self._require_started()
        return self.sensors.capture_rgbd(self.world)

    def detect_objects(self) -> list[dict]:
        """Project known workcell objects through the RGB camera.

        This is simulator perception for integration tests; it is separate
        from the RGB-only Robot Lab inventory path.
        """

        camera = self.sensors.rgb_camera
        detections: list[dict] = []
        entries: list[tuple[str, str, tuple[float, float, float], float, float]] = []
        for obj in self.workcell.objects.objects.values():
            position = self.workcell.objects.current_pose(self.world, obj)
            entries.append(
                (obj.spec.name, obj.spec.name, position, 2 * obj.spec.half_x, 2 * obj.spec.half_z)
            )
        for name, entry in self.urdf_objects.items():
            position = self.object_position(name)
            if position is not None:
                entries.append((name, entry["label"], position, 0.08, 0.08))
        for name, label, position, size_x, size_z in entries:
            projected = camera.project(position)
            if projected is None:
                continue
            u, v, depth = projected
            half_w = max(4, int(round(camera.focal_px * size_x / max(depth, 0.05) / 2)))
            half_h = max(4, int(round(camera.focal_px * size_z / max(depth, 0.05) / 2)))
            x1 = max(0, int(round(u)) - half_w)
            y1 = max(0, int(round(v)) - half_h)
            x2 = min(camera.config.width - 1, int(round(u)) + half_w)
            y2 = min(camera.config.height - 1, int(round(v)) + half_h)
            if x2 <= x1 or y2 <= y1:
                continue
            detections.append(
                {
                    "object_id": name,
                    "label": label,
                    "confidence": 0.95,
                    "bounding_box": {"x1": x1, "y1": y1, "x2": x2, "y2": y2},
                    "table_position": {
                        "x": round(position[0], 4),
                        "y": round(position[1], 4),
                        "z": round(position[2], 4),
                    },
                    "source": "simulator_rgb",
                }
            )
        return detections

    # ------------------------------------------------------------------ tasks
    def _execute_joint_goals(self, goals: list[tuple[float, ...]], labels: list[str]) -> list[dict]:
        results: list[dict] = []
        current = self.joint_positions()
        for goal, label in zip(goals, labels):
            trajectory = waypoint_trajectory(
                [(current, None), (goal, None)],
                velocity_limits=self.kinematics.velocity_limits,
                samples_per_segment=12,
            )
            controller = TrajectoryController(
                self.joint_controller,
                trajectory,
                self.safety,
                self.world,
                substeps_per_sample=2,
                tolerance_rad=0.08,
            )
            execution = controller.execute()
            results.append({"label": label, **execution.to_dict()})
            if execution.status != "COMPLETED":
                break
            current = tuple(float(v) for v in goal)
        return results

    def _attach_object(self, body_id: int) -> int | None:
        gripper = self.tool_changer.gripper
        if gripper is None or gripper.state.body_id < 0:
            return None
        p = self.world.p
        g_pos, g_orn = self.world.body_pose(gripper.state.body_id)
        o_pos, o_orn = self.world.body_pose(body_id)
        inv_g_pos, inv_g_orn = p.invertTransform(g_pos, g_orn)
        rel_pos, rel_orn = p.multiplyTransforms(inv_g_pos, inv_g_orn, o_pos, o_orn)
        constraint = p.createConstraint(
            gripper.state.body_id,
            -1,
            body_id,
            -1,
            p.JOINT_FIXED,
            [0, 0, 0],
            rel_pos,
            [0, 0, 0],
            [0, 0, 0],
            rel_orn,
            physicsClientId=self.world.client_id,
        )
        self._object_constraints[str(body_id)] = constraint
        return constraint

    def _release_object(self, body_id: int) -> None:
        constraint = self._object_constraints.pop(str(body_id), None)
        if constraint is not None and constraint >= 0:
            self.world.remove_constraint(constraint)

    def pick_and_place(
        self,
        object_name: str,
        place_xy: tuple[float, float],
        *,
        yaw: float = 0.0,
        tool_name: str | None = None,
    ) -> dict:
        self._require_started()
        task = self.task_manager.create("pick_and_place", f"{object_name} -> {place_xy}")
        obj = self.workcell.objects.get(object_name)
        body_id = obj.body_id if obj is not None else self.urdf_objects.get(object_name, {}).get("body_id", -1)
        if body_id < 0:
            self.task_manager.update(task, "FAILED", f"object {object_name!r} not found")
            raise KeyError(f"object {object_name!r} not found")
        if tool_name is not None and tool_name != self.tool_changer.tool_name:
            self.select_tool(tool_name)
        pick_position = self.object_position(object_name)
        assert pick_position is not None
        pick_x, pick_y, pick_z = pick_position
        place_z = self.config.table_top_z + 0.045
        phases: list[dict] = []
        try:
            self.safety.check()
            pick_plan = plan_pick(
                self.cartesian_planner,
                self.joint_positions(),
                PickPose(pick_x, pick_y, pick_z, yaw=yaw),
            )
            if not pick_plan.ok:
                self.task_manager.update(task, "PLAN_FAILED", "; ".join(pick_plan.reasons))
                return {"task_id": task.task_id, "status": "PLAN_FAILED", "reasons": pick_plan.reasons}
            phases.extend(
                self._execute_joint_goals(pick_plan.waypoints, ["pre_pick", "pick"])
            )
            self.gripper_controller.set_opening(0.015)
            self.world.step(60)
            self.tool_changer.synchronize()
            contacts = self.tool_changer.update_contacts([body_id])
            grasp_valid = bool(self.tool_changer.gripper and self.tool_changer.gripper.state.grasp_valid)
            if not grasp_valid:
                self.task_manager.update(task, "GRASP_FAILED", f"gripper contacts: {contacts}")
                return {
                    "task_id": task.task_id,
                    "status": "GRASP_FAILED",
                    "phases": phases,
                    "contacts": contacts,
                    "reasons": ["no validated physical finger contact"],
                }
            self._attach_object(body_id)
            if obj is not None:
                obj.attached = True
            lift_goals = [pick_plan.waypoints[2]]
            phases.extend(self._execute_joint_goals(lift_goals, ["lift"]))
            lifted = self.object_position(object_name)
            lift_verified = lifted is not None and lifted[2] - pick_z >= 0.04
            if not lift_verified:
                self._release_object(body_id)
                self.task_manager.update(task, "LIFT_FAILED", "object did not rise after lift")
                return {
                    "task_id": task.task_id,
                    "status": "LIFT_FAILED",
                    "phases": phases,
                    "contacts": contacts,
                    "lift_verified": False,
                }
            place_pose = PlacePose(place_xy[0], place_xy[1], place_z, yaw=yaw)
            place_plan = plan_place(
                self.cartesian_planner, self.joint_positions(), place_pose
            )
            if not place_plan.ok:
                self._release_object(body_id)
                self.task_manager.update(task, "PLACE_PLAN_FAILED", "; ".join(place_plan.reasons))
                return {
                    "task_id": task.task_id,
                    "status": "PLACE_PLAN_FAILED",
                    "phases": phases,
                    "reasons": place_plan.reasons,
                }
            phases.extend(
                self._execute_joint_goals(place_plan.waypoints[:2], ["pre_place", "place"])
            )
            self.gripper_controller.open()
            self.world.step(40)
            self._release_object(body_id)
            if obj is not None:
                obj.attached = False
            phases.extend(self._execute_joint_goals([place_plan.waypoints[2]], ["retreat"]))
            final = self.object_position(object_name)
            placed = final is not None and math.hypot(final[0] - place_xy[0], final[1] - place_xy[1]) <= 0.06
            status = "COMPLETED" if placed else "PLACE_FAILED"
            result = {
                "task_id": task.task_id,
                "status": status,
                "phases": phases,
                "contacts": contacts,
                "lift_verified": lift_verified,
                "placed": placed,
                "pick_position": pick_position,
                "final_position": final,
            }
            self.task_manager.update(task, status, result=result)
            self.events.record("pick_and_place", f"{status}: {object_name}")
            self.metrics.increment(f"pick_and_place_{status.lower()}")
            return result
        except Exception as exc:
            self._release_object(body_id)
            self.task_manager.update(task, "ERROR", str(exc))
            self.events.record("task_error", str(exc))
            raise

    # ----------------------------------------------------------------- status
    def _require_started(self) -> None:
        if not self.started:
            raise RuntimeError("simulation is not started")

    def status(self) -> dict:
        joints = self.joint_positions() if self.started else (0.0,) * 6
        return {
            "started": self.started,
            "backend": "pybullet",
            "physics": self.started,
            "connected": self.world.connected,
            "robot": self.config.robot.to_dict(),
            "joints": [state.to_dict() for state in self.joint_controller.feedback()] if self.started else [],
            "joint_positions": [round(float(v), 5) for v in joints],
            "end_effector": self.joint_controller.end_effector() if self.started else None,
            "tool": self.tool_changer.status(),
            "safety": self.safety.status(),
            "objects": self.workcell.objects.to_list(self.world if self.started else None),
            "urdf_objects": [
                {
                    "name": name,
                    "label": entry["label"],
                    "body_id": entry["body_id"],
                    "attached": entry["attached"],
                }
                for name, entry in self.urdf_objects.items()
            ],
            "sensors": self.sensors.rgb_camera.calibration_dict(),
            "telemetry": {
                "events": self.events.recent(20),
                "metrics": self.metrics.summary(),
            },
            "tasks": self.task_manager.recent(10),
        }

    def __enter__(self) -> "SimulationEngine":
        return self.start()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

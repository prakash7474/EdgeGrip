"""Parallel-jaw gripper control using the Panda's real prismatic finger joints.

The finger joints travel 0..0.04 m each and are mounted on opposite sides of the
hand, so the opening width is ``finger1 + finger2`` (0..0.08 m). Grasps are
verified from actual contact points and object motion; no fixed constraint is
created unless the caller explicitly enables the demonstration-only path.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from ..config import PandaSimConfig
from ..errors import SafetyViolation
from .loader import PandaRobotConfig


@dataclass
class GraspVerification:
    grasped: bool
    left_contacts: int
    right_contacts: int
    width_m: float
    closing_blocked: bool
    reason: str

    def to_dict(self) -> dict[str, object]:
        return {
            "grasped": self.grasped,
            "left_contacts": self.left_contacts,
            "right_contacts": self.right_contacts,
            "width_m": round(self.width_m, 5),
            "closing_blocked": self.closing_blocked,
            "reason": self.reason,
        }


class GripperController:
    """Open/close/set-width with contact-based grasp detection."""

    def __init__(self, manager, robot: PandaRobotConfig, config: PandaSimConfig) -> None:
        self.manager = manager
        self.robot = robot
        self.config = config
        self._lock = threading.RLock()
        self._constraints: list[int] = []

    @property
    def p(self):
        return self.manager.p

    @property
    def cid(self) -> int:
        return self.manager.client_id

    # --------------------------------------------------------------- reading
    def finger_positions(self) -> list[float]:
        return [
            float(self.p.getJointState(self.robot.body_id, index, physicsClientId=self.cid)[0])
            for index in self.robot.finger_joint_indices
        ]

    def width_m(self) -> float:
        return float(sum(self.finger_positions()))

    def is_open(self, tolerance: float = 0.003) -> bool:
        return self.width_m() >= self.config.gripper.max_width_m - tolerance

    # -------------------------------------------------------------- commands
    def _command(self, width: float, force: float) -> float:
        width = max(0.0, min(self.config.gripper.max_width_m, float(width)))
        per_finger = width / 2.0
        p, cid = self.p, self.cid
        for index in self.robot.finger_joint_indices:
            p.setJointMotorControl2(
                self.robot.body_id,
                index,
                p.POSITION_CONTROL,
                targetPosition=per_finger,
                force=force,
                maxVelocity=self.config.gripper.max_velocity_m_s,
                physicsClientId=cid,
            )
        return width

    def open(self, steps: int | None = None) -> float:
        with self._lock:
            width = self._command(self.config.gripper.open_width_m, 25.0)
            self.manager.step(steps if steps is not None else 180)
            return width

    def set_width(self, width_m: float, steps: int = 180) -> float:
        if not 0.0 <= width_m <= self.config.gripper.max_width_m + 1e-9:
            raise SafetyViolation(
                f"gripper width {width_m:.4f} outside [0, {self.config.gripper.max_width_m}]",
                code="GRIPPER_WIDTH",
            )
        with self._lock:
            width = self._command(width_m, self.config.gripper.grasp_force_n)
            self.manager.step(steps)
            return width

    def close(
        self,
        object_id: int | None = None,
        *,
        force: float | None = None,
        timeout_s: float = 2.0,
        abort_event: threading.Event | None = None,
    ) -> float:
        """Close until the fingers stall or the timeout expires."""

        force = self.config.gripper.grasp_force_n if force is None else force
        start = time.perf_counter()
        last = self.width_m()
        stable = 0
        with self._lock:
            self._command(0.0, force)
            max_steps = max(1, int(timeout_s / self.config.time_step))
            for _ in range(max_steps):
                if abort_event is not None and abort_event.is_set():
                    break
                self.manager.step(1)
                current = self.width_m()
                if abs(current - last) < self.config.gripper.stall_delta_m:
                    stable += 1
                else:
                    stable = 0
                last = current
                if stable >= int(0.15 / self.config.time_step):
                    break
                if time.perf_counter() - start > timeout_s * 2.0:
                    break
        return self.width_m()

    # --------------------------------------------------------------- contacts
    def contact_points(self, object_id: int) -> list[dict[str, object]]:
        p, cid = self.p, self.cid
        points: list[dict[str, object]] = []
        for side, link in zip(("left", "right"), self.robot.finger_link_indices):
            for contact in p.getContactPoints(
                bodyA=self.robot.body_id,
                bodyB=object_id,
                linkIndexA=link,
                physicsClientId=cid,
            ):
                points.append(
                    {
                        "finger": side,
                        "link_index": link,
                        "position_on_object": [round(float(value), 5) for value in contact[6]],
                        "normal_force": round(abs(float(contact[9])), 4),
                        "lateral_friction": round(float(contact[10]), 4),
                    }
                )
        return points

    def contacts(self, object_id: int) -> int:
        return len(self.contact_points(object_id))

    def verify_grasp(self, object_id: int, *, expected_width: float | None = None) -> GraspVerification:
        """Contact-based grasp check, not an attachment check."""

        points = self.contact_points(object_id)
        left = sum(1 for point in points if point["finger"] == "left")
        right = sum(1 for point in points if point["finger"] == "right")
        width = self.width_m()
        blocked = width < self.config.gripper.max_width_m - 0.004
        grasped = left > 0 and right > 0 and blocked
        reason = "both fingers in contact and closing blocked by the object"
        if not grasped:
            if left == 0 or right == 0:
                reason = f"missing contact (left={left}, right={right})"
            elif not blocked:
                reason = "fingers closed without resistance"
        if expected_width is not None and grasped:
            if abs(width - expected_width) > 0.012:
                grasped = False
                reason = (
                    f"contact but opening {width * 1000:.1f} mm differs from "
                    f"expected {expected_width * 1000:.1f} mm"
                )
        return GraspVerification(
            grasped=grasped,
            left_contacts=left,
            right_contacts=right,
            width_m=width,
            closing_blocked=blocked,
            reason=reason,
        )

    # ---------------------------------------------- explicit demo-only attach
    def attach_constraint(self, object_id: int) -> int:
        """Demonstration-only attachment. Disabled unless explicitly configured."""

        if not self.config.gripper.allow_constraint_demo:
            raise SafetyViolation(
                "fixed-constraint attachment is disabled; it is not a physical grasp",
                code="CONSTRAINT_DEMO_DISABLED",
            )
        constraint = self.p.createConstraint(
            parentBodyUniqueId=self.robot.body_id,
            parentLinkIndex=self.robot.ee_link_index,
            childBodyUniqueId=object_id,
            childLinkIndex=-1,
            jointType=self.p.JOINT_FIXED,
            jointAxis=[0, 0, 0],
            parentFramePosition=[0, 0, 0.02],
            childFramePosition=[0, 0, 0],
            physicsClientId=self.cid,
        )
        self._constraints.append(constraint)
        return constraint

    def remove_constraints(self) -> None:
        for constraint in self._constraints:
            try:
                self.p.removeConstraint(constraint, physicsClientId=self.cid)
            except Exception:
                pass
        self._constraints.clear()

    def status(self) -> dict[str, object]:
        verification_width = self.width_m()
        return {
            "type": "parallel_jaw",
            "width_m": round(verification_width, 5),
            "finger_positions_m": [round(value, 5) for value in self.finger_positions()],
            "max_width_m": self.config.gripper.max_width_m,
            "force_n": self.config.gripper.grasp_force_n,
        }

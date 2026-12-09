"""Independent safety controller.

Every motion command is validated here before it reaches the joint controller:
emergency-stop latch, joint limits, workspace envelope, finite values and
orientation validity. Perception output and UI requests go through exactly the
same checks; there is no bypass path.
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

from ..config import PandaSimConfig
from ..errors import SafetyViolation
from ..robot.loader import PandaRobotConfig
from ..robot.workspace import Workspace
from .emergency_stop import EmergencyStop
from .validation import finite_vector, joint_limit_reasons, quaternion_reasons


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


@dataclass
class SafetyEvent:
    kind: str
    detail: str
    timestamp: str = field(default_factory=_now)

    def to_dict(self) -> dict[str, object]:
        return {"kind": self.kind, "detail": self.detail, "timestamp": self.timestamp}


class SafetyController:
    def __init__(
        self,
        manager,
        robot: PandaRobotConfig,
        workspace: Workspace,
        config: PandaSimConfig,
    ) -> None:
        self.manager = manager
        self.robot = robot
        self.workspace = workspace
        self.config = config
        self.estop = EmergencyStop()
        self._events: list[SafetyEvent] = []
        self._max_events = config.max_telemetry_events
        self._lock = threading.RLock()
        self.commands_validated = 0
        self.commands_rejected = 0
        self.motion_started_at: float | None = None

    # ---------------------------------------------------------------- events
    def _record(self, kind: str, detail: str) -> None:
        with self._lock:
            self._events.append(SafetyEvent(kind, detail))
            if len(self._events) > self._max_events:
                del self._events[0 : len(self._events) - self._max_events]

    def _reject(self, reason: str, code: str) -> None:
        self.commands_rejected += 1
        self._record("rejected", f"{code}: {reason}")
        raise SafetyViolation(reason, code=code)

    # ------------------------------------------------------------ validation
    def validate_joint_target(self, targets) -> list[float]:
        self.commands_validated += 1
        if self.estop.latched:
            self._reject(
                f"emergency stop is latched: {self.estop.reason}", "ESTOP"
            )
        values = [float(value) for value in targets]
        reasons = finite_vector(values, 7, "joint target")
        if not reasons:
            reasons = joint_limit_reasons(
                values,
                [self.robot.joints[index] for index in self.robot.arm_joint_indices],
            )
        if reasons:
            self._reject("; ".join(reasons), "JOINT_LIMIT")
        return values

    def validate_cartesian_target(self, position, orientation=None) -> None:
        self.commands_validated += 1
        if self.estop.latched:
            self._reject(
                f"emergency stop is latched: {self.estop.reason}", "ESTOP"
            )
        values = [float(value) for value in position]
        reasons = finite_vector(values, 3, "cartesian target")
        if not reasons:
            reasons = self.workspace.validate_point(values)
        if orientation is not None:
            reasons.extend(quaternion_reasons(orientation))
        if reasons:
            self._reject("; ".join(reasons), "WORKSPACE")

    def validate_motion_envelope(
        self, joint_delta: float, cartesian_distance: float
    ) -> None:
        if joint_delta > math.pi * 3:
            self._reject("joint motion exceeds the safety envelope", "MOTION_RANGE")
        if cartesian_distance > 2.0:
            self._reject("cartesian motion exceeds the safety envelope", "MOTION_RANGE")

    def begin_motion(self) -> None:
        self.motion_started_at = time.perf_counter()

    def check_motion_timeout(self, timeout_s: float | None = None) -> None:
        if self.motion_started_at is None:
            return
        limit = self.config.motion_timeout_s if timeout_s is None else timeout_s
        if time.perf_counter() - self.motion_started_at > limit:
            self._record("timeout", f"motion exceeded {limit:.1f}s")
            self._reject(
                f"motion exceeded the {limit:.1f}s safety timeout", "MOTION_TIMEOUT"
            )

    def end_motion(self) -> None:
        self.motion_started_at = None

    # ---------------------------------------------------------------- estop
    def trigger_estop(self, reason: str = "operator emergency stop") -> None:
        self.estop.trigger(reason)
        self.manager.set_paused(True)
        self._record("estop", reason)

    def clear_estop(self) -> None:
        self.estop.clear()
        self.manager.set_paused(False)
        self._record("estop_cleared", "operator cleared the latch")

    def assert_ready(self) -> None:
        if self.estop.latched:
            self._reject(
                f"emergency stop is latched: {self.estop.reason}", "ESTOP"
            )
        if not self.manager.connected:
            self._reject("simulation is not connected", "DISCONNECTED")

    # ----------------------------------------------------------------- state
    def state(self) -> dict[str, object]:
        return {
            "estop": self.estop.latched,
            "estop_reason": self.estop.reason,
            "estop_triggered_at": self.estop.triggered_at,
            "paused": self.manager.paused,
            "commands_validated": self.commands_validated,
            "commands_rejected": self.commands_rejected,
            "events": [event.to_dict() for event in self._events[-20:]],
        }

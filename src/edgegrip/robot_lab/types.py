"""Typed data used by the EdgeGrip Robot Lab.

The engine is deliberately independent of PyBullet and of the dashboard so the
decision, grasp and safety logic can be unit-tested without a physics engine.
Every value here is plain Python; :func:`to_jsonable` converts enums and
dataclasses into JSON-friendly structures for the API.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Iterable


def utc_now() -> str:
    """ISO-8601 UTC timestamp with a trailing ``Z``."""

    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def to_jsonable(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value):
        return {key: to_jsonable(item) for key, item in asdict(value).items()}
    if isinstance(value, dict):
        return {str(key): to_jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_jsonable(item) for item in value]
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    return value


class LifecycleState(str, Enum):
    DETECTED = "detected"
    TRACKED = "tracked"
    AVAILABLE = "available"
    SELECTED = "selected"
    RESERVED = "reserved"
    GRASPED = "grasped"
    RELEASED = "released"
    LOST = "lost"


class AutonomyMode(str, Enum):
    OBSERVE_ONLY = "OBSERVE_ONLY"
    PLAN_ONLY = "PLAN_ONLY"
    ASSISTED = "ASSISTED"
    AUTO_SIMULATION = "AUTO_SIMULATION"


class TaskState(str, Enum):
    IDLE = "IDLE"
    OBSERVING = "OBSERVING"
    DETECTING = "DETECTING"
    OBJECT_SELECTED = "OBJECT_SELECTED"
    PLANNING = "PLANNING"
    VALIDATING = "VALIDATING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    EXECUTING = "EXECUTING"
    VERIFYING = "VERIFYING"
    COMPLETED = "COMPLETED"
    NO_TARGET = "NO_TARGET"
    AMBIGUOUS_TARGET = "AMBIGUOUS_TARGET"
    UNREACHABLE = "UNREACHABLE"
    COLLISION = "COLLISION"
    GRASP_FAILED = "GRASP_FAILED"
    TIMEOUT = "TIMEOUT"
    CANCELLED = "CANCELLED"
    SAFETY_STOP = "SAFETY_STOP"


class PerceptionSource(str, Enum):
    MOCK = "mock"
    GROUNDING_DINO = "grounding_dino"
    SIMULATOR = "simulator_rgb"
    NONE = "none"


class BackendKind(str, Enum):
    MOCK = "mock"
    PYBULLET = "pybullet"


@dataclass(frozen=True)
class BoundingBox:
    """Pixel-space box, inclusive of the top-left pixel."""

    x1: int
    y1: int
    x2: int
    y2: int

    def __post_init__(self) -> None:
        if min(self.x1, self.y1) < 0:
            raise ValueError("bounding box coordinates must be non-negative")
        if self.x2 <= self.x1 or self.y2 <= self.y1:
            raise ValueError("bounding box must have positive area")

    @property
    def width(self) -> int:
        return self.x2 - self.x1

    @property
    def height(self) -> int:
        return self.y2 - self.y1

    @property
    def center(self) -> tuple[float, float]:
        return (self.x1 + self.x2) / 2.0, (self.y1 + self.y2) / 2.0

    @property
    def area(self) -> int:
        return self.width * self.height

    def iou(self, other: "BoundingBox") -> float:
        left = max(self.x1, other.x1)
        top = max(self.y1, other.y1)
        right = min(self.x2, other.x2)
        bottom = min(self.y2, other.y2)
        if right <= left or bottom <= top:
            return 0.0
        intersection = (right - left) * (bottom - top)
        union = self.area + other.area - intersection
        return intersection / union if union else 0.0

    def to_dict(self) -> dict[str, int]:
        return {"x1": self.x1, "y1": self.y1, "x2": self.x2, "y2": self.y2}


@dataclass
class Detection2D:
    """One perception result after validation, before tracking."""

    object_id: str
    label: str
    confidence: float
    box: BoundingBox
    source: PerceptionSource = PerceptionSource.MOCK
    timestamp: str = field(default_factory=utc_now)
    track_id: str | None = None

    @property
    def pixel_center(self) -> dict[str, float]:
        x, y = self.box.center
        return {"x": round(x, 2), "y": round(y, 2)}

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "object_id": self.object_id,
            "track_id": self.track_id,
            "label": self.label,
            "confidence": round(self.confidence, 4),
            "bounding_box": self.box.to_dict(),
            "pixel_center": self.pixel_center,
            "source": self.source.value,
            "timestamp": self.timestamp,
        }
        return payload


@dataclass
class InventoryObject:
    """A scene object with a stable identity and lifecycle state."""

    track_id: str
    object_id: str
    label: str
    confidence: float
    box: BoundingBox
    location: dict[str, float]
    confidence_threshold: float
    reachable: bool = False
    state: LifecycleState = LifecycleState.DETECTED
    source: PerceptionSource = PerceptionSource.MOCK
    first_seen: str = field(default_factory=utc_now)
    last_seen: str = field(default_factory=utc_now)
    age_frames: int = 0
    missing_frames: int = 0
    rejection_reason: str | None = None

    @property
    def is_available(self) -> bool:
        return self.state in {
            LifecycleState.DETECTED,
            LifecycleState.TRACKED,
            LifecycleState.AVAILABLE,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "track_id": self.track_id,
            "object_id": self.object_id,
            "label": self.label,
            "confidence": round(self.confidence, 4),
            "confidence_threshold": self.confidence_threshold,
            "bounding_box": self.box.to_dict(),
            "location": {
                "x": round(self.location["x"], 4),
                "y": round(self.location["y"], 4),
            },
            "reachable": self.reachable,
            "status": self.state.value,
            "rejection_reason": self.rejection_reason,
            "source": self.source.value,
            "first_seen": self.first_seen,
            "last_seen": self.last_seen,
            "missing_frames": self.missing_frames,
        }


@dataclass(frozen=True)
class ObjectGeometry:
    """Planar estimate of a detected object, in table metres."""

    center_x: float
    center_y: float
    length_m: float
    width_m: float
    yaw_rad: float
    height_m: float
    grasp_width_m: float = 0.0
    source: str = "bounding_box"

    @property
    def major_axis(self) -> tuple[float, float]:
        return math.cos(self.yaw_rad), math.sin(self.yaw_rad)

    def point_at(self, offset_m: float) -> tuple[float, float]:
        ax, ay = self.major_axis
        return self.center_x + ax * offset_m, self.center_y + ay * offset_m

    def to_dict(self) -> dict[str, Any]:
        return {
            "center": {"x": round(self.center_x, 4), "y": round(self.center_y, 4)},
            "length_m": round(self.length_m, 4),
            "width_m": round(self.width_m, 4),
            "grasp_width_m": round(self.grasp_width_m or self.width_m, 4),
            "yaw_deg": round(math.degrees(self.yaw_rad), 2),
            "height_m": round(self.height_m, 4),
            "source": self.source,
        }


@dataclass
class GraspCandidate:
    candidate_id: str
    grasp_x: float
    grasp_y: float
    grasp_z: float
    yaw_rad: float
    opening_m: float
    preshape: str
    quality: float = 0.0
    valid: bool = False
    rejection_reasons: list[str] = field(default_factory=list)
    approach_z: float = 0.0
    lift_z: float = 0.0
    joint_solution: tuple[float, ...] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "grasp_position": {
                "x": round(self.grasp_x, 4),
                "y": round(self.grasp_y, 4),
                "z": round(self.grasp_z, 4),
            },
            "orientation": {"yaw_deg": round(math.degrees(self.yaw_rad), 2)},
            "opening_m": round(self.opening_m, 4),
            "preshape": self.preshape,
            "quality": round(self.quality, 4),
            "valid": self.valid,
            "rejection_reasons": list(self.rejection_reasons),
            "approach_position": {
                "x": round(self.grasp_x, 4),
                "y": round(self.grasp_y, 4),
                "z": round(self.approach_z, 4),
            },
            "lift_position": {
                "x": round(self.grasp_x, 4),
                "y": round(self.grasp_y, 4),
                "z": round(self.lift_z, 4),
            },
            "joint_solution": list(self.joint_solution) if self.joint_solution else None,
        }


@dataclass
class GraspPlan:
    track_id: str
    label: str
    geometry: ObjectGeometry | None
    candidates: list[GraspCandidate] = field(default_factory=list)
    selected: GraspCandidate | None = None
    status: str = "NO_VALID_GRASP"
    reasons: list[str] = field(default_factory=list)
    planning_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "track_id": self.track_id,
            "label": self.label,
            "status": self.status,
            "reasons": list(self.reasons),
            "geometry": self.geometry.to_dict() if self.geometry else None,
            "selected": self.selected.to_dict() if self.selected else None,
            "candidates": [candidate.to_dict() for candidate in self.candidates],
            "planning_ms": round(self.planning_ms, 3),
        }


@dataclass(frozen=True)
class Waypoint:
    label: str
    joints: tuple[float, ...]
    fingers: float | None = None
    steps: int = 1


@dataclass
class MotionPlan:
    task_id: str
    waypoints: list[Waypoint] = field(default_factory=list)
    status: str = "UNPLANNED"
    reasons: list[str] = field(default_factory=list)
    collision_checks: int = 0
    ik_ms: float = 0.0
    planning_ms: float = 0.0
    estimated_duration_s: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "status": self.status,
            "reasons": list(self.reasons),
            "waypoints": [
                {
                    "label": waypoint.label,
                    "joints": [round(value, 5) for value in waypoint.joints],
                    "fingers": waypoint.fingers,
                    "steps": waypoint.steps,
                }
                for waypoint in self.waypoints
            ],
            "collision_checks": self.collision_checks,
            "ik_ms": round(self.ik_ms, 3),
            "planning_ms": round(self.planning_ms, 3),
            "estimated_duration_s": round(self.estimated_duration_s, 3),
        }


@dataclass
class TaskEvent:
    state: TaskState
    timestamp: str
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"state": self.state.value, "timestamp": self.timestamp, "detail": self.detail}


@dataclass
class TaskRecord:
    task_id: str
    instruction: str
    state: TaskState = TaskState.IDLE
    track_id: str | None = None
    label: str | None = None
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)
    history: list[TaskEvent] = field(default_factory=list)
    grasp_plan: GraspPlan | None = None
    motion_plan: MotionPlan | None = None
    selection: dict[str, Any] | None = None
    result: dict[str, Any] | None = None
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "instruction": self.instruction,
            "state": self.state.value,
            "track_id": self.track_id,
            "label": self.label,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "history": [event.to_dict() for event in self.history],
            "grasp_plan": self.grasp_plan.to_dict() if self.grasp_plan else None,
            "motion_plan": self.motion_plan.to_dict() if self.motion_plan else None,
            "selection": self.selection,
            "result": self.result,
            "reasons": list(self.reasons),
        }


def unique_tracks(objects: Iterable[InventoryObject]) -> list[InventoryObject]:
    seen: set[str] = set()
    result: list[InventoryObject] = []
    for item in objects:
        if item.track_id in seen:
            continue
        seen.add(item.track_id)
        result.append(item)
    return result

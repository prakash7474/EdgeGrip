"""Continuously updated scene inventory with explicit object lifecycle.

The inventory only ever consumes camera-space detections plus a table
calibration. It never reads simulator body poses; those are used solely for
evaluation and lift verification elsewhere.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .calibration import CalibrationError, TableCalibration
from .config import LabConfig
from .tracking import CentroidIoUTracker, TrackerUpdate
from .types import (
    BoundingBox,
    Detection2D,
    InventoryObject,
    LifecycleState,
    PerceptionSource,
    utc_now,
)


@dataclass
class InventorySnapshot:
    scene_id: str
    frame_id: int
    objects: list[InventoryObject] = field(default_factory=list)
    excluded: list[dict] = field(default_factory=list)
    source: str = PerceptionSource.MOCK.value
    updated_at: str = field(default_factory=utc_now)

    def to_dict(self) -> dict:
        return {
            "scene_id": self.scene_id,
            "frame_id": self.frame_id,
            "source": self.source,
            "updated_at": self.updated_at,
            "object_count": len(self.objects),
            "objects": [item.to_dict() for item in self.objects],
            "excluded": list(self.excluded),
        }


class SceneInventory:
    def __init__(self, config: LabConfig, calibration: TableCalibration) -> None:
        self.config = config
        self.calibration = calibration
        self.tracker = CentroidIoUTracker(
            iou_threshold=config.tracker_iou_threshold,
            centroid_px=config.tracker_centroid_px,
            max_missing_frames=config.tracker_max_missing_frames,
        )
        self.objects: dict[str, InventoryObject] = {}
        self.scene_id = "scene-001"
        self.frame_id = 0
        self.last_excluded: list[dict] = []
        self.last_source = PerceptionSource.MOCK
        self.last_updated = utc_now()

    # ------------------------------------------------------------------ update
    def reset(self) -> None:
        self.tracker.reset()
        self.objects.clear()
        self.frame_id = 0
        self.last_excluded = []
        self.last_updated = utc_now()

    def is_reachable(self, x: float, y: float) -> bool:
        workspace = self.config.workspace
        if not workspace.contains_xy(x, y):
            return False
        radius = math.hypot(x - self.config.arm.base_x, y - self.config.arm.base_y)
        return 0.10 <= radius <= self.config.arm.max_reach_m - 0.03

    def apply_detections(
        self,
        detections: list[Detection2D],
        *,
        source: PerceptionSource | None = None,
    ) -> InventorySnapshot:
        self.frame_id += 1
        resolved_source = source or (detections[0].source if detections else self.last_source)
        self.last_source = resolved_source
        valid, excluded = self._filter(detections)
        update = self.tracker.update(valid)
        self.last_excluded = excluded
        self._upsert(update, resolved_source)
        self._mark_lost(update)
        self.last_updated = utc_now()
        return self.snapshot()

    def _filter(self, detections: list[Detection2D]) -> tuple[list[Detection2D], list[dict]]:
        kept: list[Detection2D] = []
        excluded: list[dict] = []
        for detection in detections:
            if detection.confidence < self.config.confidence_threshold:
                excluded.append({
                    "object_id": detection.object_id,
                    "label": detection.label,
                    "reason": "below_confidence_threshold",
                    "confidence": round(detection.confidence, 4),
                    "threshold": self.config.confidence_threshold,
                })
                continue
            try:
                BoundingBox(
                    detection.box.x1, detection.box.y1, detection.box.x2, detection.box.y2,
                )
            except ValueError as exc:
                excluded.append({
                    "object_id": detection.object_id,
                    "label": detection.label,
                    "reason": f"invalid_bounding_box: {exc}",
                })
                continue
            try:
                self.calibration.image_point_to_table(*detection.box.center)
            except CalibrationError as exc:
                excluded.append({
                    "object_id": detection.object_id,
                    "label": detection.label,
                    "reason": f"calibration_failed: {exc}",
                })
                continue
            kept.append(detection)

        # Duplicate suppression: same label and high overlap keeps the best box.
        kept.sort(key=lambda item: item.confidence, reverse=True)
        deduped: list[Detection2D] = []
        for detection in kept:
            duplicate = next(
                (
                    other for other in deduped
                    if other.label == detection.label
                    and other.box.iou(detection.box) > self.config.duplicate_iou_threshold
                ),
                None,
            )
            if duplicate is not None:
                excluded.append({
                    "object_id": detection.object_id,
                    "label": detection.label,
                    "reason": "duplicate_suppressed",
                    "kept_object_id": duplicate.object_id,
                })
                continue
            deduped.append(detection)
        return deduped, excluded

    def _upsert(self, update: TrackerUpdate, source: PerceptionSource) -> None:
        for detection in update.detections:
            if detection.track_id is None:
                continue
            x, y = self.calibration.image_point_to_table(*detection.box.center)
            reachable = self.is_reachable(x, y)
            existing = self.objects.get(detection.track_id)
            rejection = None if reachable else "outside_workspace"
            if existing is None:
                obj = InventoryObject(
                    track_id=detection.track_id,
                    object_id=detection.object_id,
                    label=detection.label,
                    confidence=detection.confidence,
                    box=detection.box,
                    location={"x": x, "y": y},
                    confidence_threshold=self.config.confidence_threshold,
                    reachable=reachable,
                    state=LifecycleState.AVAILABLE if reachable else LifecycleState.TRACKED,
                    source=source,
                    rejection_reason=rejection,
                )
                self.objects[obj.track_id] = obj
                continue

            existing.object_id = detection.object_id
            existing.label = detection.label
            existing.confidence = detection.confidence
            existing.box = detection.box
            existing.location = {"x": x, "y": y}
            existing.reachable = reachable
            existing.last_seen = utc_now()
            existing.missing_frames = 0
            existing.rejection_reason = rejection
            if existing.state == LifecycleState.LOST:
                existing.state = (
                    LifecycleState.AVAILABLE if reachable else LifecycleState.TRACKED
                )
            elif existing.state in {LifecycleState.DETECTED, LifecycleState.TRACKED}:
                existing.state = (
                    LifecycleState.AVAILABLE if reachable else LifecycleState.TRACKED
                )

    def _mark_lost(self, update: TrackerUpdate) -> None:
        for track_id in update.lost:
            obj = self.objects.get(track_id)
            if obj is None:
                continue
            if obj.state in {
                LifecycleState.SELECTED,
                LifecycleState.RESERVED,
                LifecycleState.GRASPED,
            }:
                # Keep the reservation visible but flag the identity as lost so
                # the task fails instead of planning against a stale location.
                obj.rejection_reason = "lost_while_reserved"
            obj.state = LifecycleState.LOST
            obj.missing_frames += 1
            self.tracker.drop(track_id)
        for track in self.tracker.tracks:
            obj = self.objects.get(track.track_id)
            if obj is not None:
                obj.missing_frames = track.missing_frames

    # --------------------------------------------------------------- lifecycle
    def get(self, track_id: str) -> InventoryObject | None:
        return self.objects.get(track_id)

    def all_objects(self) -> list[InventoryObject]:
        return sorted(self.objects.values(), key=lambda item: item.track_id)

    def available(self) -> list[InventoryObject]:
        return [item for item in self.all_objects() if item.is_available and item.reachable]

    def select(self, track_id: str) -> InventoryObject:
        obj = self._require(track_id)
        if not obj.is_available:
            raise ValueError(f"object {track_id} is {obj.state.value}, not selectable")
        obj.state = LifecycleState.SELECTED
        return obj

    def reserve(self, track_id: str) -> InventoryObject:
        obj = self._require(track_id)
        if obj.state == LifecycleState.RESERVED:
            raise ValueError(f"object {track_id} is already reserved by an active task")
        if not obj.is_available:
            raise ValueError(f"object {track_id} is {obj.state.value}, not reservable")
        obj.state = LifecycleState.RESERVED
        return obj

    def mark_grasped(self, track_id: str) -> None:
        obj = self._require(track_id)
        obj.state = LifecycleState.GRASPED

    def mark_released(self, track_id: str) -> None:
        obj = self._require(track_id)
        obj.state = LifecycleState.RELEASED
        obj.reachable = self.is_reachable(obj.location["x"], obj.location["y"])

    def unrestrict(self, track_id: str) -> None:
        """Return a selected/reserved object to the available pool."""

        obj = self.objects.get(track_id)
        if obj is None or obj.state not in {LifecycleState.SELECTED, LifecycleState.RESERVED}:
            return
        obj.state = LifecycleState.AVAILABLE if obj.reachable else LifecycleState.TRACKED
        obj.rejection_reason = None if obj.reachable else "outside_workspace"

    def _require(self, track_id: str) -> InventoryObject:
        obj = self.objects.get(track_id)
        if obj is None:
            raise KeyError(f"unknown track_id {track_id!r}")
        return obj

    def snapshot(self) -> InventorySnapshot:
        return InventorySnapshot(
            scene_id=self.scene_id,
            frame_id=self.frame_id,
            objects=self.all_objects(),
            excluded=list(self.last_excluded),
            source=self.last_source.value,
            updated_at=self.last_updated,
        )

    def summary(self) -> dict:
        snapshot = self.snapshot()
        counts: dict[str, int] = {}
        for obj in snapshot.objects:
            counts[obj.state.value] = counts.get(obj.state.value, 0) + 1
        return {
            "scene_id": snapshot.scene_id,
            "frame_id": snapshot.frame_id,
            "source": snapshot.source,
            "updated_at": snapshot.updated_at,
            "object_count": len(snapshot.objects),
            "counts": counts,
            "objects": [obj.to_dict() for obj in snapshot.objects],
            "excluded": snapshot.excluded,
        }

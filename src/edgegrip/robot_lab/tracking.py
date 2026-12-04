"""Lightweight IoU + centroid tracker for consecutive camera frames.

Only geometry is used: no second ML model is introduced. Tracks keep their
identity across small movements and are marked missing before the inventory
marks them lost, so a brief occlusion does not create a new object identity.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .types import BoundingBox, Detection2D


@dataclass
class Track:
    track_id: str
    label: str
    box: BoundingBox
    confidence: float
    age_frames: int = 1
    missing_frames: int = 0
    last_seen: str = ""

    @property
    def centroid(self) -> tuple[float, float]:
        return self.box.center

    def distance_to(self, other: BoundingBox) -> float:
        ax, ay = self.centroid
        bx, by = other.center
        return math.hypot(ax - bx, ay - by)

    def matches(self, detection: Detection2D, iou_threshold: float, centroid_px: float) -> bool:
        if detection.label != self.label:
            return False
        return (
            self.box.iou(detection.box) >= iou_threshold
            or self.distance_to(detection.box) <= centroid_px
        )


@dataclass
class TrackerUpdate:
    detections: list[Detection2D]
    matched: list[tuple[str, Detection2D]] = field(default_factory=list)
    created: list[str] = field(default_factory=list)
    lost: list[str] = field(default_factory=list)


class CentroidIoUTracker:
    def __init__(
        self,
        *,
        iou_threshold: float = 0.3,
        centroid_px: float = 60.0,
        max_missing_frames: int = 5,
        id_prefix: str = "track",
    ) -> None:
        if not 0.0 <= iou_threshold <= 1.0:
            raise ValueError("iou_threshold must be between 0 and 1")
        if centroid_px < 0:
            raise ValueError("centroid_px must be non-negative")
        self.iou_threshold = iou_threshold
        self.centroid_px = centroid_px
        self.max_missing_frames = max_missing_frames
        self.id_prefix = id_prefix
        self._tracks: dict[str, Track] = {}
        self._next_id = 1

    @property
    def tracks(self) -> list[Track]:
        return list(self._tracks.values())

    def reset(self) -> None:
        self._tracks.clear()
        self._next_id = 1

    def update(self, detections: list[Detection2D]) -> TrackerUpdate:
        """Assign stable track ids to detections; age unmatched tracks."""

        candidates: list[tuple[float, str, int]] = []
        for track_id, track in self._tracks.items():
            for index, detection in enumerate(detections):
                if not track.matches(detection, self.iou_threshold, self.centroid_px):
                    continue
                if track.distance_to(detection.box) > self.centroid_px:
                    # IoU matched but far away cannot happen for sane boxes;
                    # keep the guard explicit rather than silently accepting it.
                    continue
                iou = track.box.iou(detection.box)
                distance = track.distance_to(detection.box)
                score = iou + (1.0 - min(1.0, distance / max(1.0, self.centroid_px)))
                candidates.append((score, track_id, index))

        candidates.sort(key=lambda item: item[0], reverse=True)
        used_tracks: set[str] = set()
        used_detections: set[int] = set()
        matched: list[tuple[str, Detection2D]] = []

        for _, track_id, index in candidates:
            if track_id in used_tracks or index in used_detections:
                continue
            used_tracks.add(track_id)
            used_detections.add(index)
            track = self._tracks[track_id]
            detection = detections[index]
            track.box = detection.box
            track.confidence = detection.confidence
            track.age_frames += 1
            track.missing_frames = 0
            detection.track_id = track_id
            matched.append((track_id, detection))

        created: list[str] = []
        for index, detection in enumerate(detections):
            if index in used_detections:
                continue
            track_id = f"{self.id_prefix}-{self._next_id:03d}"
            self._next_id += 1
            self._tracks[track_id] = Track(
                track_id=track_id,
                label=detection.label,
                box=detection.box,
                confidence=detection.confidence,
            )
            detection.track_id = track_id
            created.append(track_id)

        lost: list[str] = []
        for track_id, track in list(self._tracks.items()):
            if track_id in used_tracks:
                continue
            track.missing_frames += 1
            if track.missing_frames > self.max_missing_frames:
                lost.append(track_id)

        return TrackerUpdate(detections=detections, matched=matched, created=created, lost=lost)

    def drop(self, track_id: str) -> None:
        self._tracks.pop(track_id, None)

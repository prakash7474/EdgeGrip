"""Frame-gated cache wrapper for local Robot Lab perception adapters.

Computes a cheap 32x24 grayscale signature for each incoming frame and skips
redundant detector inference when the tabletop has barely changed within the
cache TTL. This keeps CPU/GPU load low while preserving the exact
``PerceptionResult`` contract and marking cache hits transparently.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, replace
from typing import Any

import numpy as np

THUMBNAIL_SIZE = (32, 24)


def frame_signature(image: Any) -> np.ndarray | None:
    """Return a normalized 24x32 grayscale float32 thumbnail, or None."""
    if image is None:
        return None
    try:
        if hasattr(image, "convert") and hasattr(image, "resize"):
            thumb = image.convert("L").resize(THUMBNAIL_SIZE)
            return np.asarray(thumb, dtype=np.float32) / 255.0
        array = np.asarray(image, dtype=np.float32)
        if array.ndim == 3:
            array = array[..., :3].mean(axis=2)
        if array.ndim != 2 or array.size == 0:
            return None
        if array.max() > 1.5:
            array = array / 255.0
        ys = np.linspace(0, array.shape[0] - 1, THUMBNAIL_SIZE[1]).astype(int)
        xs = np.linspace(0, array.shape[1] - 1, THUMBNAIL_SIZE[0]).astype(int)
        return array[np.ix_(ys, xs)].astype(np.float32)
    except Exception:
        return None


@dataclass
class GateStats:
    total_requests: int = 0
    cache_hits: int = 0
    cache_misses: int = 0
    last_diff: float | None = None
    last_inference_ms: float | None = None
    saved_ms_estimate: float = 0.0
    last_escalation_needed: bool = False

    def to_dict(self) -> dict[str, Any]:
        hit_rate = (
            round(self.cache_hits / self.total_requests, 4)
            if self.total_requests
            else 0.0
        )
        return {
            "total_requests": self.total_requests,
            "cache_hits": self.cache_hits,
            "cache_misses": self.cache_misses,
            "hit_rate": hit_rate,
            "last_diff": round(self.last_diff, 6) if self.last_diff is not None else None,
            "last_inference_ms": (
                round(self.last_inference_ms, 3)
                if self.last_inference_ms is not None
                else None
            ),
            "saved_ms_estimate": round(self.saved_ms_estimate, 3),
            "last_escalation_needed": self.last_escalation_needed,
        }


class FrameGatedPerception:
    """Wrap a Robot Lab perception adapter with frame-diff & TTL gating."""

    def __init__(
        self,
        adapter: Any,
        *,
        diff_threshold: float = 0.015,
        max_age_s: float = 2.0,
        min_confidence: float = 0.55,
    ) -> None:
        self.adapter = adapter
        self.diff_threshold = float(diff_threshold)
        self.max_age_s = float(max_age_s)
        self.min_confidence = float(min_confidence)
        self.stats = GateStats()
        self._lock = threading.Lock()
        self._cached_result: Any | None = None
        self._cached_sig: np.ndarray | None = None
        self._cached_prompts: str | None = None
        self._cached_at: float = 0.0

    @property
    def source(self):
        return getattr(self.adapter, "source", None)

    @property
    def model_id(self) -> str:
        return str(getattr(self.adapter, "model_id", "unknown"))

    @property
    def device(self) -> str:
        return str(getattr(self.adapter, "device", "unknown"))

    def clear_cache(self) -> dict[str, Any]:
        """Drop cached perception state so the next request runs fresh."""
        with self._lock:
            self._cached_result = None
            self._cached_sig = None
            self._cached_prompts = None
            self._cached_at = 0.0
            return {"ok": True, "cleared": True, "stats": self.stats.to_dict()}

    def _needs_escalation(self, result: Any) -> bool:
        detections = getattr(result, "detections", ()) or ()
        if not detections:
            return True
        return any(float(det.confidence) < self.min_confidence for det in detections)

    def _annotate(self, result: Any, *, hit: bool, diff: float | None, escalate: bool):
        labels = dict(getattr(result, "labels", {}) or {})
        labels["perception_cache"] = "hit" if hit else "miss"
        labels["needs_escalation"] = "yes" if escalate else "no"
        notes = list(getattr(result, "notes", []) or [])
        if hit:
            diff_text = f"{diff:.4f}" if diff is not None else "n/a"
            notes.append(
                f"Frame-gated cache hit (delta={diff_text} < {self.diff_threshold:.4f}); "
                "reused last detection without rerunning the model."
            )
        return replace(result, labels=labels, notes=notes)

    def detect(self, image: Any = None, prompts: str | None = None, *, force: bool = False):
        """Run detection or return a cached result when the frame is unchanged."""
        started = time.perf_counter()
        sig = frame_signature(image)
        now = time.monotonic()

        with self._lock:
            self.stats.total_requests += 1
            can_check = (
                not force
                and self._cached_result is not None
                and self._cached_prompts == prompts
                and (now - self._cached_at) < self.max_age_s
            )
            diff: float | None = None
            if can_check and sig is not None and self._cached_sig is not None:
                diff = float(np.mean(np.abs(sig - self._cached_sig)))
                self.stats.last_diff = diff
                if diff < self.diff_threshold:
                    self.stats.cache_hits += 1
                    est_ms = float(getattr(self._cached_result, "inference_ms", 0.0) or 0.0)
                    self.stats.saved_ms_estimate += est_ms
                    escalate = self._needs_escalation(self._cached_result)
                    self.stats.last_escalation_needed = escalate
                    return self._annotate(
                        self._cached_result, hit=True, diff=diff, escalate=escalate
                    )
            elif sig is not None and self._cached_sig is not None:
                diff = float(np.mean(np.abs(sig - self._cached_sig)))
                self.stats.last_diff = diff

        # Release lock while running potentially slow model inference.
        result = self.adapter.detect(image, prompts=prompts)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        escalate = self._needs_escalation(result)

        with self._lock:
            self.stats.cache_misses += 1
            self.stats.last_inference_ms = float(getattr(result, "inference_ms", elapsed_ms))
            self.stats.last_escalation_needed = escalate
            self._cached_result = result
            self._cached_sig = sig
            self._cached_prompts = prompts
            self._cached_at = time.monotonic()

        return self._annotate(result, hit=False, diff=diff, escalate=escalate)

    def status(self) -> dict[str, Any]:
        with self._lock:
            age_s = (
                round(time.monotonic() - self._cached_at, 3)
                if self._cached_result is not None
                else None
            )
            return {
                "enabled": True,
                "model_id": self.model_id,
                "device": self.device,
                "diff_threshold": self.diff_threshold,
                "max_age_s": self.max_age_s,
                "min_confidence": self.min_confidence,
                "has_cached_frame": self._cached_result is not None,
                "cache_age_s": age_s,
                "stats": self.stats.to_dict(),
            }

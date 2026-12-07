"""Normalise real Mirage output into EdgeGrip's vision-analysis schema.

Nothing here invents detections: every object, text line, relation and mask in
the response comes from the backend record. Optional fields that Mirage omits
stay ``None`` or empty instead of being filled with guesses.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from PIL import Image

from .backends import (
    BackendResult,
    GroundingDinoBackend,
    InferenceError,
    MirageBackend,
    ModelUnavailableError,
    build_backend,
)
from .config import VisionConfig
from .schemas import (
    VisionBox,
    VisionImage,
    VisionModelInfo,
    VisionObject,
    VisionRelationship,
    VisionResponse,
    VisionSegmentation,
    VisionText,
)

_SCALE = 1000.0


def process_memory_mb() -> Optional[float]:
    """Best-effort resident memory, or ``None`` when it cannot be measured.

    No extra dependency is added: ``resource`` exists on POSIX, and ``psutil``
    is used only if the environment already has it.
    """

    try:
        import psutil  # type: ignore[import-not-found]  # optional

        return round(psutil.Process().memory_info().rss / (1024 * 1024), 1)
    except Exception:
        pass
    try:
        import os

        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            class ProcessMemoryCounters(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = ProcessMemoryCounters()
            counters.cb = ctypes.sizeof(ProcessMemoryCounters)
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.psapi.GetProcessMemoryInfo(
                handle, ctypes.byref(counters), counters.cb
            ):
                return round(counters.WorkingSetSize / (1024 * 1024), 1)
    except Exception:
        pass
    try:
        import resource

        usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        # Linux reports KiB, macOS reports bytes.
        divisor = 1024 * 1024 if usage > 10_000_000 else 1024
        return round(usage / divisor, 1)
    except Exception:
        return None


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:  # NaN
        return None
    return number


def _score(value: Any) -> Optional[float]:
    number = _number(value)
    if number is None:
        return None
    if number > 1.0 and number <= 100.0:
        number = number / 100.0
    return max(0.0, min(1.0, number))


def _int_or_none(value: Any) -> Optional[int]:
    number = _number(value)
    if number is None:
        return None
    try:
        return int(number)
    except (TypeError, ValueError):
        return None


def _clean_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = re.sub(r"\s+", " ", str(value)).strip()
    return text or None


def _bbox_pixels(
    bbox: Any, width: int, height: int
) -> tuple[Optional[VisionBox], Optional[list[float]]]:
    """Convert Mirage's 0-1000 box on each axis to pixels and 0-1 values."""

    if not isinstance(bbox, (list, tuple)) or len(bbox) < 4:
        return None, None
    values = [_number(item) for item in bbox[:4]]
    if any(value is None for value in values):
        return None, None
    x1, y1, x2, y2 = (float(value) for value in values)
    x1, x2 = sorted((max(0.0, min(_SCALE, x1)), max(0.0, min(_SCALE, x2))))
    y1, y2 = sorted((max(0.0, min(_SCALE, y1)), max(0.0, min(_SCALE, y2))))
    if x2 <= x1 or y2 <= y1:
        return None, None
    normalized = [
        round(x1 / _SCALE, 6),
        round(y1 / _SCALE, 6),
        round(x2 / _SCALE, 6),
        round(y2 / _SCALE, 6),
    ]
    pixel = VisionBox(
        x1=max(0, min(width, int(round(x1 / _SCALE * width)))),
        y1=max(0, min(height, int(round(y1 / _SCALE * height)))),
        x2=max(0, min(width, int(round(x2 / _SCALE * width)))),
        y2=max(0, min(height, int(round(y2 / _SCALE * height)))),
    )
    if pixel.x2 <= pixel.x1 or pixel.y2 <= pixel.y1:
        return None, normalized
    return pixel, normalized


def _polygons(mask: Any, width: int, height: int) -> list[list[list[int]]]:
    """Convert mask coordinates on the 0-1000 scale into pixel polygons."""

    if isinstance(mask, dict):
        mask = mask.get("polygons") or mask.get("points") or []
    if not isinstance(mask, (list, tuple)) or not mask:
        return []

    # A flat [x, y, x, y, ...] list is one polygon; nested lists are several.
    if all(_number(item) is not None for item in mask):
        groups: list[Any] = [mask]
    else:
        groups = [group for group in mask if isinstance(group, (list, tuple))]

    result: list[list[list[int]]] = []
    for group in groups:
        if not group or not all(_number(item) is not None for item in group):
            continue
        values = [float(item) for item in group]
        if len(values) < 6:
            continue
        points: list[list[int]] = []
        for index in range(0, len(values) - 1, 2):
            x = max(0, min(width, int(round(values[index] / _SCALE * width))))
            y = max(0, min(height, int(round(values[index + 1] / _SCALE * height))))
            points.append([x, y])
        if len(points) >= 3:
            result.append(points)
    return result


def _attributes(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return {
            str(key): item
            for key, item in value.items()
            if isinstance(item, (str, int, float, bool))
        }
    text = _clean_text(value)
    return {"description": text} if text else {}


def _scene(mirage_scene: Any) -> dict[str, Any]:
    if isinstance(mirage_scene, dict):
        return {
            str(key): value
            for key, value in mirage_scene.items()
            if isinstance(value, (str, int, float, bool))
        }
    text = _clean_text(mirage_scene)
    return {"description": text} if text else {}


def _reasoning_text(reasoning: Any) -> Optional[str]:
    text = _clean_text(reasoning)
    if not text:
        return None
    # Mirage prefixes its trace with a language marker, e.g. "lang: en | ...".
    return re.sub(r"^lang:\s*[a-z]{2}\s*\|\s*", "", text, flags=re.IGNORECASE)


class VisionAnalyzer:
    """Turn an image into the standardized vision-analysis response."""

    def __init__(self, config: VisionConfig, backend: Any = None) -> None:
        self.config = config
        self._backends: dict[str, Any] = {}
        if backend is not None:
            backend_name = str(getattr(backend, "name", "mirage"))
            self._backends[backend_name] = backend
            # An injected fake without a name stands in for Mirage by default.
            if backend_name == "mirage":
                self._backends.setdefault("mirage", backend)

    # ------------------------------------------------------------- providers
    def backend(self, name: Optional[str] = None) -> Any:
        resolved = (name or self.config.backend).strip().lower()
        if resolved in self._backends:
            return self._backends[resolved]
        if resolved == "mirage":
            instance: Any = MirageBackend(self.config)
        elif resolved == "grounding_dino":
            instance = GroundingDinoBackend(self.config)
        else:
            raise ValueError("backend must be mirage or grounding_dino")
        self._backends[resolved] = instance
        return instance

    def status(self) -> dict[str, Any]:
        primary = self.backend()
        payload = primary.status()
        payload.update(
            {
                "enabled": self.config.enabled,
                "confidence_threshold": self.config.confidence_threshold,
                "backends": ["mirage", "grounding_dino"],
                "note": (
                    "Mirage runs locally on the Cactus CPU engine. Results are "
                    "perception only and never execute robot commands."
                ),
            }
        )
        return payload

    # -------------------------------------------------------------- analysis
    def analyze(
        self,
        image: Image.Image,
        *,
        backend: Optional[str] = None,
        filename: Optional[str] = None,
    ) -> VisionResponse:
        if not self.config.enabled:
            raise ModelUnavailableError(
                "Mirage vision is disabled. Set MIRAGE_ENABLED=true to enable it."
            )
        if not isinstance(image, Image.Image):
            raise InferenceError("image must be a PIL.Image.Image")
        rgb = image.convert("RGB")
        width, height = rgb.size

        provider = self.backend(backend)
        result: BackendResult = provider.describe(rgb)
        return self.to_response(
            result,
            image=rgb,
            width=width,
            height=height,
            filename=filename,
        )

    def to_response(
        self,
        result: BackendResult,
        *,
        image: Image.Image,
        width: int,
        height: int,
        filename: Optional[str] = None,
    ) -> VisionResponse:
        record = result.record if isinstance(result.record, dict) else {}
        warnings: list[str] = []

        scene = _scene(record.get("scene"))
        reasoning = _reasoning_text(record.get("reasoning"))
        if not scene and not reasoning:
            warnings.append("The backend returned no scene description.")

        objects, dropped, object_map = self._objects(
            record.get("objects"), width, height
        )
        if dropped:
            warnings.append(
                f"{dropped} object(s) below MIRAGE_CONFIDENCE_THRESHOLD"
                f" ({self.config.confidence_threshold:.2f}) were not returned."
            )
        text = self._text(record.get("text"), width, height)
        relationships = self._relationships(record.get("relations"), objects)
        segmentation = self._segmentation(
            record.get("objects"), object_map, width, height
        )

        summary = self._summary(reasoning, scene, objects, relationships, text)

        return VisionResponse(
            status="success",
            model=result.model_id,
            backend=str(result.detail.get("backend") or self.config.backend),
            scene_summary=summary,
            scene=scene,
            objects=objects,
            text=text,
            relationships=relationships,
            segmentation=segmentation,
            image=VisionImage(width=width, height=height, filename=filename),
            model_info=VisionModelInfo(
                name=result.model_id,
                backend=str(result.detail.get("backend") or self.config.backend),
                device=result.device,
                loaded=True,
                load_time_ms=result.detail.get("load_time_ms"),
            ),
            inference_ms=result.inference_ms,
            process_memory_mb=process_memory_mb(),
            warnings=warnings,
        )

    # --------------------------------------------------------------- mapping
    def _objects(
        self, raw_objects: Any, width: int, height: int
    ) -> tuple[list[VisionObject], int, dict[int, VisionObject]]:
        if not isinstance(raw_objects, (list, tuple)):
            return [], 0, {}
        objects: list[VisionObject] = []
        object_map: dict[int, VisionObject] = {}
        dropped = 0
        for index, raw in enumerate(raw_objects, start=1):
            if not isinstance(raw, dict):
                continue
            confidence = _score(raw.get("score", raw.get("confidence")))
            if (
                confidence is not None
                and confidence < self.config.confidence_threshold
            ):
                dropped += 1
                continue
            label = _clean_text(raw.get("name") or raw.get("label")) or "object"
            bbox, normalized = _bbox_pixels(
                raw.get("bbox", raw.get("box")), width, height
            )
            attributes = _attributes(raw.get("description") or raw.get("attributes"))
            obj = VisionObject(
                id=f"object_{index}",
                label=label,
                source_id=_int_or_none(raw.get("id")),
                confidence=confidence,
                bbox=bbox,
                bbox_normalized=normalized,
                attributes=attributes,
                position=_clean_text(raw.get("position")),
                description=_clean_text(
                    raw.get("description") if isinstance(raw.get("description"), str) else None
                ),
            )
            objects.append(obj)
            object_map[index - 1] = obj
        kept = objects[: self.config.max_objects]
        kept_ids = {item.id for item in kept}
        object_map = {
            index: item for index, item in object_map.items() if item.id in kept_ids
        }
        return kept, dropped, object_map

    def _text(self, raw_text: Any, width: int, height: int) -> list[VisionText]:
        if not isinstance(raw_text, (list, tuple)):
            return []
        rows: list[VisionText] = []
        for index, raw in enumerate(raw_text, start=1):
            if not isinstance(raw, dict):
                continue
            value = _clean_text(raw.get("string") or raw.get("text"))
            if not value:
                continue
            bbox, normalized = _bbox_pixels(
                raw.get("bbox", raw.get("box")), width, height
            )
            rows.append(
                VisionText(
                    id=f"text_{index}",
                    text=value,
                    confidence=_score(raw.get("score", raw.get("confidence"))),
                    bbox=bbox,
                    bbox_normalized=normalized,
                )
            )
        return rows[: self.config.max_text_lines]

    def _relationships(
        self, raw_relations: Any, objects: list[VisionObject]
    ) -> list[VisionRelationship]:
        if not isinstance(raw_relations, (list, tuple)):
            return []
        by_source = {obj.source_id: obj for obj in objects if obj.source_id is not None}
        by_label: dict[str, VisionObject] = {}
        for obj in objects:
            by_label.setdefault(obj.label.lower(), obj)

        def resolve(reference: Any) -> Optional[VisionObject]:
            source = _int_or_none(reference)
            if source is not None and source in by_source:
                return by_source[source]
            if isinstance(reference, str):
                return by_label.get(reference.strip().lower())
            return None

        relationships: list[VisionRelationship] = []
        for raw in raw_relations:
            if not isinstance(raw, dict):
                continue
            predicate = _clean_text(raw.get("predicate") or raw.get("relation"))
            subject = resolve(raw.get("subject"))
            obj = resolve(raw.get("object"))
            if not predicate or subject is None or obj is None:
                continue
            relationships.append(
                VisionRelationship(
                    subject=subject.label,
                    predicate=predicate,
                    object=obj.label,
                    description=f"{subject.label} {predicate.replace('_', ' ')} {obj.label}",
                )
            )
        return relationships

    def _segmentation(
        self,
        raw_objects: Any,
        object_map: dict[int, VisionObject],
        width: int,
        height: int,
    ) -> list[VisionSegmentation]:
        if not self.config.include_segmentation:
            return []
        if not isinstance(raw_objects, (list, tuple)):
            return []
        masks: list[VisionSegmentation] = []
        for index, raw in enumerate(raw_objects):
            if not isinstance(raw, dict) or index not in object_map:
                continue
            polygons = _polygons(raw.get("mask"), width, height)
            if not polygons:
                continue
            obj = object_map[index]
            masks.append(
                VisionSegmentation(
                    object_id=obj.id,
                    label=obj.label,
                    format=self.config.mask_format,
                    polygons=polygons,
                )
            )
        return masks

    def _summary(
        self,
        reasoning: Optional[str],
        scene: dict[str, Any],
        objects: list[VisionObject],
        relationships: list[VisionRelationship],
        text: list[VisionText],
    ) -> str:
        parts: list[str] = []
        if reasoning:
            parts.append(reasoning.rstrip(".") + ".")
        elif scene:
            details = "; ".join(f"{key}: {value}" for key, value in scene.items())
            parts.append(f"Scene — {details}.")

        if objects:
            labels = []
            for obj in objects:
                attributes = ", ".join(
                    str(value) for value in obj.attributes.values() if value not in ("", None)
                )
                labels.append(f"{obj.label} ({attributes})" if attributes else obj.label)
            parts.append("Objects: " + ", ".join(labels) + ".")

        if relationships:
            parts.append(
                "Relationships: "
                + "; ".join(relation.description for relation in relationships)
                + "."
            )

        if text:
            quoted = ", ".join(f'"{row.text}"' for row in text)
            parts.append("Visible text: " + quoted + ".")

        return " ".join(parts).strip()

    def warmup(self) -> dict[str, Any]:
        """Load the primary backend without running an image through it."""

        provider = self.backend()
        load = getattr(provider, "load", None)
        if callable(load):
            load()
        return provider.status()

"""Pydantic schemas for the standardized vision-analysis response.

The shape is deliberately close to the rest of EdgeGrip: status/model strings,
absolute pixel boxes for overlays, plus a normalized copy for clients that
prefer 0-1 coordinates.
"""

from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, Field


class VisionBox(BaseModel):
    x1: int = Field(..., ge=0)
    y1: int = Field(..., ge=0)
    x2: int = Field(..., ge=0)
    y2: int = Field(..., ge=0)


class VisionObject(BaseModel):
    id: str
    label: str
    source_id: Optional[int] = None
    confidence: Optional[float] = Field(None, ge=0.0, le=1.0)
    bbox: Optional[VisionBox] = None
    bbox_normalized: Optional[list[float]] = None
    attributes: dict[str, Any] = Field(default_factory=dict)
    position: Optional[str] = None
    description: Optional[str] = None


class VisionText(BaseModel):
    id: str
    text: str
    confidence: Optional[float] = Field(None, ge=0.0, le=1.0)
    bbox: Optional[VisionBox] = None
    bbox_normalized: Optional[list[float]] = None


class VisionRelationship(BaseModel):
    subject: str
    predicate: str
    object: str
    description: str


class VisionSegmentation(BaseModel):
    object_id: str
    label: str
    format: str
    polygons: list[list[list[int]]] = Field(default_factory=list)


class VisionImage(BaseModel):
    width: int
    height: int
    filename: Optional[str] = None


class VisionModelInfo(BaseModel):
    name: str
    backend: str
    device: str
    loaded: bool
    load_time_ms: Optional[float] = None


class VisionResponse(BaseModel):
    status: str = "success"
    model: str
    backend: str
    scene_summary: str
    scene: dict[str, Any] = Field(default_factory=dict)
    objects: list[VisionObject] = Field(default_factory=list)
    text: list[VisionText] = Field(default_factory=list)
    relationships: list[VisionRelationship] = Field(default_factory=list)
    segmentation: list[VisionSegmentation] = Field(default_factory=list)
    image: VisionImage
    model_info: VisionModelInfo
    inference_ms: float = Field(..., ge=0.0)
    process_memory_mb: Optional[float] = None
    warnings: list[str] = Field(default_factory=list)


class VisionStatusResponse(BaseModel):
    enabled: bool
    backend: str
    model: str
    device: str
    loaded: bool
    load_time_ms: Optional[float] = None
    error: Optional[str] = None
    confidence_threshold: float
    backends: list[str] = Field(default_factory=list)
    note: str = ""

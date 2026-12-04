"""Pydantic schemas for the M1 perception service."""

from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field


class Box(BaseModel):
    x1: int = Field(..., ge=0)
    y1: int = Field(..., ge=0)
    x2: int = Field(..., ge=0)
    y2: int = Field(..., ge=0)


class Detection(BaseModel):
    label: str
    score: float = Field(..., ge=0.0, le=1.0)
    box: Box


class DetectionResponse(BaseModel):
    task_id: str
    status: str = "success"
    image: dict
    detections: List[Detection]
    model: dict
    inference_ms: float = Field(..., ge=0.0)


class HealthResponse(BaseModel):
    status: str = "ok"
    model: str
    device: str
    model_loaded: bool
    load_time_ms: Optional[float] = None

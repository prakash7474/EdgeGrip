"""FastAPI service for M1 tool detection."""

from __future__ import annotations

import os
import time
import uuid
from pathlib import Path
from typing import Any, List, Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse

from .config import PerceptionConfig, load_config
from .detector import DetectionError, GroundingDinoDetector
from .image_processor import ImageValidationError, load_image, validate_upload
from .model_loader import GroundingDinoModelLoader
from .prompts import normalize_prompts
from .schemas import DetectionResponse, HealthResponse


def create_app(
    *,
    config: Optional[PerceptionConfig] = None,
    detector: Any = None,
    load_model_on_startup: bool = False,
) -> FastAPI:
    resolved_config = config or load_config()
    if detector is None:
        loader = GroundingDinoModelLoader(resolved_config)
        detector = GroundingDinoDetector(resolved_config, loader)
    loader = getattr(detector, "loader", None)

    app = FastAPI(title="EdgeGrip M1 Perception", version="1.0.0")
    app.state.config = resolved_config
    app.state.detector = detector
    app.state.loader = loader

    @app.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        loaded = bool(loader.is_loaded) if loader is not None else True
        load_time = getattr(loader, "load_time_ms", None) if loader is not None else None
        device = getattr(loader, "device", resolved_config.device)
        if device == "auto":
            device = resolved_config.device
        return HealthResponse(
            status="ok",
            model=resolved_config.model_id,
            device=str(device),
            model_loaded=loaded,
            load_time_ms=load_time,
        )

    @app.post("/api/v1/perception/detect", response_model=DetectionResponse)
    async def detect(
        file: UploadFile = File(...),
        prompt: Optional[str] = Form(None),
        prompts: Optional[str] = Form(None),
        labels: Optional[str] = Form(None),
        threshold: Optional[float] = Form(None),
        text_threshold: Optional[float] = Form(None),
        task_id: Optional[str] = Form(None),
    ) -> DetectionResponse:
        config = app.state.config
        detector = app.state.detector

        # Read with a hard size limit.
        data = await file.read(config.max_upload_bytes + 1)
        if len(data) > config.max_upload_bytes:
            raise HTTPException(status_code=413, detail="image exceeds maximum upload size")

        try:
            validate_upload(data, file.content_type, file.filename, config)
        except ImageValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        try:
            image = load_image(data, config)
        except ImageValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        # Resolve prompts from whichever field the client used.
        prompt_source = prompts or labels or prompt
        try:
            requested_prompts = normalize_prompts(
                prompt_source,
                max_prompts=config.max_prompts,
                max_length=config.max_prompt_length,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        if not requested_prompts:
            requested_prompts = list(config.default_prompts)

        if threshold is not None:
            if not (0.0 <= threshold <= 1.0):
                raise HTTPException(status_code=422, detail="threshold must be between 0 and 1")
        if text_threshold is not None:
            if not (0.0 <= text_threshold <= 1.0):
                raise HTTPException(status_code=422, detail="text_threshold must be between 0 and 1")

        resolved_task_id = task_id or str(uuid.uuid4())

        try:
            result = detector.detect(
                image,
                prompts=requested_prompts,
                box_threshold=threshold,
                text_threshold=text_threshold,
                task_id=resolved_task_id,
            )
        except DetectionError as exc:
            raise HTTPException(status_code=500, detail="detection failed")
        except Exception as exc:
            raise HTTPException(status_code=500, detail="detection failed")

        return DetectionResponse(
            task_id=result.task_id,
            status=result.status,
            image={"width": result.image_width, "height": result.image_height},
            detections=result.detections,
            model={"model_id": result.model_id, "device": result.device},
            inference_ms=result.inference_ms,
        )

    return app


# Aliases for convenience / compatibility.
def create_perception_app(*args, **kwargs):
    return create_app(*args, **kwargs)


app = None
try:
    app = create_app(load_model_on_startup=False)
except Exception:
    app = None

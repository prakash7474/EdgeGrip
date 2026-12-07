"""FastAPI router for vision intelligence.

The router is mounted on the existing EdgeGrip console, so every request goes
through the console's existing Host/Origin/CSRF/read-only gate and UI audit
log. Uploads are read as raw image bytes; this avoids a new multipart
dependency.

This module only performs perception. Nothing here maps a summary or label to a
robot command.
"""

from __future__ import annotations

import json
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from edgegrip.perception.image_processor import (
    ImageValidationError,
    load_image,
    validate_upload,
)

from .analyzer import VisionAnalyzer
from .backends import InferenceError, ModelUnavailableError
from .schemas import VisionResponse, VisionStatusResponse

ALLOWED_BACKENDS = {"mirage", "grounding_dino"}


def create_vision_router(provide_analyzer: Callable[[], Any]) -> APIRouter:
    router = APIRouter(prefix="/api/vision", tags=["vision"])

    @router.get("/status", response_model=VisionStatusResponse)
    def vision_status() -> VisionStatusResponse:
        try:
            analyzer = provide_analyzer()
        except Exception as exc:  # configuration or construction failure
            return VisionStatusResponse(
                enabled=False,
                backend="unavailable",
                model="mirage",
                device="none",
                loaded=False,
                error=f"Vision configuration is invalid: {exc}",
                confidence_threshold=0.0,
                backends=["mirage", "grounding_dino"],
                note="Fix the MIRAGE_* settings and reload the console.",
            )
        payload = analyzer.status()
        return VisionStatusResponse(
            enabled=bool(payload.get("enabled")),
            backend=str(payload.get("backend") or "mirage"),
            model=str(payload.get("model") or "mirage"),
            device=str(payload.get("device") or "cpu"),
            loaded=bool(payload.get("loaded")),
            load_time_ms=payload.get("load_time_ms"),
            error=payload.get("error"),
            confidence_threshold=float(payload.get("confidence_threshold", 0.0)),
            backends=list(payload.get("backends") or []),
            note=str(payload.get("note") or ""),
        )

    @router.post("/analyze", response_model=VisionResponse)
    async def vision_analyze(request: Request, backend: str | None = None) -> Any:
        resolved_backend = (backend or "").strip().lower() or None
        if resolved_backend is not None and resolved_backend not in ALLOWED_BACKENDS:
            raise HTTPException(
                status_code=400,
                detail="backend must be mirage or grounding_dino",
            )

        analyzer = provide_analyzer()
        config = getattr(analyzer, "config", None)
        if config is None:
            raise HTTPException(status_code=503, detail="vision service is unavailable")
        if not getattr(config, "enabled", False):
            raise HTTPException(
                status_code=503,
                detail="Mirage vision is disabled. Set MIRAGE_ENABLED=true.",
            )

        max_bytes = int(getattr(config, "max_upload_bytes", 10 * 1024 * 1024))
        declared = request.headers.get("content-length")
        if declared:
            try:
                if int(declared) > max_bytes:
                    raise HTTPException(
                        status_code=413, detail="image exceeds maximum upload size"
                    )
            except ValueError:
                pass

        # Stream with a hard cap so a chunked upload cannot allocate without
        # bound before validation runs.
        chunks: list[bytes] = []
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > max_bytes:
                raise HTTPException(
                    status_code=413, detail="image exceeds maximum upload size"
                )
            chunks.append(chunk)
        data = b"".join(chunks)
        if not data:
            raise HTTPException(status_code=400, detail="uploaded file is empty")

        filename = (request.headers.get("x-image-name") or "").strip()[:200] or None
        content_type = request.headers.get("content-type", "")

        try:
            validate_upload(data, content_type, filename, config)
            image = load_image(data, config)
        except ImageValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        try:
            # Local inference is CPU-bound; keep the event loop free.
            result = await run_in_threadpool(
                analyzer.analyze, image, backend=resolved_backend, filename=filename
            )
        except ModelUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except InferenceError as exc:
            raise HTTPException(status_code=500, detail=f"image analysis failed: {exc}") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if hasattr(result, "model_dump"):
            return JSONResponse(content=json.loads(result.model_dump_json()))
        return result

    @router.post("/warmup")
    def vision_warmup() -> dict[str, Any]:
        analyzer = provide_analyzer()
        try:
            return {"status": "ok", **analyzer.warmup()}
        except ModelUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=500, detail=f"model initialization failed: {exc}"
            ) from exc

    return router

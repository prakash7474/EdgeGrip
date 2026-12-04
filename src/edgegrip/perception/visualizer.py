"""Annotated image creation for M1 detections."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Optional, Sequence

from PIL import Image, ImageDraw, ImageFont

from .config import PerceptionConfig
from .schemas import Detection


def annotate_image(
    image,
    detections: Sequence[Detection],
    *,
    config: PerceptionConfig,
    output_dir: Optional[Path] = None,
    image_id: Optional[str] = None,
) -> Path:
    """Draw detections on a copy of the image and save it.

    The original image object is never modified.
    """

    base = image.copy()
    draw = ImageDraw.Draw(base)
    try:
        font = ImageFont.load_default()
    except Exception:
        font = None

    for detection in detections:
        box = detection.box
        draw.rectangle((box.x1, box.y1, box.x2, box.y2), outline="red", width=3)
        label = f"{detection.label} {detection.score:.2f}"
        text_y = max(0, box.y1 - 12)
        draw.text((box.x1, text_y), label, fill="red", font=font)

    destination = output_dir or config.annotated_output_dir
    destination.mkdir(parents=True, exist_ok=True)
    filename = f"{image_id or uuid.uuid4().hex}.png"
    path = destination / filename
    # Avoid overwriting an existing file.
    if path.exists():
        path = destination / f"{Path(filename).stem}-{uuid.uuid4().hex[:8]}.png"
    base.save(path)
    return path

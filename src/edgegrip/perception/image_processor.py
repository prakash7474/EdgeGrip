"""Image validation and preprocessing helpers."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import Tuple

from PIL import Image

from .config import PerceptionConfig


ALLOWED_CONTENT_TYPES = {"image/jpeg", "image/jpg", "image/png", "image/webp", "image/bmp"}


class ImageValidationError(ValueError):
    """Raised when an uploaded image is invalid."""


def validate_upload(
    data: bytes,
    content_type: str | None,
    filename: str | None,
    config: PerceptionConfig,
) -> None:
    if not data:
        raise ImageValidationError("uploaded file is empty")
    if len(data) > config.max_upload_bytes:
        raise ImageValidationError(
            f"image exceeds maximum upload size of {config.max_upload_bytes} bytes"
        )
    if content_type and content_type.lower() not in ALLOWED_CONTENT_TYPES:
        # Fall back to extension sniffing; Pillow will reject non-images later.
        suffix = Path(filename or "").suffix.lower()
        if suffix not in {".jpg", ".jpeg", ".png", ".webp", ".bmp"} and content_type.lower() not in ALLOWED_CONTENT_TYPES:
            raise ImageValidationError(f"unsupported content type: {content_type}")

    try:
        with Image.open(BytesIO(data)) as image:
            image.verify()
    except Exception as exc:
        raise ImageValidationError("uploaded file is not a valid image") from exc


def load_image(data: bytes, config: PerceptionConfig) -> Image.Image:
    try:
        image = Image.open(BytesIO(data))
        image.load()
    except Exception as exc:
        raise ImageValidationError("uploaded file is not a valid image") from exc
    rgb = image.convert("RGB")
    width, height = rgb.size
    if width < config.min_image_dimension or height < config.min_image_dimension:
        raise ImageValidationError("image dimensions are too small")
    if width > config.max_image_dimension or height > config.max_image_dimension:
        raise ImageValidationError("image dimensions are too large")
    return rgb


def image_dimensions(image) -> Tuple[int, int]:
    return int(image.width), int(image.height)

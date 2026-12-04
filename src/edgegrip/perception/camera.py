"""RGB camera capture helpers for M1."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import cv2
from PIL import Image

from .config import PerceptionConfig


class CameraError(RuntimeError):
    """Raised when camera capture fails."""


class CameraCapture:
    """Thin wrapper around an OpenCV capture device."""

    def __init__(self, config: PerceptionConfig) -> None:
        self.config = config
        self.index = config.camera_index
        self.enabled = config.camera_enabled
        self._capture: Optional[cv2.VideoCapture] = None

    def open(self) -> bool:
        if not self.enabled:
            return False
        try:
            self._capture = cv2.VideoCapture(self.index)
            return bool(self._capture is not None and self._capture.isOpened())
        except Exception:
            self._capture = None
            return False

    def is_available(self) -> bool:
        if self._capture is not None:
            return bool(self._capture.isOpened())
        cap = cv2.VideoCapture(self.index)
        try:
            available = bool(cap.isOpened())
        finally:
            cap.release()
        return available

    def capture(self) -> Image.Image:
        if not self.enabled:
            raise CameraError("camera is disabled (CAMERA_ENABLED=false)")
        if self._capture is None and not self.open():
            raise CameraError(f"camera {self.index} is unavailable")
        assert self._capture is not None
        ok, frame = self._capture.read()
        if not ok or frame is None:
            raise CameraError(f"failed to read a frame from camera {self.index}")
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        return Image.fromarray(rgb)

    def release(self) -> None:
        if self._capture is not None:
            try:
                self._capture.release()
            except Exception:
                pass
            self._capture = None

    def __enter__(self) -> "CameraCapture":
        self.open()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.release()

    @staticmethod
    def load_image_file(path: str | Path) -> Image.Image:
        with Image.open(path) as image:
            return image.convert("RGB")

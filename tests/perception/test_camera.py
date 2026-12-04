from unittest.mock import MagicMock, patch

from perception.camera import CameraCapture, CameraError
from perception.config import PerceptionConfig


def _config(enabled=True):
    return PerceptionConfig(
        model_id="m",
        detection_threshold=0.3,
        text_threshold=0.25,
        device="cpu",
        camera_index=0,
        camera_enabled=enabled,
        max_upload_bytes=1024 * 1024,
        min_image_dimension=16,
        max_image_dimension=4096,
        max_prompts=16,
        max_prompt_length=64,
        annotated_output_dir=__import__("pathlib").Path("/tmp/ann"),
        allowed_prompts=("screwdriver",),
        default_prompts=("screwdriver",),
    )


def test_m1_camera_disabled_raises():
    cam = CameraCapture(_config(enabled=False))
    try:
        cam.capture()
    except CameraError:
        pass
    else:
        raise AssertionError("expected CameraError")


def test_m1_camera_unavailable_graceful():
    with patch("perception.camera.cv2.VideoCapture") as vp:
        cap = MagicMock()
        cap.isOpened.return_value = False
        vp.return_value = cap
        cam = CameraCapture(_config(enabled=True))
        assert cam.is_available() is False

import sys
import types

import pytest
from PIL import Image

from perception.config import PerceptionConfig
from perception.detector import GroundingDinoDetector


def _config():
    return PerceptionConfig(
        model_id="m",
        detection_threshold=0.3,
        text_threshold=0.25,
        device="cpu",
        camera_index=0,
        camera_enabled=False,
        max_upload_bytes=1024 * 1024,
        min_image_dimension=16,
        max_image_dimension=4096,
        max_prompts=16,
        max_prompt_length=64,
        annotated_output_dir=__import__("pathlib").Path("/tmp/ann"),
        allowed_prompts=("screwdriver", "wrench"),
        default_prompts=("screwdriver",),
    )


class FakeLoader:
    def __init__(self):
        self._loaded = False
        self.device = "cpu"
        self.load_time_ms = 1.0

    @property
    def is_loaded(self):
        return True

    def ensure_loaded(self):
        self._loaded = True

    @property
    def processor(self):
        return self

    @property
    def model(self):
        return self

    def post_process_grounded_object_detection(self, outputs, threshold, text_threshold, target_sizes):
        return [
            {
                "boxes": [[1.2, 2.3, 30.4, 40.6]],
                "scores": [0.91],
                "text_labels": ["a screwdriver"],
            }
        ]

    def __call__(self, **kwargs):
        return {}


class FakeTorch:
    class _Ctx:
        def __enter__(self):
            return None

        def __exit__(self, *exc):
            return False

    @staticmethod
    def inference_mode():
        return FakeTorch._Ctx()


def test_m1_detect_returns_box(monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", FakeTorch)
    loader = FakeLoader()
    detector = GroundingDinoDetector(_config(), loader=loader)
    image = Image.new("RGB", (64, 64), "white")
    result = detector.detect(image)
    assert result.image_width == 64
    assert len(result.detections) == 1
    det = result.detections[0]
    assert det.label == "screwdriver"
    assert det.box.x1 >= 0 and det.box.x2 <= 64


def test_m1_detect_rejects_bad_threshold():
    loader = FakeLoader()
    detector = GroundingDinoDetector(_config(), loader=loader)
    image = Image.new("RGB", (64, 64), "white")
    with pytest.raises(Exception):
        detector.detect(image, box_threshold=2.0)

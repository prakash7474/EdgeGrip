"""A real Mirage integration test.

Skipped by default: it downloads the Cactus engine and ``mirage.cact`` on first
use and runs actual local inference. Enable it with:

    RUN_REAL_MIRAGE=1 python -m pytest tests/vision/test_vision_real.py -v -m real_model

The test image is generated locally, so no network image fetch is needed. Model
weights are fetched by the Cactus SDK (cached under ~/.cache/cactus).
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from edgegrip.vision.analyzer import VisionAnalyzer
from edgegrip.vision.config import VisionConfig, load_config

ENABLED = os.getenv("RUN_REAL_MIRAGE") == "1"
HAVE_CACTUS = importlib.util.find_spec("cactus") is not None

pytestmark = [
    pytest.mark.real_model,
    pytest.mark.skipif(
        not ENABLED, reason="RUN_REAL_MIRAGE is not set; no model download or real inference"
    ),
    pytest.mark.skipif(
        not HAVE_CACTUS, reason="cactus-compute is not installed (pip install -U cactus-compute)"
    ),
]


def _test_image(path: Path) -> Path:
    image = Image.new("RGB", (320, 240), (238, 232, 220))
    draw = ImageDraw.Draw(image)
    draw.rectangle((30, 130, 290, 200), fill=(120, 85, 55))
    draw.rectangle((90, 90, 190, 150), fill=(190, 40, 40))
    draw.ellipse((215, 105, 260, 150), fill=(70, 70, 75))
    draw.text((100, 115), "M8", fill=(250, 250, 250))
    image.save(path, format="JPEG", quality=92)
    return path


def test_mirage_real_local_analysis_returns_structured_result(tmp_path: Path):
    image_path = _test_image(tmp_path / "mirage-test.jpg")
    base = load_config()
    config = VisionConfig(
        enabled=True,
        backend="mirage",
        model=base.model,
        weights_path=base.weights_path,
        confidence_threshold=0.0,
        max_objects=16,
        max_text_lines=16,
        mask_format="polygons",
        language="en",
        include_segmentation=True,
        max_upload_bytes=base.max_upload_bytes,
        min_image_dimension=base.min_image_dimension,
        max_image_dimension=base.max_image_dimension,
    )
    analyzer = VisionAnalyzer(config)
    with Image.open(image_path) as handle:
        result = analyzer.analyze(handle.convert("RGB"), filename=image_path.name)

    assert result.status == "success"
    assert result.model == "mirage"
    assert result.backend == "mirage"
    assert result.image.width == 320 and result.image.height == 240
    assert result.inference_ms > 0
    assert isinstance(result.scene_summary, str)
    # Real output can legitimately be sparse; assert structure, not content.
    for obj in result.objects:
        assert obj.label
        assert obj.bbox is not None or obj.confidence is None
        if obj.bbox is not None:
            assert 0 <= obj.bbox.x1 < obj.bbox.x2 <= 320
            assert 0 <= obj.bbox.y1 < obj.bbox.y2 <= 240
    for line in result.text:
        assert line.text

import os

import pytest

pytestmark = pytest.mark.real_model


@pytest.mark.skipif(
    os.getenv("RUN_REAL_MODEL") != "1",
    reason="Set RUN_REAL_MODEL=1 to run real Grounding DINO inference",
)
def test_real_model_loads_and_detects(tmp_path):
    from PIL import Image

    from perception.config import load_config
    from perception.detector import GroundingDinoDetector
    from perception.model_loader import GroundingDinoModelLoader

    os.environ.setdefault("MODEL_ID", "IDEA-Research/grounding-dino-base")
    os.environ.setdefault("DEVICE", "cpu")
    config = load_config()
    loader = GroundingDinoModelLoader(config)
    loader.load()
    assert loader.is_loaded
    detector = GroundingDinoDetector(config, loader)
    image = Image.new("RGB", (128, 128), "white")
    result = detector.detect(image, prompts=["screwdriver"])
    assert result.status == "success"
    assert result.inference_ms > 0
    assert result.model_id == config.model_id

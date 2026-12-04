import tempfile
from pathlib import Path

from PIL import Image

from perception.config import PerceptionConfig
from perception.schemas import Box, Detection
from perception.visualizer import annotate_image


def _config(tmp):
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
        annotated_output_dir=Path(tmp) / "ann",
        allowed_prompts=("screwdriver",),
        default_prompts=("screwdriver",),
    )


def test_m1_annotate_creates_file_without_modifying_original():
    with tempfile.TemporaryDirectory() as tmp:
        config = _config(tmp)
        image = Image.new("RGB", (64, 64), "white")
        original = image.copy()
        det = Detection(label="screwdriver", score=0.9, box=Box(x1=1, y1=2, x2=30, y2=40))
        path = annotate_image(image, [det], config=config, image_id="img1")
        assert path.is_file()
        assert image == original

import io

import pytest
from PIL import Image

from perception.image_processor import ImageValidationError, load_image, validate_upload


def _png_bytes(size=(32, 32)):
    buf = io.BytesIO()
    Image.new("RGB", size, "red").save(buf, format="PNG")
    return buf.getvalue()


def test_m1_validate_upload_ok():
    data = _png_bytes()
    validate_upload(data, "image/png", "x.png", _config())


def test_m1_validate_upload_too_large():
    from perception.config import PerceptionConfig

    config = _config(max_upload_bytes=10)
    with pytest.raises(ImageValidationError):
        validate_upload(_png_bytes(), "image/png", "x.png", config)


def test_m1_load_image_dimensions():
    data = _png_bytes((10, 12))
    image = load_image(data, _config(min_image_dimension=1))
    assert image.size == (10, 12)


def test_m1_load_image_too_small():
    with pytest.raises(ImageValidationError):
        load_image(_png_bytes((4, 4)), _config(min_image_dimension=16))


def _config(**kwargs):
    from perception.config import PerceptionConfig

    base = dict(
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
        allowed_prompts=("screwdriver",),
        default_prompts=("screwdriver",),
    )
    base.update(kwargs)
    return PerceptionConfig(**base)

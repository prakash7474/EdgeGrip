"""Unit tests for Mirage result normalisation, configuration and backends.

Mirage itself is mocked here. The real-model test lives in test_vision_real.py
and is skipped unless RUN_REAL_MIRAGE=1.
"""

from __future__ import annotations

import io

import pytest
from PIL import Image

from edgegrip.perception.detector import DetectionResult
from edgegrip.perception.schemas import Box, Detection
from edgegrip.vision.analyzer import VisionAnalyzer
from edgegrip.vision.backends import (
    BackendResult,
    GroundingDinoBackend,
    InferenceError,
    MirageBackend,
    ModelUnavailableError,
)
from edgegrip.vision.config import ConfigurationError, VisionConfig, load_config


def make_config(**overrides) -> VisionConfig:
    values = dict(
        enabled=True,
        backend="mirage",
        model="mirage",
        weights_path=None,
        confidence_threshold=0.5,
        max_objects=32,
        max_text_lines=32,
        mask_format="polygons",
        language=None,
        include_segmentation=True,
        max_upload_bytes=10 * 1024 * 1024,
        min_image_dimension=16,
        max_image_dimension=4096,
    )
    values.update(overrides)
    return VisionConfig(**values)


def make_image(width: int = 200, height: int = 100) -> Image.Image:
    return Image.new("RGB", (width, height), (20, 40, 60))


class FakeBackend:
    name = "mirage"

    def __init__(self, record=None, error=None, model_id="mirage"):
        self.record = record if record is not None else {}
        self.error = error
        self.model_id = model_id
        self.calls = 0

    def describe(self, image):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return BackendResult(
            record=self.record,
            model_id=self.model_id,
            device="cpu",
            inference_ms=12.5,
            detail={"backend": "mirage", "load_time_ms": 30.0},
        )

    def status(self):
        return {
            "backend": "mirage",
            "model": self.model_id,
            "device": "cpu",
            "loaded": True,
            "load_time_ms": 30.0,
            "error": None,
            "enabled": True,
            "confidence_threshold": 0.5,
            "backends": ["mirage", "grounding_dino"],
            "note": "",
        }


def full_record() -> dict:
    return {
        "scene": {"background": "wooden table", "lighting": "soft natural light"},
        "reasoning": "lang: en | A red screwdriver and a metal bolt rest on a wooden table.",
        "objects": [
            {
                "id": 1,
                "name": "screwdriver",
                "score": 0.95,
                "bbox": [100, 120, 350, 420],
                "position": "left",
                "description": {"color": "red", "material": "metal and plastic"},
                "mask": [100, 120, 350, 120, 350, 420, 100, 420],
            },
            {
                "id": 2,
                "name": "bolt",
                "score": 0.81,
                "bbox": [400, 300, 500, 450],
                "position": "right",
                "description": {"color": "silver", "material": "metal"},
            },
        ],
        "text": [
            {"string": "M8", "bbox": [410, 310, 480, 360], "score": 0.72},
        ],
        "relations": [
            {"subject": 1, "predicate": "next_to", "object": 2},
        ],
    }


def analyze(record: dict | None = None, config: VisionConfig | None = None, **kwargs):
    backend = FakeBackend(record if record is not None else full_record())
    analyzer = VisionAnalyzer(config or make_config(), backend=backend)
    return analyzer, analyzer.analyze(make_image(), **kwargs), backend


def test_mirage_unit_bbox_converts_from_zero_to_one_thousand_to_pixels():
    _analyzer, result, _backend = analyze()
    screwdriver = result.objects[0]
    assert (screwdriver.bbox.x1, screwdriver.bbox.y1) == (20, 12)
    assert (screwdriver.bbox.x2, screwdriver.bbox.y2) == (70, 42)
    assert screwdriver.bbox_normalized == [0.1, 0.12, 0.35, 0.42]


def test_mirage_unit_object_attributes_confidence_and_ids_are_mapped():
    _analyzer, result, _backend = analyze()
    screwdriver = result.objects[0]
    assert screwdriver.id == "object_1"
    assert screwdriver.source_id == 1
    assert screwdriver.label == "screwdriver"
    assert screwdriver.confidence == 0.95
    assert screwdriver.attributes == {"color": "red", "material": "metal and plastic"}
    assert screwdriver.position == "left"


def test_mirage_unit_ocr_lines_are_mapped_with_boxes():
    _analyzer, result, _backend = analyze()
    assert len(result.text) == 1
    assert result.text[0].text == "M8"
    assert result.text[0].confidence == pytest.approx(0.72)
    assert result.text[0].bbox is not None


def test_mirage_unit_relationships_resolve_numeric_references_to_labels():
    _analyzer, result, _backend = analyze()
    assert len(result.relationships) == 1
    relation = result.relationships[0]
    assert relation.subject == "screwdriver"
    assert relation.object == "bolt"
    assert relation.predicate == "next_to"
    assert relation.description == "screwdriver next to bolt"


def test_mirage_unit_relationships_with_unknown_references_are_dropped():
    record = full_record()
    record["relations"] = [{"subject": 9, "predicate": "on", "object": 2}]
    _analyzer, result, _backend = analyze(record)
    assert result.relationships == []


def test_mirage_unit_missing_optional_fields_do_not_crash():
    _analyzer, result, _backend = analyze({})
    assert result.objects == []
    assert result.text == []
    assert result.relationships == []
    assert result.segmentation == []
    assert result.scene_summary == ""
    assert result.warnings


def test_mirage_unit_partial_objects_tolerate_missing_score_and_bbox():
    _analyzer, result, _backend = analyze({"objects": [{"name": "cup"}]})
    assert len(result.objects) == 1
    assert result.objects[0].confidence is None
    assert result.objects[0].bbox is None


def test_mirage_unit_low_confidence_objects_are_filtered_with_a_warning():
    record = {
        "objects": [
            {"id": 1, "name": "bolt", "score": 0.91, "bbox": [0, 0, 500, 500]},
            {"id": 2, "name": "ghost", "score": 0.2, "bbox": [0, 0, 500, 500]},
        ]
    }
    _analyzer, result, _backend = analyze(record, config=make_config(confidence_threshold=0.5))
    assert [obj.label for obj in result.objects] == ["bolt"]
    assert any("below MIRAGE_CONFIDENCE_THRESHOLD" in warning for warning in result.warnings)


def test_mirage_unit_segmentation_polygons_convert_to_pixels():
    record = {
        "objects": [
            {
                "id": 1,
                "name": "panel",
                "score": 0.9,
                "bbox": [0, 0, 1000, 1000],
                "mask": [0, 0, 1000, 0, 1000, 1000],
            }
        ]
    }
    _analyzer, result, _backend = analyze(record)
    assert len(result.segmentation) == 1
    polygon = result.segmentation[0].polygons[0]
    assert polygon[0] == [0, 0]
    assert polygon[1] == [200, 0]
    assert polygon[2] == [200, 100]


def test_mirage_unit_segmentation_can_be_disabled():
    _analyzer, result, _backend = analyze(config=make_config(include_segmentation=False))
    assert result.segmentation == []


def test_mirage_unit_summary_is_built_only_from_returned_fields():
    _analyzer, result, _backend = analyze()
    summary = result.scene_summary
    assert "A red screwdriver and a metal bolt rest on a wooden table." in summary
    assert "screwdriver (red, metal and plastic)" in summary
    assert "screwdriver next to bolt" in summary
    assert '"M8"' in summary


def test_mirage_unit_disabled_configuration_raises_model_unavailable():
    analyzer = VisionAnalyzer(make_config(enabled=False), backend=FakeBackend({}))
    with pytest.raises(ModelUnavailableError):
        analyzer.analyze(make_image())


def test_mirage_unit_inference_error_is_propagated():
    analyzer = VisionAnalyzer(
        make_config(), backend=FakeBackend(error=InferenceError("boom"))
    )
    with pytest.raises(InferenceError):
        analyzer.analyze(make_image())


def test_mirage_unit_backend_reuses_an_injected_model():
    class Model:
        def __init__(self):
            self.calls = 0

        def describe(self, image, **settings):
            self.calls += 1
            assert settings["sections"] == ["scene", "objects", "text", "relations", "reasoning"]
            assert "bbox" in settings["fields"]
            assert settings["conf"] == 0.5
            return {"objects": [{"name": "cup", "score": 0.9, "bbox": [0, 0, 10, 10]}]}

    model = Model()
    backend = MirageBackend(make_config(), model=model)
    first = backend.describe(make_image())
    second = backend.describe(make_image())
    assert model.calls == 2
    assert backend.is_loaded
    assert first.record["objects"][0]["name"] == "cup"
    assert second.record["objects"][0]["name"] == "cup"
    assert backend.status()["loaded"] is True


def test_mirage_unit_backend_status_is_lazy_without_loading():
    backend = MirageBackend(make_config())
    assert backend.is_loaded is False
    assert backend.status()["loaded"] is False


def test_mirage_unit_config_defaults_are_safe(monkeypatch):
    for name in [
        "MIRAGE_ENABLED", "PERCEPTION_BACKEND", "MIRAGE_CONFIDENCE_THRESHOLD",
        "MIRAGE_MAX_OBJECTS", "MIRAGE_LANGUAGE", "MIRAGE_MASK_FORMAT",
    ]:
        monkeypatch.delenv(name, raising=False)
    config = load_config()
    assert config.enabled is False
    assert config.backend == "mirage"
    assert config.confidence_threshold == 0.5
    assert config.language is None


def test_mirage_unit_config_accepts_documented_environment(monkeypatch):
    monkeypatch.setenv("MIRAGE_ENABLED", "true")
    monkeypatch.setenv("PERCEPTION_BACKEND", "grounding_dino")
    monkeypatch.setenv("MIRAGE_CONFIDENCE_THRESHOLD", "0.62")
    monkeypatch.setenv("MIRAGE_LANGUAGE", "de")
    config = load_config()
    assert config.enabled is True
    assert config.backend == "grounding_dino"
    assert config.confidence_threshold == pytest.approx(0.62)
    assert config.language == "de"


def test_mirage_unit_invalid_configuration_is_rejected(monkeypatch):
    monkeypatch.setenv("MIRAGE_CONFIDENCE_THRESHOLD", "2")
    with pytest.raises(ConfigurationError):
        load_config()
    monkeypatch.setenv("MIRAGE_CONFIDENCE_THRESHOLD", "0.5")
    monkeypatch.setenv("PERCEPTION_BACKEND", "magic")
    with pytest.raises(ConfigurationError):
        load_config()
    monkeypatch.setenv("PERCEPTION_BACKEND", "mirage")
    monkeypatch.setenv("MIRAGE_LANGUAGE", "xx")
    with pytest.raises(ConfigurationError):
        load_config()


def test_mirage_unit_grounding_dino_backend_preserves_existing_detector():
    class Detector:
        def detect(self, image):
            return DetectionResult(
                task_id="t1",
                status="success",
                image_width=200,
                image_height=100,
                detections=[
                    Detection(label="wrench", score=0.88, box=Box(x1=20, y1=10, x2=100, y2=60))
                ],
                model_id="grounding-dino-test",
                device="cpu",
                inference_ms=5.0,
            )

    backend = GroundingDinoBackend(make_config(), detector=Detector())
    analyzer = VisionAnalyzer(make_config(), backend=backend)
    result = analyzer.analyze(make_image(), backend="grounding_dino")
    assert result.backend == "grounding_dino"
    assert result.objects[0].label == "wrench"
    assert result.objects[0].bbox.x1 == 20
    assert result.objects[0].bbox.x2 == 100
    assert result.inference_ms >= 0


def test_mirage_unit_upload_validation_rejects_non_images():
    from edgegrip.perception.image_processor import ImageValidationError, load_image, validate_upload

    config = make_config()
    with pytest.raises(ImageValidationError):
        validate_upload(b"not an image", "image/png", "x.png", config)
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4)).save(buffer, format="PNG")
    with pytest.raises(ImageValidationError):
        load_image(buffer.getvalue(), config)

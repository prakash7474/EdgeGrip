# M1 — Industrial Tool Detection

M1 adds a Hugging Face Grounding DINO based tool detection module to EdgeGrip.
It is additive: Phase 1-4 pipeline, worker, MQTT topics and message formats are
unchanged.

## Model

- Primary model: `IDEA-Research/grounding-dino-base`
- Loader: `transformers.AutoProcessor` + `AutoModelForZeroShotObjectDetection`
- Thresholds: `DETECTION_THRESHOLD` (box) and `TEXT_THRESHOLD` (text)

## Environment variables

- `MODEL_ID` (default `IDEA-Research/grounding-dino-base`)
- `DETECTION_THRESHOLD` (default `0.30`)
- `TEXT_THRESHOLD` (default `0.25`)
- `DEVICE` (`auto`, `cpu`, `cuda`; default `auto`)
- `CAMERA_INDEX` (default `0`)
- `CAMERA_ENABLED` (default `false`)
- `MAX_UPLOAD_MB` (default `10`)
- `MIN_IMAGE_DIMENSION`, `MAX_IMAGE_DIMENSION`
- `MAX_PROMPTS`, `MAX_PROMPT_LENGTH`
- `ANNOTATED_OUTPUT_DIR` (default `outputs/annotated`)
- `ALLOWED_PROMPTS`, `DEFAULT_PROMPTS` (comma separated)
- `PERCEPTION_HOST`, `PERCEPTION_PORT`

## Install

CPU:

```bash
python -m venv .venv
.venv/Scripts/python -m pip install torch --index-url https://download.pytorch.org/whl/cpu
.venv/Scripts/python -m pip install -r requirements-perception.txt
```

GPU (example, CUDA 12.8 wheels):

```bash
python -m venv .venv
.venv/Scripts/python -m pip install torch --index-url https://download.pytorch.org/whl/cu128
.venv/Scripts/python -m pip install -r requirements-perception.txt
```

## Run service

```bash
python -m perception  # or python -m edgegrip.perception
```

## API

- `GET /health`
- `POST /api/v1/perception/detect` (multipart `file`, optional `prompt`/`prompts`, `threshold`, `text_threshold`, `task_id`)

## CLI

```bash
python -m edgegrip.perception.cli detect sample_images/screwdriver.jpg --annotate
```

## Tests

```bash
python -m pytest tests/perception -q -m "not real_model"
RUN_REAL_MODEL=1 python -m pytest tests/perception/test_real_model.py -q
```

## Benchmark

```bash
python tools/benchmark_perception.py --image sample_images/screwdriver.jpg --requests 20
```

## Limitations

- Grounding DINO scores are not calibrated probabilities.
- No SAM 2, grasp planning or robot movement in M1.
- Real model tests require torch/transformers and network/model cache.
- In this workspace torch DLLs are blocked by an Application Control policy, so
  real inference could not be executed; see `M1_TEST_RESULTS.md`.

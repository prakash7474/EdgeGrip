![Robotic Hand banner](banner.svg)

# Robotic Hand — Edge/Cloud AI Pipeline

![License](https://img.shields.io/badge/license-MIT-blue)
![Python](https://img.shields.io/badge/python-3.10%2B-3776AB)
![Platform](https://img.shields.io/badge/platform-edge%20%2B%20cloud-6B7280)
![Offline tests](https://img.shields.io/badge/offline%20tests-333%20passed%20%C2%B7%2019%20skipped-2F855A)

EdgeGrip is a reference implementation of an edge/cloud AI pipeline for a
robotic hand. Motor control and safety stops stay local. The perception and
decision step runs on whichever compute is available: an on-site GPU when the
factory has one, or a rented cloud GPU when it does not.

A durable MQTT path connects the two sides, so a network drop does not lose
work in the failure modes that were tested. The repository covers camera
capture, a SQLite outbox, Mosquitto delivery, multi-provider routing,
conflict-safe claims, a robot-side decision gate and a serial actuator
protocol. Optional modules add a local console, provider and model registries,
a decision tree cascade, a contextual bandit, SSH fleet management, Mirage
vision, Robot Lab and Simulation V2.

The firmware and the physical hand remain untested.

## Highlights

- **Durable delivery.** A frame is written to a SQLite outbox as `pending`
  before it is published over MQTT QoS 1. The worker deduplicates by `task_id`.
- **Safe decisions.** The router checks provider health, respects a circuit
  breaker, prefers the lowest recent latency and fails over within the task
  deadline.
- **Conflict-safe actuation.** Results use `INSERT … ON CONFLICT DO NOTHING`,
  and the robot gate applies a decision only if it is fresh and not already
  applied.
- **Pluggable providers.** Built-in adapters for edgegrip HTTP, SageMaker,
  Azure ML and Vertex AI, with environment-referenced credentials and a
  local-first router.
- **Local console.** One FastAPI dashboard with no build step and no CDN. It
  covers Home, Providers, Fleet, Vision Intelligence, Models, Robot Lab,
  Decisions, Decision tree, Savings, Routing, Runs and faults, Evidence,
  Alerts, Reports, Settings and Help.
- **Optional vision and simulation.** Grounding DINO tool detection, Mirage
  on-device vision, a six-axis Simulation V2 and a perception-to-pick pipeline
  in Robot Lab.
- **Honest status.** Every measurement is labelled with the environment that
  produced it, and untested paths are named.

## Table of Contents

- [Quickstart](#quickstart)
  - [Prerequisites](#prerequisites)
  - [Install on Linux, macOS or WSL](#install-on-linux-macos-or-wsl)
  - [Install on Windows PowerShell](#install-on-windows-powershell)
  - [Run the UI](#run-the-ui)
  - [Optional mock inference server](#optional-mock-inference-server)
  - [Run the tests](#run-the-tests)
  - [Test the UI](#test-the-ui)
- [Architecture](#architecture)
- [Project structure](#project-structure)
- [Local console](#local-console)
- [Capabilities](#capabilities)
  - [Perception — tool detection (M1)](#perception--tool-detection-m1)
  - [Mirage — on-device vision intelligence](#mirage--on-device-vision-intelligence)
  - [Robot Lab — perception-driven simulated picking](#robot-lab--perception-driven-simulated-picking)
  - [Simulation V2 (PyBullet)](#simulation-v2-pybullet)
  - [Custom classifier (Phase 6)](#custom-classifier-phase-6)
  - [Provider registry and adapters (Phase 7)](#provider-registry-and-adapters-phase-7)
  - [Model registry, decision log, cascade and bandit (Phase 8)](#model-registry-decision-log-cascade-and-bandit-phase-8)
  - [SSH fleet and one-click deploy (Phase 10)](#ssh-fleet-and-one-click-deploy-phase-10)
- [Project status](#project-status)
- [Test status](#test-status)
- [Measured results](#measured-results)
- [Claims audit](#claims-audit)
- [Known limitations](#known-limitations)
- [Documentation](#documentation)
- [License](#license)

## Quickstart

Run these commands from the repository root.

### Prerequisites

- Python 3.10 or newer. CI uses Python 3.12; this workspace also ran the suite
  on Python 3.14.4.
- No camera, broker, Docker, cloud account or API token is needed for the
  offline demo and the offline tests.

### Install on Linux, macOS or WSL

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements-test.txt
python -m pip install --no-deps -e .
cp .env.example .env
```

### Install on Windows PowerShell

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-test.txt
python -m pip install --no-deps -e .
Copy-Item .env.example .env
```

If PowerShell blocks activation, run `.\.venv\Scripts\python.exe` directly
instead of `python`.

`requirements-test.txt` installs the runtime packages and the pinned test stack
(`fastapi`, `starlette`, `httpx2` and `pytest`). The editable install makes
`edgegrip` importable when `python -m ui` starts the console and its child
processes. For runtime only, use `requirements.txt` and still run
`python -m pip install --no-deps -e .`.

### Run the UI

```bash
python -m ui --demo --port 8080
```

Open <http://127.0.0.1:8080>. Demo mode uses synthetic data. It needs no
camera, broker, Docker, cloud account or API token. Check the running server:

```bash
curl http://127.0.0.1:8080/healthz
curl http://127.0.0.1:8080/api/session
```

All screens are in the left navigation: Home, Providers, Fleet, Vision
Intelligence, Models, Robot Lab, Decisions, Decision tree, Savings, Routing,
Runs and faults, Evidence, Alerts, Reports, Settings and Help. Live artifacts,
read-only mode and remote bind rules are in [Local console](#local-console) and
[docs/UI.md](docs/UI.md).

### Optional mock inference server

```bash
python -m edgegrip.inference.mock_server --port 8000
# check: http://127.0.0.1:8000/health
```

On Windows PowerShell, use `Invoke-WebRequest -UseBasicParsing URL` instead of
`curl`. The health response is:

```json
{"status":"ok","model":"mock-vit-b16","known_images":3}
```

### Run the tests

Run the full offline suite from the repository root:

```bash
SKIP_PHASE2_DOCKER_TESTS=1 python -m pytest -q -m "not real_model and not pybullet"
```

Docker broker, real-model and hardware tests are documented in
[docs/TESTING.md](docs/TESTING.md). Those tests skip when their environment is
not available.

### Test the UI

The UI tests start Uvicorn in-process on a loopback port and use HTTP requests.
They need no browser, camera, broker or cloud account. Run them from the
repository root:

```bash
SKIP_PHASE2_DOCKER_TESTS=1 python -m pytest \
  tests/application \
  tests/test_ui_dashboard.py \
  tests/test_ui_live_source.py \
  tests/phase9/test_tc9_console.py \
  tests/phase10/test_tc10_ui.py \
  tests/robot_lab/test_tc_rl_ui.py \
  tests/vision \
  -q
```

On Windows PowerShell, set the skip variable first and put the pytest command
on one line:

```powershell
$env:SKIP_PHASE2_DOCKER_TESTS = "1"
python -m pytest tests/application tests/test_ui_dashboard.py tests/test_ui_live_source.py tests/phase9/test_tc9_console.py tests/phase10/test_tc10_ui.py tests/robot_lab/test_tc_rl_ui.py tests/vision -q
```

The UI tests cover the demo banner, Home, Providers, Models, Decisions, Robot
Lab screen, Fleet screen, Vision endpoints, CSRF/Origin/Host checks, read-only
mode, secret hygiene and the application lifecycle. The two Playwright
screenshot tests skip with a reason when Playwright is not installed. All
other tests in the command above run offline.

## Architecture

![Architecture diagram](docs/assets/architecture-diagram.svg)

A frame is captured on the edge, written to a SQLite outbox as `pending`
*before* it is published, and sent over MQTT QoS 1. The worker deduplicates by
`task_id` and asks the router for a decision. The router checks provider
health, respects a circuit breaker, prefers the lowest recent latency, and
fails over sequentially within the task deadline. Results are claimed with
`INSERT … ON CONFLICT DO NOTHING`, so the first valid writer wins. The robot
gate applies a decision only if it is not already applied, the deadline has
not passed, and no newer frame has been decided. Otherwise it falls back to a
safe default. A configurable policy maps the decision to at most one actuator
action, claimed in `actuation_log` before anything is sent.

The application layer in `src/edgegrip/application/` is the composition root.
It loads settings from the environment, wires core services, owns startup and
shutdown order, and attaches the lifecycle to FastAPI. The M1 core contracts
live in `src/edgegrip/core/`.

More detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Project structure

```text
.
├── src/edgegrip/
│   ├── core/           # M1 shared config, logging, exceptions, events, interfaces
│   ├── application/    # M2 composition root, settings and lifecycle
│   ├── capture/        # camera capture
│   ├── delivery/       # SQLite outbox, MQTT publisher, delivery config
│   ├── inference/      # inference client, mock server, real server
│   ├── routing/        # router and contextual bandit
│   ├── conflict/       # claim store and conflict handling
│   ├── actuator/       # robot decision gate, policy and serial actuator
│   ├── providers/      # provider registry and adapters
│   ├── models/         # pinned model registry
│   ├── decisions/      # decision log and tree cascade
│   ├── perception/     # M1 Grounding DINO tool detection
│   ├── vision/         # Mirage vision backend and analyzer
│   ├── robot_lab/      # perception-driven simulated pick pipeline
│   ├── simulation/     # Simulation V2: six-axis arm, planning, PyBullet
│   ├── fleet/          # SSH machines, monitoring and deploy runbook
│   ├── monitoring/     # router telemetry
│   └── runtime/        # live pipeline entry point
├── ui/                 # FastAPI console back end and static front end
├── tests/              # offline, broker, hardware, cloud and UI tests
├── docs/               # architecture, UI, security, fleet, module and test docs
├── config/             # example JSON configuration files
├── tools/              # dataset capture/split and perception benchmark scripts
├── training/           # classifier training and evaluation
├── hardware/           # firmware sketch (untested) and hardware notes
├── benchmarks/         # router overhead benchmarks
├── scripts/            # documentation check and diagnostics
├── requirements*.txt   # runtime, test and optional module dependencies
├── providers.yaml      # example provider registry
└── docker-compose.yml  # local Mosquitto broker
```

## Local console

![EdgeGrip console Home screen](docs/screenshots/home.png)

The screenshot shows the demo console with synthetic data. It was taken before
the Fleet, Vision Intelligence and Robot Lab screens were added. More demo
screenshots are in [`docs/screenshots/`](docs/screenshots/).

```bash
# Demo data: no camera, broker, Docker or cloud endpoint
python -m ui --demo --port 8080

# Read the latest logs/live run artifacts read-only
python -m ui --port 8080

# Refuse every write, for a view-only kiosk
python -m ui --read-only --port 8080

# Non-loopback bind needs the flag, API_TOKEN and an accepted Host name
API_TOKEN="$(python -c "import secrets; print(secrets.token_urlsafe(32))")" \
  python -m ui --host 0.0.0.0 --allow-remote --allowed-host edge-console.local --port 8080
```

The console is one FastAPI page with left-hand navigation and plain
HTML/CSS/JS. Charts are drawn with canvas and there are no CDN requests, so it
works offline. The navigation exposes Home, Providers, Fleet, Vision
Intelligence, Models, Robot Lab, Decisions, Decision tree, Savings, Routing,
Runs and faults, Evidence, Alerts, Reports, Settings and Help. Demo mode shows
a synthetic-data banner. Missing artifacts show `insufficient data` with a
next step instead of a guessed value.

Home has a getting-started checklist driven by real state (broker, healthy
provider, model pin, test run, recorded results), each with a link or a
one-click demo run. It also shows providers, outbox depth, counts and latency
p50/p95/p99, each with a `source:` line. Providers supports add/edit/remove,
test connection and a two-step wizard that only accepts environment variable
names. Models shows pins, per-version SHA-256 verification and provider version
matches, with a confirmation-gated rollback. Decisions supports filters, a
detail drawer and outcome labelling with <kbd>1</kbd>/<kbd>2</kbd>/<kbd>3</kbd>.

Unsafe requests need a CSRF token. The CLI enforces it on every `POST`,
`PUT` and `DELETE`; browser-originated requests also get Host and Origin
validation. Every write attempt is appended to `logs/ui/ui_audit.jsonl`.
`--read-only` refuses every write. The temporary live controls on Home keep
the Phase 7 run start/stop, mock-fault and software-stop functions reachable;
the software stop remains labelled **not an emergency stop**.

Read [docs/UI.md](docs/UI.md) for the API, data sources and security notes.
Run the UI tests with the commands in [Test the UI](#test-the-ui).

## Capabilities

### Perception — tool detection (M1)

M1 adds an optional, modular tool-detection service built on Hugging Face
Grounding DINO (`IDEA-Research/grounding-dino-base`). It does not change the
Phase 1–4 pipeline, worker, MQTT topics or message formats, and it does not
perform any physical motor control.

- Model selection: `MODEL_ID` (default `IDEA-Research/grounding-dino-base`),
  loaded once at first request via `AutoProcessor` +
  `AutoModelForZeroShotObjectDetection`.
- Architecture: `src/edgegrip/perception/` (config, model loader, detector,
  camera, image processor, visualizer, schemas, FastAPI service). A top-level
  `perception/` shim re-exports the same API.
- Installation: see [docs/perception/M1_TOOL_DETECTION.md](docs/perception/M1_TOOL_DETECTION.md)
  and `requirements-perception.txt` (CPU and CUDA installs documented separately).
- Environment variables: `MODEL_ID`, `DETECTION_THRESHOLD`, `TEXT_THRESHOLD`,
  `DEVICE`, `CAMERA_INDEX`, `CAMERA_ENABLED`, `MAX_UPLOAD_MB`, and others.
- Camera setup: OpenCV, `CAMERA_ENABLED=false` by default; file fallback via
  `CameraCapture.load_image_file`.
- API: `GET /health`, `POST /api/v1/perception/detect`.
- CLI: `python -m edgegrip.perception.cli detect image.jpg --annotate`.
- Tests: `python -m pytest tests/perception -q -m "not real_model"` (offline,
  mocked). Real model tests:
  `RUN_REAL_MODEL=1 python -m pytest tests/perception/test_real_model.py`.
- Benchmark:
  `python tools/benchmark_perception.py --image ... --requests 20` (records
  model load separately from inference).

Image upload example:

```bash
curl -F "file=@sample_images/screwdriver.jpg" -F "prompt=screwdriver" \
  http://127.0.0.1:8001/api/v1/perception/detect
```

Current limitations: Grounding DINO scores are not calibrated probabilities;
M1 has no SAM 2, grasp planning, calibration or robot movement. Real inference
was not executed in this workspace (torch DLLs are blocked by an Application
Control policy). See [docs/perception/M1_TEST_RESULTS.md](docs/perception/M1_TEST_RESULTS.md).

### Mirage — on-device vision intelligence

Mirage is Cactus Compute's 51.3M-parameter vision model (about 21.6 MB at
2-bit). It runs locally through the Cactus CPU engine and returns one
structured record: scene, open-vocabulary objects with boxes and attributes,
OCR, relations and segmentation masks. There is no paid cloud API and no API
key for local inference.

The console gets a **Vision Intelligence** screen (`#/vision`) that uploads an
image or captures the current camera frame, runs Mirage, and shows the summary,
objects, confidence, attributes, OCR, relationships, masks, bounding boxes and
inference time. The screen is perception only; nothing it produces is sent to a
robot or actuator.

#### Install and enable

```bash
pip install -r requirements-vision.txt      # cactus-compute>=4.3,<5
```

The first `cactus.Mirage()` call downloads the engine and `mirage.cact` into
`~/.cache/cactus` (pinned, SHA-256 checked by the SDK). Later calls reuse the
cache. Mirage uses the CPU engine; CUDA is not used, and no GPU claim is made.

Add to `.env` (or export the variables):

```dotenv
MIRAGE_ENABLED=true
PERCEPTION_BACKEND=mirage
MIRAGE_CONFIDENCE_THRESHOLD=0.50
# Optional:
# MIRAGE_MAX_OBJECTS=32
# MIRAGE_MAX_TEXT_LINES=32
# MIRAGE_MASK_FORMAT=polygons
# MIRAGE_SEGMENTATION=true
# MIRAGE_LANGUAGE=en
# MIRAGE_WEIGHTS_PATH=C:/models/mirage.cact
```

`MIRAGE_ENABLED=false` (the default) leaves the rest of EdgeGrip unchanged and
makes `/api/vision/analyze` return `503`. `PERCEPTION_BACKEND=grounding_dino`
selects the existing M1 detector instead; both providers are always listed in
`/api/vision/status`.

#### Upload and analyze

```bash
python -m ui --port 8080
# open http://127.0.0.1:8080/#/vision
```

Choose a JPEG/PNG/WebP/BMP, or capture with either camera path:

- **Capture server frame** reads the same `/stream/frame` the Home screen
  already uses (no browser permission prompt).
- **Use browser camera** opens a local `getUserMedia` preview, and **Take
  photo** captures the current frame into the same analysis flow. This needs a
  secure context (localhost or HTTPS); camera tracks are stopped when you stop
  the preview, clear the image, leave the screen or close the page. Nothing is
  recorded or uploaded until you click Analyze.

Then click **Analyze image**. The preview is drawn with an SVG overlay; click
an object row to highlight its box and inspect its attributes. The mask
checkbox toggles segmentation overlays.

Command line:

```bash
MIRAGE_ENABLED=true python -m edgegrip.vision status
MIRAGE_ENABLED=true python -m edgegrip.vision analyze images/cat.jpg
MIRAGE_ENABLED=true python -m edgegrip.vision analyze images/cat.jpg --summary-only
```

HTTP (raw image body, not multipart; the console's normal CSRF/token/read-only
gate applies):

```bash
curl --data-binary @images/cat.jpg \
  -H "Content-Type: image/jpeg" -H "X-Image-Name: cat.jpg" \
  http://127.0.0.1:8080/api/vision/analyze

curl "http://127.0.0.1:8080/api/vision/analyze?backend=grounding_dino" \
  --data-binary @images/cat.jpg -H "Content-Type: image/jpeg"
```

#### Response

Mirage's boxes use a 0-1000 scale on each image axis. The API returns both the
converted pixel box (for drawing) and the 0-1 normalized box. This example is
illustrative of the shape; values come from the model, not a fixture.

```json
{
  "status": "success",
  "model": "mirage",
  "backend": "mirage",
  "scene_summary": "A red screwdriver and a metal bolt rest on a wooden table. Objects: screwdriver (red, metal and plastic), bolt (silver, metal). Relationships: screwdriver next to bolt. Visible text: \"M8\".",
  "scene": {"background": "wooden table", "lighting": "soft natural light"},
  "objects": [
    {
      "id": "object_1",
      "label": "screwdriver",
      "source_id": 1,
      "confidence": 0.95,
      "bbox": {"x1": 20, "y1": 12, "x2": 70, "y2": 42},
      "bbox_normalized": [0.1, 0.12, 0.35, 0.42],
      "attributes": {"color": "red", "material": "metal and plastic"},
      "position": "left",
      "description": null
    }
  ],
  "text": [
    {"id": "text_1", "text": "M8", "confidence": 0.72, "bbox": {"x1": 82, "y1": 31, "x2": 96, "y2": 36}, "bbox_normalized": [0.41, 0.31, 0.48, 0.36]}
  ],
  "relationships": [
    {"subject": "screwdriver", "predicate": "next_to", "object": "bolt", "description": "screwdriver next to bolt"}
  ],
  "segmentation": [
    {"object_id": "object_1", "label": "screwdriver", "format": "polygons", "polygons": [[[20, 12], [70, 12], [70, 42]]]}
  ],
  "image": {"width": 200, "height": 100, "filename": "cat.jpg"},
  "model_info": {"name": "mirage", "backend": "mirage", "device": "cpu", "loaded": true, "load_time_ms": 812.4},
  "inference_ms": 0,
  "process_memory_mb": null,
  "warnings": []
}
```

#### How it fits the existing pipeline

```text
image upload / camera frame
        ↓  existing upload validation (size, type, dimensions)
   MirageBackend (cactus.Mirage, loaded once and reused)
        ↓  raw 0-1000 record
VisionAnalyzer (normalise, filter, convert boxes and masks)
        ↓  VisionResponse
console API and UI
```

The existing M1 Grounding DINO detector is unchanged and selectable as
`grounding_dino`. Summaries and labels are display data; they never map to
motor commands. Any future use of perception in a robot task must still pass
through the existing `ActuationGrip` decision gate and claim-before-send logic.

#### Tests

```bash
python -m pytest tests/vision -q              # mocked Mirage, offline
RUN_REAL_MIRAGE=1 python -m pytest tests/vision/test_vision_real.py -v -m real_model
```

#### Limitations

- **Real inference was not executed in this workspace.** `cactus-compute 4.3.1`
  installed and the call signature was verified against the SDK source, but the
  Cactus engine binary was blocked by this machine's Application Control policy
  (`WinError 4551`). The real-model test is therefore skipped, and no local
  latency, memory or accuracy number is claimed here.
- **CPU only.** Mirage uses the Cactus CPU engine; this integration does not
  use CUDA and makes no GPU-acceleration claim.
- **Scores are detection scores, not calibrated probabilities.** The confidence
  threshold is a filter, not a safety guarantee. Mirage can miss objects or
  misread text.
- **OCR is Latin script only.** Text is returned as model strings; the SDK does
  not provide per-character confidence.
- **Segmentation can be absent or partial.** Masks are drawn only when the
  model returns them, and the selected mask format may not include every
  object. Masks are overlays, not measurements.
- **The summary is generated text.** It is composed from Mirage's returned
  scene, objects, relations and text, but it can still contain mistakes in the
  same way the model's own description can.
- **Two independent camera paths.** **Capture server frame** reuses the
  console's existing `/stream/frame` (the server-side camera). **Use browser
  camera** uses `getUserMedia`, needs localhost/HTTPS and the user's permission,
  and stops its tracks on stop/clear/route change/pagehide. It captures a still
  only; it does not record audio or video, and the still is not uploaded until
  Analyze is clicked.
- **A very large image is rejected,** not silently downscaled, when it exceeds
  `MIRAGE_MAX_IMAGE_DIMENSION` or `MIRAGE_MAX_UPLOAD_MB`.

### Robot Lab — perception-driven simulated picking

Robot Lab is a simulation-only front end for **Simulation V2**, the single
authoritative simulation package (`src/edgegrip/simulation/`). A custom
six-axis EdgeGrip Industrial Arm V2 with interchangeable parallel-jaw and
adaptive three-finger grippers observes a workbench, detects tools with the M1
perception stack (or a labelled mock), selects one target deterministically,
plans a grasp and a collision-checked joint path, executes it in PyBullet (or
an offline mock backend) and verifies contact and lift. It never commands
physical hardware, never uses simulator ground truth for perception or motion,
and does not change Phase 1–9.

- Screen: **Robot Lab** (`#/robot-lab`) in the existing dashboard; robot and
  safety controls left, simulated view and task controls centre, camera and
  object inventory right, task timeline and latency at the bottom.
- Engine: `src/edgegrip/robot_lab/` (config, perception adapters, calibration,
  tracking, inventory, decision engine, grasp, motion, safety, task store,
  backend, API). Docs: [`docs/robot_lab/`](docs/robot_lab/).
- Modes (`ROBOT_LAB_*` env vars): `ROBOT_LAB_PERCEPTION=mock|grounding_dino|simulator_rgb`,
  `ROBOT_LAB_BACKEND=auto|pybullet|mock`,
  `ROBOT_LAB_AUTONOMY=OBSERVE_ONLY|PLAN_ONLY|ASSISTED|AUTO_SIMULATION`
  (default `OBSERVE_ONLY`). Motion requires `PLAN_ONLY` or higher; execution
  requires `ASSISTED` with approval or `AUTO_SIMULATION`.
- Run: `python -m ui --port 8080`, open `http://127.0.0.1:8080/#/robot-lab`.
  With PyBullet installed the camera render and motion use physics; otherwise
  the dashboard uses the deterministic mock backend and says so.
- Demo: **Run perception** → instruction `Pick the screwdriver.` →
  **Create task** → **Plan grasp** → **Approve + execute**. The bottom timeline
  shows state transitions, contacts and the measured lift.
- API: `GET /api/robot-lab/status|scene|frame|objects|tasks|telemetry`,
  `POST /api/robot-lab/perception/run|tasks|tasks/{id}/plan|tasks/{id}/execute|joints|tool|tool/detach|gripper|stop|pause|resume|clear-estop|reset|mode`.
  See [docs/robot_lab/API.md](docs/robot_lab/API.md).
- Tests: `python -m pytest tests/robot_lab -q -m "not pybullet"` (31 offline
  tests, mock backend, no model download). Two additional PyBullet integration
  tests are marked `pybullet` and skip when the package cannot import.
- Honest limits: the six-axis arm, grippers and 2 kg payload target are
  simulation models, not validated hardware; the 2 kg figure is checked only
  by a static torque estimate in the simulator (see `payload_validated` in
  `GET /api/robot-lab/status`) and has no physical payload test. Link inertias
  and friction values are plausible placeholders. RGB-only perception gives
  table-plane coordinates, not depth; tool heights and handle widths are
  catalog priors; a simulated lift is not evidence of a real grasp. In this
  Windows workspace `pybullet` is installed but its DLL is blocked by the
  machine Application Control policy, so the PyBullet backend was not executed
  here; the offline mock backend and pure-Python simulation tests were run.
  See [docs/robot_lab/TEST_RESULTS.md](docs/robot_lab/TEST_RESULTS.md) and
  [docs/simulation/README.md](docs/simulation/README.md).

### Simulation V2 (PyBullet)

`src/edgegrip/simulation/` is the single authoritative simulation for
EdgeGrip. The legacy `edgegrip_sim/` prototype, the `panda_sim/` 7-DOF model
and the standalone `EdgeGrip-PyBullet-Sim/` and
`EdgeGrip_Simulation_V2_PyBullet/` copies were removed.

- Robot: custom **6-DOF EdgeGrip Industrial Arm V2** URDF (visual and
  collision geometry separate), joint limits, effort/velocity limits and
  inertia blocks; 2 kg payload target (design target, not physically
  validated).
- Tools: parallel-jaw gripper and adaptive three-finger gripper with a tool
  changer; workcell table, back rail, divider, box/cylinder objects and URDF
  objects; RGB-D camera; controls, safety, trajectory, RRT-Connect and
  Cartesian planning, IK/FK and collision checking.
- Interfaces: `python -m edgegrip.simulation` CLI, Robot Lab backend and API
  (`/api/robot-lab/*`), dashboard screen `#/robot-lab`. No `/api/panda/*`
  routes or Panda screen remain.
- Install: `pip install -r requirements-simulation.txt` (`pybullet` is
  optional for the offline tests; the engine needs it at runtime).
- Run headless: `python -m edgegrip.simulation --headless --steps 240 --json`
  (add `--gripper three_finger` or `--pick-and-place`).
- Tests: `python -m pytest tests/simulation -q -m "not pybullet"` (offline
  model, FK/IK, planning, collision, gripper, camera, API and UI tests).
  PyBullet tests are marked `pybullet` and skip when the package cannot
  import. `tests/robot_lab` runs the perception-to-pick pipeline offline.
- Docs: [docs/simulation/README.md](docs/simulation/README.md) and
  [`docs/robot_lab/`](docs/robot_lab/).

### Custom classifier (Phase 6)

Phase 6 is optional tooling around the same edge/cloud contract. It does not
change Phase 1–5 behavior, and `TASK` defaults to `detection`.

1. **Capture** one class at a time from a webcam. Each photo is stored as
   `data/<class>/<session>_<n>.jpg`; the preview shows the live count for every
   class. `data/` is gitignored, so photos are never committed.

   ```bash
   python tools/capture_dataset.py bolt session01
   python tools/capture_dataset.py nut session02 --max-images 40
   ```

2. **Split by session**, never by random file. The manifest is validated before
   it is written; duplicate paths, a session in two splits, a class below the
   minimum, or fewer than three sessions per class all fail the command.

   ```bash
   python tools/split_dataset.py --data-dir data --manifest data/manifest.csv
   ```

3. **Fine-tune** a small pretrained classifier (`microsoft/resnet-18` in the
   example config). `metrics.csv` gets one row per epoch, early stopping watches
   validation, and only the best checkpoint is kept. The test split is not read
   by training. A CPU smoke test runs one epoch on a tiny subset.

   ```bash
   pip install -r requirements-training.txt
   python -m training.train --config config/train.classification.json --smoke
   python -m training.train --config config/train.classification.json
   ```

4. **Evaluate once** on the locked test split. This writes the accuracy,
   per-class precision/recall, confusion-matrix PNG and misclassified files into
   [docs/model_card.md](docs/model_card.md).

   ```bash
   python -m training.evaluate \
     --checkpoint training/runs/classifier/best \
     --manifest data/manifest.csv --data-dir data
   ```

5. **Serve classification** with the same contract used by the pipeline:
   `prediction`, `score`, `server_inference_ms` and the `X-Task-Id` echo. A top
   score below `CLASSIFICATION_THRESHOLD` (default `0.5`) returns
   `prediction: "unknown"`. Detection is unchanged and still the default.

   ```bash
   TASK=classification MODEL_ID=microsoft/resnet-18 \
     API_TOKEN=replace-with-a-real-token python -m edgegrip.inference.real_server --port 8001
   ```

   `config/policy.classification.example.json` maps the example labels (`bolt`,
   `nut`, `washer`) and defaults to `hold`, so `unknown` or a low score sends
   nothing. Load it with `ACTUATION_POLICY_PATH`.

No dataset, training run or evaluation was produced in this repository. The
model card therefore reports no accuracy. Any number you see there in the
future came from a specific local dataset, not from this README.

### Provider registry and adapters (Phase 7)

The router can now be built from `providers.yaml` instead of a comma-separated
URL list. The registry is opt-in: set `PROVIDERS_CONFIG` (or build the router
through `edgegrip.providers.manager.ProviderManager`) and Phase 1–6 behavior is
unchanged.

```yaml
version: 1
providers:
  - id: office-edge
    type: edgegrip_http          # edgegrip_http | sagemaker | azureml | vertex
    url: https://office-edge.example.ts.net/predict
    auth:
      type: static_token         # secret_env names an env var, never a value
      secret_env: EDGEGRIP_OFFICE_TOKEN
    tags: [local]                 # local | cloud
    priority: 10
    region: office
    local_only_ok: true
    cost_weight: 1.0
```

```bash
# Validate the file (a bad inline secret is rejected, not ignored)
python -c "from edgegrip.providers.registry import load_registry; print(load_registry('providers.yaml').public())"

# Send a live run through the registry instead of --endpoints
PROVIDERS_CONFIG=providers.yaml python edgegrip.runtime.live_run.py --duration 30 --fps 1 --source images
```

Provider adapters put the task id in the request body and require it in the
response body; a missing or different id is rejected. `local_only` tasks are
filtered to local-tagged providers before any network call, and fall to the
safe-default path if none is healthy. Healthy local providers are preferred,
then cost-weighted EWMA latency; cloud is a fallback for normal tasks. `401`
and `403` are reported as AUTH_FAILURE with an alert and an open circuit;
`429` backs off before failover. Cloud SDKs are optional extras in
`requirements-providers.txt` and are imported lazily.

Full setup, least-privilege IAM/roles, Tailscale office-server setup and TLS
options: [docs/PROVIDERS.md](docs/PROVIDERS.md). Secret handling and rotation:
[docs/SECURITY.md](docs/SECURITY.md).

### Model registry, decision log, cascade and bandit (Phase 8)

Phase 8 is additive. Phase 1–7 routers keep their behavior unless a model pin,
a decision log or a bandit is configured explicitly.

**Pinned `edgegrip.models`.** `models/manifest.json` lists each model version
with its SHA-256, task, labels, input size and threshold, and `pins` names the
version a server must use. A server pulls that pinned artifact into a local
store and verifies the hash before exposing it. Only `.safetensors` is accepted;
pickle formats (`.pkl`, `.joblib`, `.pt`, `.bin`, …) are refused before a copy.
A pinned-version provider filter can be passed to the existing router, so a
provider reporting the wrong model version is skipped.

```bash
python -m edgegrip.models.registry status
python -m edgegrip.models.registry pull --model-id gripper-classifier --dest local_models
python -m edgegrip.models.registry rollback --model-id gripper-classifier
```

`LoadedModel.health()` and `edgegrip.models.registry.build_health_app()` report
`model_id`, `version`, `sha256` and `hash_verified` on `/health`.

**Decision log.** `decisions/log.py` stores each task with task id, timestamp,
model/tree version, decider (`rule|tree|agent`), leaf id, structured features,
action, confidence, gate result, latency, tokens, cost, outcome and
explanation. Frames are hashed by default, never stored whole. Small JPEG
thumbnails are opt-in and are pruned sooner than the rows.

**Tree cascade.** `decisions/tree.py` trains a scikit-learn
`DecisionTreeClassifier` from the log using only structured features and only
`success` or audited `unknown` rows, with a time-ordered split. It exports text
rules and saves the tree as safetensors plus JSON metadata.

Leaf evidence comes from the **validation split only**: the trainer counts how
many held-out rows reached a leaf and how many it classified correctly, then
gates on the 95% Wilson lower bound of that accuracy. A pure leaf with three
validation rows has a bound near 0.44 and escalates; a pure leaf with several
hundred has a bound above 0.97 and may act. Per-action thresholds set
`min_purity` and `min_samples` (`grip` is stricter).

The cascade also escalates **novel inputs**: any structured feature outside the
training dataset's min/max range, a predicted label that is not in the
artifact's declared label set, or a top score below the lowest score seen in
training. Both the tree and the agent path go through the existing
`ActuationGrip`, so the Phase 4 gate and the claim-before-send actuation row
still apply. Shadow mode lets the tree predict while the agent acts. Audit
sampling draws a random, seeded fraction of tree-handled tasks for the agent and
stores that fact in its own `audit_sampled` column, next to `audited`.
Excessive disagreement disables the tree automatically. `retrain_tree` merges
the dataset snapshot saved with the artifact into the new log rows and reports
accuracy on the audited rows.

```bash
python -m edgegrip.decisions.tree train --log decisions.db \
  --config config/tree.example.json --out trees/v1
python -m edgegrip.decisions.tree export --tree trees/v1
python -m edgegrip.decisions.tree savings --log decisions.db
```

The savings report uses only measured audit rows: it averages the agent tokens
and cost recorded on audited tree-handled tasks, multiplies by the tree-handled
tasks that did not call the agent, and reports the dataset dates. With no audit
it reports zeros and `insufficient_data: true` rather than inventing a number.

**Bandit `edgegrip.routing`.** `routing/bandit.py` implements epsilon-greedy and
Thompson sampling over healthy providers, with reward
`-latency_weight*latency_ms - cost_weight*cost - failure_penalty`. The three
weights are configuration with fixed units: reward per millisecond, reward per
cost unit and reward per failed attempt (`BanditConfig.to_mapping()` exports
those units). Unhealthy providers, open circuits and `local_only` cloud
exclusions are hard filters applied before exploration, and both exploitation
and exploration skip any provider whose expected latency exceeds the remaining
task deadline. The module also provides offline replay against the EWMA
preference and a deterministic live A/B switch. The replay is **biased** — only
the provider that was actually chosen has a logged outcome — so its report is a
sanity check of the arithmetic and constraints, not proof of improvement.

```bash
python -c "from edgegrip.routing.bandit import BanditConfig; print(BanditConfig.from_file('config/bandit.example.json').to_mapping())"
```

**What is not verified.** Phases 7 and 8 are synthetic or fake-agent tests
only. No real VLM or agent endpoint was called, no real token/cost bill exists,
no factory success/fail outcome was labelled, and no live provider mix was
routed by the bandit. The tree was trained on synthetic rows, so its accuracy
on real audited data is unknown. The savings report and the replay comparison
are arithmetic over logged/synthetic values, not measurements of a deployment.
TC8.20–TC8.22 are skipped with their reasons in the test table.

### SSH fleet and one-click deploy (Phase 10)

A new **Fleet** screen adds SSH machines, read-only monitoring and a deploy
runbook. It reuses the console's Host/Origin/CSRF gate, read-only switch,
confirmation dialogs and `ui_audit` log; there is no second security path.

- **Machines**: host, port, user, key path (or `ssh-agent`), tag, region, notes.
  Key material and passphrases are never stored, logged or returned. First
  contact returns the SHA256 host-key fingerprint and requires explicit
  confirmation; changed keys are refused.
- **Monitoring**: CPU, memory, disk, uptime, `nvidia-smi` when present, `docker
  ps`, redacted log tail, last-seen/stale/unreachable states, local GPU card and
  an uptime-based cost reminder (no price guess).
- **Deploy**: preflight → digest-pinned pull (fallback `docker save` over SSH) →
  owner-only env file via stdin → keep previous container → start → `/health` →
  401 auth check → test inference with measured latency → register `fleet-<id>`
  in `providers.yaml` with a `secret_env` reference.
- **Rollback** restores the previous container and re-checks health; a failed
  health check rolls back automatically. **Prepare VM** only displays a
  reviewed script; the dashboard never runs root installs.
- Run it with `python -m ui --port 8080`, then open `#/fleet`. See
  [docs/FLEET.md](docs/FLEET.md), [docs/SECURITY.md](docs/SECURITY.md) and the
  existing manual [docs/deploy.md](docs/deploy.md).
- Tests: `python -m pytest tests/phase10 -q`. The Docker sshd fixture skips with
  the daemon reason; real AWS/Azure/GCP VMs, real GPUs and real latency were not
  verified here.

## Project status

| Phase | Built | Tested offline | Tested with broker/Docker or real cloud/hardware |
|---|---|---|---|
| **1 — baseline pipeline** | Yes | Yes — capture, mock HTTP inference, latency CSV | **No real cloud run.** No hosted provider was called. The local real-model server was attempted but did not start, so it produced no inference measurement. |
| **2 — reliable delivery** | Yes | Partial — outbox and message code are exercised by offline Phase 4 tests | **No local broker run recorded.** The Docker daemon was unavailable here, so all six Phase 2 broker tests skipped. A CI job is defined but has not run yet. |
| **3 — multi-provider routing** | Yes | Yes — in-process mock providers | **No local broker run.** The Phase 3 worker/router/broker integration test skipped with Docker unavailable. |
| **4 — conflict handling** | Yes | Yes — claim races, restarts and 1000-task worker path | Broker not required for these tests. No real-cloud run. |
| **5a — deployment harness** | Yes | Yes — token enforcement and client/provider token handling | **No real cloud deployment.** No VM was provisioned and no hosted endpoint was called. |
| **5b — actuation** | Yes | Yes — stub actuator, fake device, serial path over a fake transport | **No real hardware.** The firmware sketch has never been compiled, flashed or run; hardware-gated tests skipped. |
| **6 — custom classifier** | Yes | Yes — session split integrity, classification HTTP contract, low-score → `unknown` → `hold` with a fake classifier | **No real dataset, webcam capture or training run.** No photos were collected, no GPU/Colab/Kaggle job ran, and `docs/model_card.md` contains no accuracy number. |
| **7 — provider registry and adapters** | Yes | Yes — synthetic or fake-agent tests only: inline-secret rejection, auth headers, per-request SigV4 signing, task-id body checks, local_only routing, 401/403/429 handling, management API and Providers screen | **No real AWS/Azure/GCP account or endpoint.** SigV4 was signed with fake credentials against a local fake server; managed adapters were tested against a local JSON server. No hosted endpoint was called. |
| **8 — registry, decision log, cascade, bandit** | Yes | Yes — synthetic or fake-agent tests only: hash/pickle rejection, pinned-version filtering, log retention/hash-only images, validation-split Wilson confidence, novelty guards, safetensors reload, escalation, shadow/audit/drift, retraining on audit rows, deadline-aware bandit, reward-unit config and replay caveat | **No real VLM, token bill or factory outcome.** The agent is `DeterministicFakeAgent`; log rows are synthetic; bandit replay uses synthetic per-provider outcomes. Those cases are skipped, not passed. |
| **9 — unified web console** | Yes — app shell and all console screens: Home, Providers, Fleet, Vision Intelligence, Models, Robot Lab, Decisions, Decision tree, Savings, Routing, Runs and faults, Evidence, Alerts, Reports, Settings and Help. | Yes — demo APIs, checklist, provider registry (CRUD, confirmation, audit), model pins/hash/rollback, decision filters/labelling, CSRF/Origin/Host checks, read-only mode, secret hygiene, missing-data states | **No real browser automation or live data.** Playwright is not installed, so both screenshot tests skipped. No camera, real provider, Docker broker or physical run was used. |
| **10 — SSH fleet and one-click deploy** | Yes — machine inventory, host-key confirmation, read-only monitoring, local GPU detection, allowlisted deploy/rollback runbook, provider registration, fleet alerts and screen | Yes — fake SSH transport + API: fingerprint required/changed key, allowlist and parameter validation, token via stdin only, 0600 token file, per-host lock, health-failure rollback, read-only/CSRF/Host, audit, no-secret responses | **No real VM, GPU, cloud account or SSH daemon.** The Docker sshd fixture skipped because the Docker daemon is not running; no real deploy, network latency or GPU value was measured. |
| **11 — Mirage vision intelligence** | Yes — local Mirage backend, grounded response normaliser, Vision Intelligence screen, upload/camera-frame capture, boxes, OCR, relations, masks and the existing Grounding DINO provider | Yes — 33 offline tests with a mocked Mirage backend and the full upload/API/security path | **No real Mirage inference in this workspace.** The SDK installed, but Windows Application Control blocked the Cactus engine binary (`WinError 4551`), so no real model output or latency was measured here. |

## Test status

Collected from the repository with `python -m pytest --collect-only -q`
(368 tests). The status below is from the offline run in this workspace:

```text
SKIP_PHASE2_DOCKER_TESTS=1 python -m pytest -q -m "not real_model and not pybullet"
333 passed, 19 skipped, 16 deselected
```

The same offline suite passed in a fresh Python 3.12 environment installed from
`requirements-test.txt` (`fastapi 0.162.7`, `starlette 1.10.0`, `httpx2 2.18.1`).
The skipped tests need Docker, Playwright, real-model/cloud access, hardware or
an optional package that is not installed here. PyBullet-only tests (16
deselected) are marked `pybullet` and skip when the package cannot import. M1
core, M2 application, UI/console, vision, Robot Lab, simulation and fleet tests
run offline.

<!-- TEST_TABLE_START -->
| Test ID | Test file | Status |
|---|---|---|
| TC1.1 | tests/test_tc1_1_single_request.py | Passed (4 tests) |
| TC1.2 | tests/test_tc1_2_batch.py | Passed (3 tests) |
| TC1.3 | tests/test_tc1_3_known_label.py | Passed (3 tests) |
| TC1.4 | tests/test_tc1_4_failure.py | Passed (5 tests) |
| TC2.1 | tests/phase2/test_tc2_1_healthy.py | Skipped — Docker daemon unavailable locally |
| TC2.2 | tests/phase2/test_tc2_2_broker_restart.py | Skipped — Docker daemon unavailable locally |
| TC2.3 | tests/phase2/test_tc2_3_restart_pending.py | Skipped — Docker daemon unavailable locally |
| TC2.4 | tests/phase2/test_tc2_4_duplicate.py | Skipped — Docker daemon unavailable locally |
| TC2.5 | tests/phase2/test_tc2_5_retry_backoff.py | Skipped — Docker daemon unavailable locally |
| TC2.6 | tests/phase2/test_tc2_6_latency_overhead.py | Skipped — Docker daemon unavailable locally |
| TC3.1 | tests/phase3/test_tc3_router.py | Passed |
| TC3.2 | tests/phase3/test_tc3_router.py | Passed |
| TC3.3 | tests/phase3/test_tc3_router.py | Passed |
| TC3.4 | tests/phase3/test_tc3_router.py | Passed |
| TC3.5 | tests/phase3/test_tc3_router.py | Passed |
| TC3.6 | tests/phase3/test_tc3_extra.py | Passed |
| TC3.7 | tests/phase3/test_tc3_extra.py | Passed |
| TC3.8 | tests/phase3/test_tc3_extra.py, tests/phase3/test_tc3_refactor.py | Passed (2 tests) |
| TC3.9 | tests/phase3/test_tc3_extra.py | Passed |
| TC3-integration | tests/phase3/test_tc3_extra.py | Skipped — Docker daemon unavailable locally |
| TC3-unit | tests/phase3/test_tc3_refactor.py | Passed (circuit breaker and health-thread tests) |
| TC4.1 | tests/phase4/test_tc4_conflict.py | Passed |
| TC4.2 | tests/phase4/test_tc4_conflict.py | Passed |
| TC4.3 | tests/phase4/test_tc4_conflict.py | Passed |
| TC4.4 | tests/phase4/test_tc4_conflict.py | Passed |
| TC4.5 | tests/phase4/test_tc4_conflict.py | Passed |
| TC4.6 | tests/phase4/test_tc4_conflict.py | Passed |
| TC4.7 | tests/phase4/test_tc4_conflict.py | Passed |
| TC4.8 | tests/phase4/test_tc4_conflict.py | Passed |
| TC4.9 | tests/phase4/test_tc4_conflict.py | Passed |
| TC4.10 | tests/phase4/test_tc4_conflict.py | Passed |
| TC4.11 | tests/phase4/test_tc4_conflict.py | Passed |
| TC4.12 | tests/phase4/test_tc4_conflict.py | Passed |
| TC5a | tests/test_phase5a_token.py | Passed (6 tests) |
| TC5b.1 | tests/phase5b/test_tc5b_actuator.py | Passed |
| TC5b.2 | tests/phase5b/test_tc5b_actuator.py | Passed (12 tests) |
| TC5b.3 | tests/phase5b/test_tc5b_actuator.py | Passed (4 tests) |
| TC5b.4 | tests/phase5b/test_tc5b_actuator.py | Hardware-gated — skipped, no serial device |
| TC5b.5 | tests/phase5b/test_tc5b_actuator.py | Hardware-gated — skipped, no serial device |
| TC5b.6 | tests/phase5b/test_tc5b_actuator.py | Passed (3 tests) |
| TC5b.7 | tests/phase5b/test_tc5b_actuator.py | Passed (3 tests) |
| TC5b.8 | tests/phase5b/test_tc5b_actuator.py | Passed (3 tests) |
| TC5b-sim | tests/phase5b/test_tc5b_actuator.py | Skipped — optional pybullet package not installed |
| TC5b-live | tests/phase5b/test_tc5b_live_latency.py | Passed (3 tests) |
| TC6.1 | tests/test_phase6_classification.py | Passed (2 tests) — session split, manifest, duplicate and minimum-count failures |
| TC6.2 | tests/test_phase6_classification.py | Skipped — needs a webcam and physical parts; capture is a manual step |
| TC6.3 | tests/test_phase6_classification.py | Passed (2 tests) — classification contract over HTTP with a tiny fake classifier, offline |
| TC6.4 | tests/test_phase6_classification.py | Passed (2 tests) — low top score becomes `unknown`; policy holds |
| TC7.1 | tests/phase7/test_tc7_registry.py | Passed — schema validation, duplicate IDs, inline-secret rejection, safe public view and YAML round-trip |
| TC7.2 | tests/phase7/test_tc7_auth.py | Passed (auth headers, bearer refresh, missing-SDK message); 1 real-account smoke test skipped |
| TC7.3 | tests/phase7/test_tc7_auth.py | Passed — SigV4 signature differs per request (fake credentials, botocore) |
| TC7.4 | tests/phase7/test_tc7_adapters.py | Passed — task_id in body and in the response echo; mismatch/missing rejected; edgegrip, Azure ML, Vertex, SageMaker |
| TC7.5 | tests/phase7/test_tc7_router.py | Passed (2 tests) — `local_only` never calls a cloud provider; safe default with no local provider |
| TC7.6 | tests/phase7/test_tc7_router.py | Passed (3 tests) — 401/403 AUTH_FAILURE alert and circuit open; 429 backoff then failover |
| TC7.7 | tests/phase7/test_tc7_router.py | Passed (2 tests) — local-first ordering, cloud fallback, cost weight |
| TC7.8 | tests/phase7/test_tc7_management.py | Passed (3 tests) — manager add/edit/remove, API test connection and health, no secret in files/API/logs, Providers screen |
| TC8.1 | tests/phase8/test_tc8_registry.py | Passed — SHA-256 mismatch rejected; no final artifact left behind |
| TC8.2 | tests/phase8/test_tc8_registry.py | Passed — pickle, joblib, torch and mislabeled formats refused; safetensors only |
| TC8.3 | tests/phase8/test_tc8_registry.py | Passed — `/health` reports model_id, version and hash verification |
| TC8.4 | tests/phase8/test_tc8_registry.py | Passed — `rollback` command moves the pin, including an explicit target |
| TC8.5 | tests/phase8/test_tc8_registry.py | Passed — router skips a version-mismatched provider; no pin means no filtering |
| TC8.6 | tests/phase8/test_tc8_log.py | Passed — decision-log schema round-trip; only success/audited-unknown rows train |
| TC8.7 | tests/phase8/test_tc8_log.py | Passed — hash-only images by default; thumbnails only when enabled; full images refused |
| TC8.8 | tests/phase8/test_tc8_log.py | Passed — retention deletes old rows and clears thumbnails sooner than rows |
| TC8.9 | tests/phase8/test_tc8_tree.py | Passed — tree trains, exports text rules, saves/reloads safetensors, never pickle |
| TC8.10 | tests/phase8/test_tc8_tree.py | Passed — impure leaf escalates to the agent; grip thresholds are stricter |
| TC8.11 | tests/phase8/test_tc8_tree.py | Passed — tree and agent paths both use the gate and claim before send |
| TC8.12 | tests/phase8/test_tc8_tree.py | Passed — shadow mode predicts but sends nothing from the tree |
| TC8.13 | tests/phase8/test_tc8_tree.py | Passed — random, seeded audit sampling calls the agent and stores `audit_sampled` separately |
| TC8.14 | tests/phase8/test_tc8_tree.py | Passed — drift disagreement disables the tree; later tasks escalate |
| TC8.15 | tests/phase8/test_tc8_tree.py | Passed — savings report matches the hand-computed 10-tree/2-audit example |
| TC8.16 | tests/phase8/test_tc8_bandit.py | Passed — bandit never selects unhealthy or circuit-open providers |
| TC8.17 | tests/phase8/test_tc8_bandit.py | Passed — `local_only` never selects cloud; empty candidates stay empty |
| TC8.18 | tests/phase8/test_tc8_bandit.py | Passed — offline replay totals match hand-computed bandit and EWMA rewards; report states the bias caveat |
| TC8.19 | tests/phase8/test_tc8_bandit.py | Passed — A/B assignment is deterministic and only the bandit arm learns |
| TC8.20 | tests/phase8/test_tc8_real.py | Skipped — needs a real VLM endpoint, credentials and network access |
| TC8.21 | tests/phase8/test_tc8_real.py | Skipped — needs real agent billing; test token/cost values are synthetic |
| TC8.22 | tests/phase8/test_tc8_real.py | Skipped — needs a physical hand and operator-labelled outcomes |
| TC8.23 | tests/phase8/test_tc8_tree.py | Passed — a pure leaf with 3 validation samples escalates (Wilson lower bound) |
| TC8.24 | tests/phase8/test_tc8_tree.py | Passed — a pure leaf with hundreds of validation samples passes |
| TC8.25 | tests/phase8/test_tc8_tree.py | Passed — a feature outside the training min/max range escalates |
| TC8.26 | tests/phase8/test_tc8_tree.py | Passed — an unseen predicted label escalates |
| TC8.27 | tests/phase8/test_tc8_tree.py | Passed — a top score below the training minimum escalates |
| TC8.28 | tests/phase8/test_tc8_tree.py | Passed — reloaded safetensors tree gives identical predictions; pickle load is refused |
| TC8.29 | tests/phase8/test_tc8_bandit.py | Passed — exploration never selects a provider whose expected latency exceeds the remaining deadline |
| TC8.30 | tests/phase8/test_tc8_bandit.py | Passed — reward weights come from config and expose documented units |
| TC8.31 | tests/phase8/test_tc8_tree.py | Passed — random audit samples are reproducible by seed and marked `audit_sampled` separately |
| TC8.32 | tests/phase8/test_tc8_tree.py | Passed — retraining combines previous and new rows and evaluates on audited rows |
| TC9.1 | tests/phase9/test_tc9_console.py | Passed — app shell, navigation, environment label and demo banner |
| TC9.2 | tests/phase9/test_tc9_console.py | Passed — Home checklist driven by broker/provider/model/run/result state |
| TC9.3 | tests/phase9/test_tc9_console.py | Passed — Providers contract, test connection, confirmed removal |
| TC9.4 | tests/phase9/test_tc9_console.py | Passed — provider writes go through `ProviderManager` and appear in `ui_audit` |
| TC9.5 | tests/phase9/test_tc9_console.py | Passed (2 tests) — CSRF, Origin and Host rejection; plain local clients still work |
| TC9.6 | tests/phase9/test_tc9_console.py | Passed — read-only mode blocks writes and audits the refusal |
| TC9.7 | tests/phase9/test_tc9_console.py | Passed — model pins/hashes and confirmation-gated rollback |
| TC9.8 | tests/phase9/test_tc9_console.py | Passed — decision filters, detail fields and progress counts |
| TC9.9 | tests/phase9/test_tc9_console.py | Passed — outcome labeling writes through `DecisionLog` and is audited |
| TC9.10 | tests/phase9/test_tc9_console.py | Passed — missing artifacts return `insufficient_data` with a next step |
| TC9.11 | tests/phase9/test_tc9_console.py | Passed — demo banner and SYNTHETIC marker on every demo response |
| TC9.12 | tests/phase9/test_tc9_console.py | Passed — secrets absent from responses, errors, logs and the audit file |
| TC9.13 | tests/phase9/test_tc9_console.py | Skipped — Playwright not installed; no console screenshot was taken |
| UI | tests/test_ui_dashboard.py, tests/test_ui_live_source.py | Passed (13 tests); optional Playwright screenshot skipped — package not installed |
| REAL-MODEL | tests/test_real_model.py, tests/perception/test_real_model.py | Skipped — RUN_REAL_MODEL not set; no model download or real inference run |
| M1 | tests/perception/test_api.py, tests/perception/test_camera.py, tests/perception/test_detector.py, tests/perception/test_image_processor.py, tests/perception/test_prompts.py, tests/perception/test_visualizer.py | Passed (18 offline tests) |
| MIRAGE-UNIT | tests/vision/test_vision.py | Passed (20 tests) — normalisation, bbox conversion, OCR, relations, masks, low-confidence filtering, missing fields, config and the Grounding DINO provider; Mirage mocked |
| MIRAGE-API | tests/vision/test_vision_api.py | Passed (14 tests) — upload, validation, 503/500 paths, CSRF/read-only gate and the Vision Intelligence screen, all with a fake backend |
| MIRAGE-REAL | tests/vision/test_vision_real.py | Skipped — `RUN_REAL_MIRAGE` not set. The Cactus engine binary is also blocked by this machine's Application Control policy, so real inference was not executed here. |
| TC-RL-01 | tests/robot_lab/test_tc_rl_perception.py | Passed — six tools, unique track ids, mock label |
| TC-RL-02 | tests/robot_lab/test_tc_rl_perception.py | Passed — empty scene yields no detections |
| TC-RL-03 | tests/robot_lab/test_tc_rl_perception.py | Passed — below-threshold detection rejected with reason |
| TC-RL-04 | tests/robot_lab/test_tc_rl_perception.py | Passed — track id preserved across a small move |
| TC-RL-05 | tests/robot_lab/test_tc_rl_decision.py | Passed — requested screwdriver selected and reserved |
| TC-RL-06 | tests/robot_lab/test_tc_rl_decision.py | Passed — missing target produces `NO_TARGET` |
| TC-RL-07 | tests/robot_lab/test_tc_rl_decision.py | Passed — ambiguity, then nearest-reachable policy |
| TC-RL-08 | tests/robot_lab/test_tc_rl_decision.py | Passed — outside-workspace object rejected |
| TC-RL-09 | tests/robot_lab/test_tc_rl_grasp.py | Passed — valid candidate with joint solution |
| TC-RL-10 | tests/robot_lab/test_tc_rl_grasp.py | Passed — opening beyond 85 mm rejected |
| TC-RL-11 | tests/robot_lab/test_tc_rl_grasp.py | Passed — obstacle collision rejected and named |
| TC-RL-12 | tests/robot_lab/test_tc_rl_motion.py | Passed — home/pre-grasp/approach/lift waypoints |
| TC-RL-13 | tests/robot_lab/test_tc_rl_motion.py | Passed — unreachable plan refused before motion |
| TC-RL-14 | tests/robot_lab/test_tc_rl_motion.py | Passed — stop interrupts a running execution |
| TC-RL-15 | tests/robot_lab/test_tc_rl_pick.py | Passed — three finger contacts detected (mock backend) |
| TC-RL-16 | tests/robot_lab/test_tc_rl_pick.py | Passed — lift verified from simulator displacement |
| TC-RL-17 | tests/robot_lab/test_tc_rl_pick.py | Passed — failed grasp reported as `GRASP_FAILED` |
| TC-RL-18 | tests/robot_lab/test_tc_rl_decision.py | Passed — detection inventory to selected target |
| TC-RL-19 | tests/robot_lab/test_tc_rl_grasp.py | Passed — detected location to valid grasp plan |
| TC-RL-20 | tests/robot_lab/test_tc_rl_pick.py | Passed — complete mock camera-to-simulated-pick |
| TC-RL-21 | tests/robot_lab/test_tc_rl_ui.py | Passed — Robot Lab screen, nav, JS and CSS |
| TC-RL-22 | tests/robot_lab/test_tc_rl_ui.py | Passed — inventory API and UI render boxes |
| TC-RL-23 | tests/robot_lab/test_tc_rl_ui.py | Passed — plan-only never starts motion |
| TC-RL-24 | tests/robot_lab/test_tc_rl_ui.py | Passed — simulation stop and reset |
| TC-RL-25 | tests/robot_lab/test_tc_rl_decision.py | Passed — ambiguous target never starts motion |
| TC-RL-26 | tests/robot_lab/test_tc_rl_decision.py | Passed — second execution refused with a conflict |
| TC-RL-27 | tests/robot_lab/test_tc_rl_pick.py | Passed — unavailable real model returns 503 |
| TC-RL-28 | tests/robot_lab/test_tc_rl_perception.py | Passed — lost object keeps identity then `lost` |
| TC-RL-29 | tests/robot_lab/test_tc_rl_perception.py | Passed — homography round trip; degenerate rejected |
| TC-RL-30 | tests/robot_lab/test_tc_rl_ui.py | Passed — read-only dashboard blocks writes |
| TC-RL-31 | tests/robot_lab/test_tc_rl_perception.py | Passed — all fixture tools inside the workspace |
| TC-RL-32 | tests/robot_lab/test_tc_rl_pybullet.py | Passed when PyBullet is installed; skipped otherwise |
| TC-RL-33 | tests/robot_lab/test_tc_rl_pybullet.py | Passed when PyBullet is installed; skipped otherwise |
| TC-RL-34 | tests/robot_lab/test_tc_rl_visual.py | Passed — camera presets, shared calibration matrices, realistic scale |
| TC-RL-35 | tests/robot_lab/test_tc_rl_visual.py | Passed — tool spacing, named poses and collision check |
| TC-RL-36 | tests/robot_lab/test_tc_rl_visual.py | Passed — projected tool corner lands on the segmentation silhouette |
| TC-RL-37 | tests/robot_lab/test_tc_rl_visual.py | Passed — arm fully inside overview and side frames |
| TC-RL-38 | tests/robot_lab/test_tc_rl_visual.py | Passed — minimum tool pixel area; home outside top-down view |
| TC-RL-39 | tests/robot_lab/test_tc_rl_visual.py | Passed — minimum object/background contrast |
| TC-RL-40 | tests/robot_lab/test_tc_rl_visual.py | Passed — overlay boxes stay centered on tools |
| TC-RL-41 | tests/robot_lab/test_tc_rl_visual.py | Passed — camera controls, overlay toggle and pose API |
| TC-RL-42 | tests/robot_lab/test_tc_rl_visual.py | Passed — URDF separates visual and collision geometry |
| TC-SIM-01 | tests/simulation/test_tc_sim_model.py | Passed — arm URDF has six revolute joints, config limits, mass and geometry |
| TC-SIM-02 | tests/simulation/test_tc_sim_model.py | Passed — parallel-jaw and three-finger URDFs valid; unknown gripper rejected |
| TC-SIM-03 | tests/simulation/test_tc_sim_model.py | Passed — FK flange/tip consistency, Jacobian and quaternion round trip |
| TC-SIM-04 | tests/simulation/test_tc_sim_model.py | Passed — top-down IK reaches table targets; unreachable pose rejected |
| TC-SIM-05 | tests/simulation/test_tc_sim_model.py | Passed — joint, velocity, opening and payload-mass limits enforced |
| TC-SIM-06 | tests/simulation/test_tc_sim_model.py | Passed — 2 kg payload static torque estimate; payload_validated is false |
| TC-SIM-07 | tests/simulation/test_tc_sim_model.py | Passed — config defaults and invalid URDF error handling |
| TC-SIM-08 | tests/simulation/test_tc_sim_planning.py | Passed — workcell obstacles and collision checker table/obstacle detection |
| TC-SIM-09 | tests/simulation/test_tc_sim_planning.py | Passed — pick/place, RRT-Connect and quintic trajectory plans |
| TC-SIM-10 | tests/simulation/test_tc_sim_planning.py | Passed — tool changer attaches both grippers, clamps openings and contacts |
| TC-SIM-11 | tests/simulation/test_tc_sim_planning.py | Passed — RGB projection and depth round trip |
| TC-SIM-12 | tests/simulation/test_tc_sim_pybullet.py | Skipped — pybullet cannot import; headless engine and camera test |
| TC-SIM-13 | tests/simulation/test_tc_sim_pybullet.py | Skipped — pybullet cannot import; tool changer, reset and object spawn test |
| SIM-V2 | tests/simulation/test_simulation_v2.py | Passed (23 tests) — six-axis model, FK/IK, trajectory, safety, gripper, camera, API and UI pipeline, shared Robot Lab config parity |
| SIM-V2-PB | tests/simulation/test_simulation_pybullet.py | Skipped — pybullet cannot import; physics scene, contact and pick-and-place tests |
| CORE | tests/core/test_core_contracts.py | Passed — M1 core config, logging, exceptions, events, interfaces and import boundaries |
| APP | tests/application/test_application_lifecycle.py | Passed — M2 application composition, settings, lifecycle and FastAPI integration |
| TC10.1 | tests/phase10/test_tc10_ssh.py | Passed — fingerprint confirmation required; changed key refused |
| TC10.2 | tests/phase10/test_tc10_ssh.py | Passed — unknown steps and unsafe parameters rejected |
| TC10.3 | tests/phase10/test_tc10_machines.py | Passed — inventory validation, persistence, duplicate/local guards |
| TC10.4 | tests/phase10/test_tc10_machines.py | Passed — monitor parsers, alerts, local GPU absence |
| TC10.5 | tests/phase10/test_tc10_deploy.py | Passed — runbook steps and provider registration |
| TC10.6 | tests/phase10/test_tc10_deploy.py | Passed — token never in commands, responses, logs or audit |
| TC10.7 | tests/phase10/test_tc10_deploy.py | Passed — failed health triggers rollback |
| TC10.8 | tests/phase10/test_tc10_deploy.py | Passed — one action per host |
| TC10.9 | tests/phase10/test_tc10_api.py | Passed — read-only blocks writes and audits them |
| TC10.10 | tests/phase10/test_tc10_api.py | Passed — CSRF, Origin and Host checks cover fleet |
| TC10.11 | tests/phase10/test_tc10_api.py | Passed — fingerprint API confirmation flow |
| TC10.12 | tests/phase10/test_tc10_ui.py | Passed — Fleet screen renders, same-origin assets |
| TC10.13 | tests/phase10/test_tc10_api.py | Passed — CRUD, deploy job, evidence, no token leak |
| TC10.14 | tests/phase10/test_tc10_docker_sshd.py | Skipped — Docker daemon unavailable |
| TC10.15 | tests/phase10/test_tc10_deploy.py | Passed — local runbook without SSH |
| TC10.16 | tests/phase10/test_tc10_api.py | Passed — Prepare VM script is reviewed, not executed |
<!-- TEST_TABLE_END -->

`python -m scripts.check_docs` verifies that every test ID in this table maps
to a collected test and every collected test has a row.

## Measured results

Every number below is labelled with the environment that produced it. Nothing
here is a cloud-latency measurement. Full records are in
[docs/measurements.md](docs/measurements.md).

| Measurement | Value | Environment |
|---|---|---|
| Phase 1 round trip, 20 requests | avg 23.876 ms, min 6.039 ms, max 61.604 ms | **Loopback mock** (`127.0.0.1`, local FastAPI mock server) |
| Phase 3 worst-case failover | 6.808 ms | **Loopback mock** providers, local process |
| Phase 3 hanging-provider failover, 5 runs | min 2009.9 ms, median 2013.3 ms, max 2031.2 ms | **Loopback mock**, 2.0 s read timeout, one failover call |
| Phase 4 claim-path trials | 200 trials, 0 invariant violations | **Loopback mock** providers |
| Phase 4 1000-task worker run | 0 tasks applied more than once; 0 organic failures | **Loopback mock** providers and local SQLite |
| Real model (RT-DETR), local | 0 requests completed; server did not start | **Real model, local** — attempted, not executed |
| Real cloud inference | No run recorded | **Real cloud** — not tested |
| Actuator capture→ACK | No run recorded | **Real hardware** — not tested; stub/fake only |

## Claims audit

The repository was searched for absolute reliability wording. These were the
claims found, and what they now say:

| Original claim | Location | Replacement |
|---|---|---|
| "Zero data loss on disconnect" | README | "No message loss in the tested failure modes" |
| "exactly-once application" | README | "at most one application per task in the tested scenarios" |
| "100 messages … 0 lost" (test docstring) | tests/phase2/test_tc2_1_healthy.py | "100 messages all acked in this test" |
| "processed exactly once" | tests/phase2/test_tc2_4_duplicate.py, docs/measurements.md, tests/phase2/test_tc2_6_latency_overhead.py | "processed once in the duplicate-delivery test" |
| "100 messages no loss" | docs/PHASES.md | "100 messages all acked in the test" |
| "never dropped silently" | docs/PHASES.md, tests/phase4/test_tc4_conflict.py | "recorded in the discard log" |
| "same task is applied exactly once" | docs/PHASES.md | "the same task is not applied twice in the tested crash/restart scenarios" |

The durable outbox, QoS 1, ACK-driven retry, deduplication and claims are
tested against the failure modes listed in
[docs/TESTING.md](docs/TESTING.md). They are not a proof of losslessness for
untested failures such as storage corruption, a disk full during the claim
write, or a device that never returns an ACK.

## Known limitations

- **Single-machine SQLite claim store.** `results`, `discarded`, `applied_ids`
  and `actuation_log` live in one SQLite file. There is no replication or
  multi-machine consensus; two edge machines with separate databases are not
  covered.
- **Plain-HTTP tokens.** `real_server` authenticates `/predict` with an
  `X-API-Token` header over plain HTTP unless a TLS proxy is added. The token is
  not encrypted in transit by this code, and there is no key rotation.
- **COCO-only model.** The optional RT-DETR model
  (`PekingU/rtdetr_r18vd`) is COCO-trained and does not know factory-specific
  parts. The offline mock labels come from a hash manifest and measure plumbing,
  not accuracy.
- **Firmware untested on hardware.** The sketch in `firmware/` has never been
  compiled, flashed or run. Protocol behaviour is verified against
  `FakeDevice`, not the C++ implementation.
- **Broker and worker run on the edge machine.** Mosquitto and the worker are
  expected on the same machine as the capture process. Only inference endpoints
  are remote. This avoids WAN broker latency but is not a distributed
  deployment.
- **Mock-only latency unless real runs are recorded.** All latency and failover
  numbers above come from loopback mock servers. No real-cloud or real-provider
  latency was measured.
- **No hardware actuation was run.** No physical hand was moved. The `stop`,
  heartbeat safe state and limits are software behaviours and must not replace
  a physical e-stop that cuts servo power.
- **Optional simulation not exercised.** The PyBullet `SimActuator` test skips
  because `pybullet` is not installed in this environment.
- **No custom classifier result exists.** Phase 6 tooling is implemented and its
  offline tests pass, but no dataset was captured, no training job ran on a GPU
  or CPU, and no test-set evaluation was produced. `docs/model_card.md` says so.
- **The classification threshold is not a safety guarantee.** A confident wrong
  label can still pass the threshold. The policy's `hold` default only prevents
  action for labels without a rule; it does not validate the part is present.
- **The dashboard was not exercised against a live camera or real run.** Its
  data source was tested against synthetic artifacts and a temporary SQLite run
  snapshot. Live frames fall back to a labelled placeholder when the camera is
  unavailable or busy.
- **The dashboard `Software stop` is not an emergency stop.** It sends a
  software command only; it does not cut servo power. Use a physical e-stop.
- **Provider circuit state needs opt-in telemetry.** Runs launched from the
  dashboard set `ROUTER_TELEMETRY_PATH` automatically. For externally started
  runs, set it to the same JSONL path or the circuit state shows `unknown`.
- **No real cloud provider was called.** The SageMaker, Azure ML and Vertex
  adapters were exercised against local fake servers that checked auth headers
  and task-id echoes. SigV4 signing used fake credentials. Real IAM roles,
  managed identities, quotas and endpoint contracts still need a live account.
- **No built-in TLS termination or mTLS.** HTTPS and mTLS depend on the
  deployment (Tailscale, a reverse proxy, or the provider's managed endpoint).
  The edgegrip adapter does not ship a client-certificate configuration.
- **The provider registry is a local file.** It is not a secrets manager and
  has no multi-writer locking. Concurrent edits from two dashboards can race;
  the UI writes atomically but last write wins.
- **No real VLM agent, token bill or factory outcome for Phase 8.** The cascade
  tests use `DeterministicFakeAgent` and synthetic outcomes. The savings report
  is arithmetic over measured audit rows in the log, not a real invoice; with
  no audit it reports `insufficient_data` instead of an estimate.
- **Tree savings are an extrapolation from audited tasks.** The avoided token
  and cost figures multiply the measured audit mean by the tree-handled tasks
  that skipped the agent. If audited tasks are not representative, the figure
  is biased; the report names its method for that reason.
- **Offline replay does not prove the bandit is better.** Only the provider
  that was actually chosen has a logged outcome, so counterfactual arms are
  extrapolated (or synthetic in the tests). The report says `biased` and
  `sanity check` for that reason.
- **The bandit has not routed live traffic.** Its deadline filter, constraints,
  replay and A/B assignment are tested offline with synthetic outcomes;
  exploration quality and the configured reward units on a real provider mix
  are unmeasured.
- **The tree is only as good as the logged labels.** Synthetic rows train the
  tests; no real audited dataset has been collected, so no accuracy claim is
  made for a factory task. The novelty guard only sees the features and range
  it was trained with; it cannot recognise a new failure mode inside that
  range.
- **Audit sampling is random, not exhaustive.** A seeded RNG selects a
  fraction of tree-handled tasks; a rare wrong tree action can be missed, and
  the retraining audit accuracy only covers rows that carry a supervised
  outcome.

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — diagram, data flow, deadlines
  and claim-before-send logic.
- [docs/TESTING.md](docs/TESTING.md) — offline, broker, real-model and
  hardware-gated test tiers.
- [docs/PHASES.md](docs/PHASES.md) — phase-by-phase implementation notes and
  commands.
- [docs/measurements.md](docs/measurements.md) — measured results with
  environment labels.
- [docs/device_protocol.md](docs/device_protocol.md) and
  [docs/hardware.md](docs/hardware.md) — serial protocol and hardware safety.
- [docs/model_card.md](docs/model_card.md) — Phase 6 evaluation template; it is
  overwritten by `training/evaluate.py` after a real run.
- [docs/UI.md](docs/UI.md) — dashboard APIs, demo mode, token/bind rules,
  live-run controls and provider management.
- [docs/PROVIDERS.md](docs/PROVIDERS.md) — adding each provider type,
  least-privilege roles, Tailscale office setup, TLS/mTLS and rotation.
- [docs/SECURITY.md](docs/SECURITY.md) — credential references, redaction,
  rotation, deployment security rules and the Phase 10 SSH/token controls.
- [docs/FLEET.md](docs/FLEET.md) — Phase 10 machine inventory, host-key
  confirmation, monitoring, deploy/rollback runbook and limitations.
- [docs/PHASE10_AUDIT.md](docs/PHASE10_AUDIT.md) — what existed before Phase 10
  and what was deliberately reused or left alone.
- [docs/perception/M1_TOOL_DETECTION.md](docs/perception/M1_TOOL_DETECTION.md)
  and [docs/perception/M1_TEST_RESULTS.md](docs/perception/M1_TEST_RESULTS.md) —
  M1 tool detection setup and results.
- [docs/robot_lab/](docs/robot_lab/) and
  [docs/simulation/README.md](docs/simulation/README.md) — Robot Lab and
  Simulation V2.
- [docs/architecture/](docs/architecture/) — target architecture and refactor
  notes.

## License

MIT — see [LICENSE](LICENSE).

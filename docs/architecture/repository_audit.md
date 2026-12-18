# Phase 0 — Repository audit

Date: 2026-12-18
Branch observed: `feature/edgegrip-simulation-v2` (working tree has uncommitted user changes).
Scope: read-only audit of the EdgeGrip repository. No application code, API, schema,
dependency, or asset was changed for this phase. Only this documentation directory was added.

## 1. Method

- Enumerated `src/`, `ui/`, `tests/`, `tools/`, `training/`, `scripts/`, `config/`,
  `docs/`, `hardware/`, `perception/`, assets and requirements files.
- Parsed Python imports with an AST scan to build the package dependency graph.
- Read the entry points, API routers, engines, simulation modules and existing docs.
- Confirmed test state by running pytest and `scripts/check_docs.py` in the project venv.

## 2. Top-level repository map

| Path | Contents | Role |
|---|---|---|
| `src/edgegrip/` | 16 packages | Main Python application and libraries |
| `src/perception/` | compatibility shim | Forwards old `perception.*` imports to `edgegrip.perception` |
| `ui/` | FastAPI app, data layer, static SPA | Dashboard and console (`python -m ui`) |
| `tests/` | 343 collected tests | Unit, integration and gated tests |
| `tools/` | dataset capture/split, perception benchmark | Offline tools |
| `training/` | classification training/evaluation | Phase 6 manual training tier |
| `scripts/` | doc checker, fault drill | Maintenance/diagnostic scripts |
| `config/` | example policy/bandit/tree/training JSON | Runtime examples |
| `providers.yaml` | provider registry | Phase 7 provider config |
| `hardware/firmware/robotic_hand/` | Arduino sketch | Hardware-gated firmware |
| `perception/` | empty top-level directory | Legacy leftover; no files and not importable as a package |
| `docs/` | phase and subsystem documentation | Design/status/ops |
| `benchmarks/` | router overhead benchmark | Measurement |
| `images/`, `sample_images/` | sample inputs | Demo/test fixtures |
| `requirements*.txt`, `pyproject.toml`, `pytest.ini` | dependencies/configuration | Setup |

There is no `edgegrip_sim/`, `src/edgegrip/panda_sim/`, `EdgeGrip-PyBullet-Sim/` or
`EdgeGrip_Simulation_V2_PyBullet/` directory in the current tree. Existing docs
(`docs/REFACTOR_V2_REPORT.md`) record that those legacy implementations were removed
in an earlier refactor. The only active simulation package is
`src/edgegrip/simulation/`.

## 3. Package inventory and responsibilities

### 3.1 `edgegrip.simulation` — active, single simulation owner

- **Purpose:** Simulation V2 physics workcell and six-axis EdgeGrip Industrial Arm.
- **Owns:** URDFs, `robot.json`, physics world, robot model/FK/IK/dynamics/workspace,
  planning (IK, collision, RRT-Connect, Cartesian, trajectories), grippers/tool changer,
  joint/trajectory/gripper controllers, environment/objects/obstacles, RGB-D sensors,
  safety/limits/e-stop, pick/place tasks, telemetry and CLI.
- **Public interfaces:** `SimulationEngine`, `SimulationConfig`, `load_robot_spec`,
  `PhysicsWorld`, `RobotKinematics`, `ToolChanger`, `CollisionChecker`,
  `RRTConnectPlanner`, `CartesianPlanner`, `plan_pick`/`plan_place`, CLI
  `python -m edgegrip.simulation`.
- **Dependencies:** stdlib + numpy + optional `pybullet` at runtime. No FastAPI, no UI.
- **Used by:** `robot_lab` (`PyBulletBackend`, motion kinematics, config mirror),
  `tests/simulation`, docs and CLI.
- **Active:** Yes. **Duplicated:** Robotic parameters are also mirrored in
  `robot_lab/config.py`; tool URDF catalog lives in `robot_lab/assets/tools`.
- **Incomplete/experimental:** Payload rating is a static estimate
  (`payload_validated=false`); PyBullet physics is unverified in the default Python 3.14
  venv; a smoke run showed a pick-and-place tracking failure (see simulation audit).

### 3.2 `edgegrip.robot_lab` — active simulation-only orchestration

- **Purpose:** Perception-driven pick pipeline and `/api/robot-lab/*` API.
- **Owns:** config/env (`ROBOT_LAB_*`), perception adapters, calibration, tracking,
  inventory, target selection, grasp planning/validation, motion planning/kinematics/
  collision/executor, safety/mode/e-stop, task store, mock backend, PyBullet backend
  adapter, API router, tool catalog/assets.
- **Public interfaces:** `RobotLabEngine`, `SimulationBackend` protocol,
  `PyBulletBackend`, `MockBackend`, `create_robot_lab_router`, `LabConfig`,
  `load_lab_config`, `TOOL_CATALOG`, grasp/motion functions used by tests.
- **Dependencies:** `edgegrip.simulation`, `edgegrip.perception`, stdlib, FastAPI
  (API module only), numpy/Pillow (backend/sensors), optional pybullet.
- **Used by:** `ui/server.py`, dashboard `#/robot-lab`, `tests/robot_lab`.
- **Active:** Yes.
- **Duplicated:** `motion/kinematics.py` delegates FK/IK to simulation but wraps its own
  API; arm dimensions/limits/camera values are duplicated from simulation assets;
  robot_lab has its own collision checker/planner in addition to simulation planning.
- **Incomplete/experimental:** PyBullet path is optional and fallback to mock is
  explicit; real Grounding DINO mode returns 503 when unavailable; no physical actuation.

### 3.3 `edgegrip.perception` and `src/perception` — active model adapter

- **Purpose:** M1 tool detection (Grounding DINO), image validation, annotator, FastAPI
  server and CLI.
- **Owns:** config, camera capture, detector/model loader, image processing, prompts,
  schemas, server, visualizer, CLI.
- **Public interfaces:** `PerceptionConfig`, `GroundingDinoDetector`,
  `GroundingDinoModelLoader`, `create_app`, `load_image`, `validate_upload`,
  `normalize_prompts`, `annotate_image`, `DetectionResult`.
- **Dependencies:** FastAPI/pydantic, Pillow/OpenCV, optional torch/transformers.
- **Used by:** `edgegrip.vision`, `edgegrip.robot_lab.perception`, tests
  (`tests/perception`, `tests/vision`), tools.
- **Duplicate:** `src/perception/` is a star-import compatibility shim (plus `__main__`)
  so old tests/import path `perception.*` still work. The implementation lives only in
  `src/edgegrip/perception/`.
- **Incomplete/experimental:** real model gated by `RUN_REAL_MODEL=1`; real weights are
  not exercised in this workspace.

### 3.4 `edgegrip.vision` — active optional vision API

- **Purpose:** On-device/optional vision analysis (Mirage or Grounding DINO backend).
- **Owns:** config, analyzer, backends (`MirageBackend`, `GroundingDinoBackend`),
  schemas, service factory, HTTP router, CLI.
- **Public interfaces:** `VisionAnalyzer`, `create_vision_router`, `build_analyzer`,
  `status_payload`, `load_config`.
- **Dependencies:** `edgegrip.perception`, optional `cactus-compute` / model stack,
  FastAPI.
- **Used by:** `ui/server.py`, `tests/vision`.
- **Active:** Yes (optional feature, graceful unavailable state).
- **Incomplete/experimental:** Mirage/real backends unavailable in default env; tests use
  fakes.

### 3.5 Edge delivery/decision pipeline

| Package | Purpose | Public interfaces | Dependencies / dependents | State |
|---|---|---|---|---|
| `capture` | Frame capture and sample-image fallback | `FrameGrabber`, `Frame` | used by `runtime`, tests | active |
| `delivery` | Durable outbox, MQTT publisher, worker, message format/config | `Outbox`, `Publisher`, `Worker`, `Message`, `load_settings` | MQTT/paho, `routing`, `providers`, `conflict`; used by `runtime`, tests | active; broker tier needs Docker |
| `conflict` | Result claim, discard log, decision gate | `ConflictStore`, `DecisionGate`, `TaskContext` | SQLite; used by `delivery`, `runtime` | active |
| `routing` | Provider router, circuit breaker, EWMA preference, telemetry, bandit | `Router`, `HTTPProvider`, `bandit` classes/functions | `providers`, `monitoring`; used by `delivery`, `runtime`, tests | active |
| `actuator` | Policy, grip mapping, actuation log, serial protocol, fake/sim/stub devices | `ActuationGrip`, device classes, protocol helpers | optional serial/pybullet; used by `runtime`, `ui.data` (serial import), tests | active; hardware/sim backend optional |
| `providers` | Provider registry, adapters, auth, HTTP/mock providers, Manager | `ProviderManager`, `HTTPProvider` in routing, registry/auth/adapters | `inference`/mock server, `routing`; used by `delivery`, `ui`, `runtime` | active |
| `inference` | Mock and real HTTP inference servers + client/config | `create_app` (mock/real), client helpers | FastAPI/uvicorn; used by `providers`, `delivery`, tests | active; real model optional |
| `runtime` | Live end-to-end runner, monitor, actuator/outbox wiring, result docs | `main`, `RuntimeMonitor`, `RecordingProvider`, etc. | `actuator`, `capture`, `conflict`, `delivery`, `providers`, `routing` | active; large monolithic module |
| `monitoring` | Telemetry helpers | telemetry writer | used by `routing` | active |

### 3.6 Decision/data/infrastructure packages

| Package | Purpose | Public interfaces | Dependencies / dependents | State |
|---|---|---|---|---|
| `decisions` | Decision log, deterministic fake/pluggable agent, tree cascade/training/savings | `DecisionLog`, `DeterministicFakeAgent`, tree functions, `build_health_app` in models | `models`; used by `ui`, tests | active; experimental ML layer |
| `models` | Model registry, SHA-256 manifest, safetensors loading, pins/rollback, tiny health app | `ModelRegistry`, `LoadedModel`, `ModelStore`, `build_health_app` | FastAPI imported inside registry helper; used by `decisions`, `ui` | active; FastAPI concern leaks into this package |
| `fleet` | Machine config/SSH/Docker deploy/monitoring/checks/API | `FleetManager`, `create_fleet_router`, SSH/monitor/checks | FastAPI/SSH/subprocess; used by `ui`, tests | active optional |
| `ui` (top level) | Console app, data sources, run control, security, static SPA | `create_app`, `validate_bind`, `DemoSource`, `LiveSource`, `SecurityPolicy`, `RunManager`, `DemoConsole`, `LiveConsole`, `FrameService` | imports most of `edgegrip.*`; used by entry point and tests | active; largest coupling point |

### 3.7 Tools, training, scripts, hardware, tests

- `tools/capture_dataset.py`, `tools/split_dataset.py`: manual Phase 6 capture and
  session-based split; tested offline for split logic.
- `tools/benchmark_perception.py`: manual perception benchmark.
- `training/{data,train,evaluate}.py`: optional PyTorch/transformers classification
  pipeline; requires training requirements and data; smoke path only.
- `scripts/check_docs.py`: checks test IDs in README against collected pytest tests.
- `scripts/diagnostics/fault_drill.py`: diagnostic drill.
- `hardware/firmware/robotic_hand/robotic_hand.ino`: untested firmware; gated tests.
- `tests/`: see `test_baseline.md` for mapping and recorded results.

## 4. Assets, configuration and dependencies

- Simulation assets:
  `src/edgegrip/simulation/assets/urdf/edgegrip_arm_v2.urdf`,
  `parallel_jaw_gripper.urdf`, `adaptive_three_finger_gripper.urdf`, and
  `assets/config/robot.json` (6 axes, limits, dimensions, payload target 2 kg).
- Robot Lab tool assets: six URDFs in `src/edgegrip/robot_lab/assets/tools/`
  (adjustable wrench, hammer, pliers, screwdriver, spanner, wrench).
- Configuration is distributed across `pyproject.toml`, `pytest.ini`,
  `requirements*.txt`, `.env.example`, `providers.yaml`, `config/*.json`,
  `src/edgegrip/actuator/policy.example.json`, and many `os.getenv` reads
  (64 call sites across `src` and `ui`).
- Dependencies are split into base `requirements.txt`, perception, vision, providers,
  hardware, simulation and training files. `pyproject.toml` packages only `src` with
  package data for robot_lab tools and simulation assets.
- Existing committed/untracked runtime artefacts include `src/data/outbox.db`,
  `src/data/processed.db`, `logs/`, `.venv/`, `venv/`; these are not part of the Python
  package logic but belong to operational/test state.

## 5. Key audit conclusions

1. The repository is a collection of a Phase 1–10 edge pipeline, a plain
   HTML/CSS/JS dashboard SPA, an optional vision stack, a fleet manager and a
   simulation/Robot Lab stack. The
   packages are mostly cohesive internally, but `ui/server.py` and `ui/console.py`
   concentrate cross-package orchestration.
2. Only one active simulation implementation exists: `src/edgegrip/simulation/`.
   Robot Lab is a front end over it, with a deterministic mock backend for offline use.
3. Duplicate functionality remains in two places: the `perception` compatibility shim
   (intentional) and the Robot Lab mirror of arm/camera/tool configuration plus its own
   kinematics wrapper/collision/motion planner (partly intentional for the planning
   pipeline, but a drift risk).
4. Several layers violate the desired boundaries: API routes contain validation and
   orchestration code; `models.registry` builds a FastAPI app; `ui` imports many domain
   packages and reads SQLite directly; environment/config reads are spread across
   modules.
5. Testing is broad and currently green in the default offline configuration, but the
   physics path and several external-service tiers are unverified in this environment.

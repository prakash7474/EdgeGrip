# Current architecture and execution flows

This document describes the **implemented** architecture found in the repository, not
a desired design. It is based on the source tree and import scan on 2026-12-18.

## 1. Process and entry points

| Entry point | Command | Main code |
|---|---|---|
| Dashboard/console | `python -m ui --port 8080` | `ui/__main__.py` -> `ui/server.py` |
| Robot Lab API/UI | same dashboard, `#/robot-lab` | `edgegrip.robot_lab.api` |
| Simulation CLI | `python -m edgegrip.simulation ...` | `edgegrip.simulation.__main__` |
| Perception CLI/server | `python -m edgegrip.perception` | `edgegrip.perception.server` |
| Mock inference server | `python -m edgegrip.inference.mock_server` | `edgegrip.inference.mock_server.app` |
| Real inference server | `python -m edgegrip.inference.real_server` | `edgegrip.inference.real_server.app` |
| Live edge runner | `python -m edgegrip.runtime.live_run ...` | `edgegrip.runtime.live_run` |
| Vision CLI | `python -m edgegrip.vision ...` | `edgegrip.vision.cli` |
| Tools/training | `python tools/...`, `python -m training...` | tools/training |

`ui/__main__.py` validates the bind address/token, builds the FastAPI app with
`create_app`, and runs Uvicorn. It does not start simulation, fleet, vision or model
services at startup; those are created lazily on first request.

## 2. Dashboard and console flow

```mermaid
flowchart TD
    B[Browser SPA ui/static] -->|HTTP /api/*, /stream/frame| S[ui/server.py create_app]
    S --> SEC[SecurityPolicy: Host, Origin, CSRF, token, read-only, audit]
    S --> EP[Legacy dashboard endpoints]
    S --> RL[edgegrip.robot_lab.api router /api/robot-lab/*]
    S --> VI[edgegrip.vision.api router /api/vision/*]
    S --> FL[edgegrip.fleet.api router /api/fleet/*]
    S --> CON[ui.console DemoConsole / LiveConsole]
    S --> RUN[ui.run_control RunManager]
    S --> DATA[ui.data DemoSource / LiveSource]
    CON --> DL[decisions.log DecisionLog]
    CON --> MR[models.registry ModelRegistry]
    CON --> PR[providers.manager ProviderManager]
    DATA --> FS[ui.data FrameService / SQLite readers]
    RUN --> SUB[child python -m edgegrip.runtime.live_run]
    EP --> DATA
    EP --> CON
```

Observed details:

- `create_app` in `ui/server.py` is a single function that constructs the data source
  (`DemoSource` or `LiveSource`), `RunManager`, provider manager, `DemoConsole` or
  `LiveConsole`, `SecurityPolicy`, mounts three optional routers, adds middleware and
  defines all legacy routes inline.
- Middleware (`security_gate`) performs Host check, token check, Origin/CSRF/read-only
  check ordering; unsafe writes are appended to the UI audit log. Validation errors are
  sanitized before returning 422.
- Legacy endpoints in `ui/server.py` cover `/`, `/healthz`, `/api/session`, `/api/home`,
  `/api/models*`, `/api/decisions*`, `/api/tree*`, `/api/savings`, `/api/routing*`,
  `/api/runs`, `/api/evidence`, `/api/alerts`, `/api/reports*`, `/api/settings`,
  `/api/help`, `/api/state`, `/api/latency`, `/api/events`, `/api/actuation`,
  `/stream/frame`, `/api/run/*`, `/api/providers*`, `/api/mock/*`, `/api/stop`.
- Route handlers often call `console`/`source`/`run_manager` methods and also perform
  validation, confirmation checks, exception-to-HTTP mapping and some business logic.
- `ui/console.py` contains two data backends (`DemoConsole`, `LiveConsole`) and helper
  SQLite readers; `ui/_extras.py` dynamically supplies extra methods used by the console.
  `ui/data.py` contains `FrameService`, `DemoSource`, `LiveSource`, SQLite readers and
  provider mock parsing; `ui/data.py` also imports `edgegrip.actuator.serial_actuator`.

## 3. Edge data pipeline flow (Phase 1–5b)

```mermaid
flowchart LR
    CAM[edgegrip.capture FrameGrabber] --> OUT[(SQLite outbox)]
    OUT --> PUB[delivery.Publisher MQTT QoS1]
    PUB --> MQ[(Mosquitto broker)]
    MQ --> WORK[delivery.Worker dedup processed_ids]
    WORK --> ROUT[routing.Router]
    ROUT --> PA[providers / HTTPProvider mock or real]
    ROUT --> PB[second provider]
    PA --> CLAIM[(conflict results / discarded)]
    PB --> CLAIM
    CLAIM --> GATE[conflict.DecisionGate / applied_ids]
    GATE --> POL[actuator.policy / ActuationGrip]
    POL --> ALOG[(actuation_log claim)]
    ALOG --> DEV[actuator device: stub / serial / sim]
```

- `edgegrip.runtime.live_run` wires capture, outbox, worker, router, conflict gate, safety
  brakes, monitoring and actuator into a single long-running process. It also writes
  telemetry/evidence/result documents and uses helper classes in one large module.
- `delivery.worker` can read provider config from `PROVIDERS_CONFIG` or
  `ROUTER_ENDPOINTS`; `routing.Router` uses `providers` and writes optional telemetry.
- Provider management is handled by `providers.manager.ProviderManager` and the
  `providers.registry` file (`providers.yaml`). `providers.registry` also contains
  validation and public-view secret redaction.
- `edgegrip.models.registry` provides pinned manifest handling and artifact loading and
  contains a small FastAPI `/health` builder for model servers. `edgegrip.decisions`
  consumes models for the tree/decision-log cascade.

## 4. Robot Lab simulated picking flow

```mermaid
flowchart TD
    UI[ui/static #/robot-lab] --> API[robot_lab.api router]
    API --> ENG[robot_lab.engine.RobotLabEngine]
    ENG --> PER[perception adapters: mock / Grounding DINO / simulator RGB]
    PER --> CAL[calibration homography]
    CAL --> INV[inventory + tracking]
    INV --> SEL[target_selector]
    SEL --> GRASP[grasp planner/validator]
    GRASP --> MOTION[motion planner/kinematics/collision]
    MOTION --> SAFE[safety controller]
    SAFE --> EXEC[MotionExecutor]
    EXEC --> BE{SimulationBackend}
    BE --> MOCK[MockBackend deterministic]
    BE --> PB[PyBulletBackend]
    PB --> SIM[edgegrip.simulation.SimulationEngine]
    SIM --> URDF[arm + gripper + tool URDFs]
    ENG --> TASK[TaskStore / task lifecycle]
    ENG --> METRIC[LabMetrics]
```

- The API router owns request models, error mapping and returns `simulation_only` labels.
- `RobotLabEngine` owns a single backend, a re-entrant state lock, a non-blocking motion
  lock, task store, inventory, safety and metrics. Default backend preference is `auto`:
  PyBullet when importable, otherwise `MockBackend` with a recorded warning.
- The perception pipeline is wrapped behind `PerceptionResult`; default mode is mock
  fixture projection. Real modes fail rather than fabricating results.
- The motion/grasp modules in `robot_lab` form a second planning layer in front of
  `SimulationEngine`; `robot_lab.motion.kinematics` delegates FK/IK to
  `edgegrip.simulation` but the planner/collision checkers are separate.
- `PyBulletBackend` constructs `SimulationConfig` from `robot_lab.config.LabConfig`,
  loads tool URDFs from `robot_lab/assets/tools`, and drives the simulation through
  `SimulationEngine` methods (`add_urdf_object`, `select_tool`, joint commands, step,
  render, scene).

## 5. Simulation V2 standalone flow

```mermaid
flowchart LR
    CLI[simulation.__main__] --> ENG[SimulationEngine]
    ENG --> CFG[SimulationConfig / robot.json]
    ENG --> LOAD[robot.loader URDF model]
    ENG --> WORLD[physics.world PhysicsWorld -> PyBullet]
    ENG --> KIN[robot.kinematics FK/Jacobian]
    ENG --> PLAN[planning IK + collision + RRT/Cartesian + trajectory]
    ENG --> GRIP[grippers + ToolChanger]
    ENG --> CTRL[joint/trajectory/gripper controllers]
    ENG --> ENV[environment workcell/objects/obstacles]
    ENG --> SEN[sensors RGB-D / SensorManager]
    ENG --> SAFE[safety limits/e-stop]
    ENG --> TASK[tasks pick/place/task_manager]
    ENG --> TELEM[telemetry events/metrics]
```

`SimulationEngine.start()` connects PyBullet, loads the arm URDF, validates joint names
against `RobotKinematics`, loads dynamics and scene, and `step()` advances physics and
telemetry. The CLI supports `--headless`, `--gui`, `--gripper`, `--pick-and-place`,
`--steps`, `--json`. `edgegrip.simulation` has no dependency on FastAPI or `ui`.

## 6. Vision and fleet flows

- **Vision:** `ui/server.py` lazily builds `edgegrip.vision.service.build_analyzer()`,
  which selects `MirageBackend` or `GroundingDinoBackend` from config. The router exposes
  `/api/vision/status`, `/api/vision/analyze`, `/api/vision/warmup`; backend failures map
  to 500/503-style responses and the service labels unavailable mode instead of crashing
  the console. GroundingDino backend reuses `edgegrip.perception`.
- **Fleet:** `ui/server.py` lazily creates `FleetManager`; `fleet/api.py` exposes machine
  CRUD, connection test/scan, monitor, deploy/rollback/stop, prepare-vm, jobs and status.
  Deploy uses SSH/subprocess through `fleet.ssh`/`deploy`. This is an optional operational
  surface and is tested with fakes/mocks offline.

## 7. Observed architectural problems in the current design

- **API layer is not thin:** `ui/server.py` mixes route definitions, validation,
  confirmation rules, exception translation and orchestration; it directly constructs
  console/data/provider objects.
- **UI owns domain access:** `ui/console.py`, `ui/data.py`, `ui/_extras.py` read SQLite
  files directly and contain demo/live business logic; `ui` imports many domain packages.
- **Missing interfaces at several seams:** perception, simulation backend and provider
  have interfaces/protocols, but data sources, device repositories and decision/model
  storage are often concrete classes coupled to SQLite/HTTP/FastAPI.
- **Layering leaks:** `models.registry.build_health_app` creates a FastAPI app inside a
  domain registry; `ui.data` imports an actuator transport; `edgegrip.providers` imports
  `inference.mock_server`.
- **Configuration spread:** env reads exist in at least 64 places across `src` and `ui`;
  configuration is duplicated in dataclass defaults, `.env.example`, `providers.yaml`,
  `config/*.json`, and `robot_lab/config.py` mirroring simulation assets.
- **Large modules:** `decisions/tree.py` (58 KB), `runtime/live_run.py` (50 KB),
  `ui/console.py` (38 KB), `ui/data.py` (36 KB), `routing/bandit.py` (34 KB),
  `robot_lab/engine.py` (33 KB) and `ui/static/app.js` (2,853 lines) combine multiple
  concerns.
- **Duplication:** compatibility `src/perception` shim (intentional), arm/camera config
  mirrored between `robot_lab/config.py` and `simulation/assets/config/robot.json`, and
  separate Robot Lab vs Simulation collision/motion/kinematics layers.
- **Error/logging inconsistency:** 157 broad `except Exception` sites; logging is ad hoc
  (prints in CLIs, custom event logs, string warnings) rather than a shared logging
  contract.
- **No package-level import cycle found** in the contract scan, but there are strong
  two-way conceptual couplings (UI <-> domain concrete classes) and internal module
  coupling that make extraction harder.

## 8. Functionality that must be preserved

1. Existing dashboard endpoints, security checks (Host/Origin/CSRF/token/read-only/audit),
   demo banner and SPA screens.
2. Phase 1–5b edge pipeline semantics: outbox-before-publish, dedup, provider routing and
   failover, claim-before-send, decision gate, actuator policy and device protocol.
3. Robot Lab simulation-only guarantees, mock/perception labels, autonomy modes, task
   lifecycle, task history, lock behavior, and PyBullet fallback.
4. Simulation V2 six-axis arm/gripper URDFs, limits, tool changer, scene, camera and CLI.
5. Phase 7 provider registry/adapters, Phase 8 model/decision/tree/bandit behavior,
   Phase 9 console API/contracts, Phase 10 fleet behavior.
6. Test contract: all 343 tests collected via `scripts/check_docs.py` mapping and existing
   README IDs, with gated tests remaining skipped/deselected when dependencies are absent.

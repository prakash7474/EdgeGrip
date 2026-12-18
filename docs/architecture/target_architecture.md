# Target architecture

## 1. Goals and constraints

- Keep the working application and existing public APIs until their migrations are
  complete.
- Make `edgegrip.simulation` (Simulation V2) the **only** simulation implementation.
- Separate HTTP/API concerns, orchestration, domain logic and infrastructure.
- Centralize configuration, logging, exceptions, events and shared interfaces.
- Avoid empty folders: every package below has an owner and a concrete contract.
- Keep current package names as compatibility facades during migration; do not rename or
  delete them in Phase 0 or without an approved migration step.

## 2. Proposed package tree

```text
EdgeGrip/
├── src/
│   └── edgegrip/
│       ├── core/
│       │   ├── config/
│       │   ├── logging/
│       │   ├── exceptions/
│       │   ├── events/
│       │   └── interfaces/
│       ├── api/
│       │   ├── routes/
│       │   ├── middleware/
│       │   ├── dependencies/
│       │   ├── schemas/
│       │   └── app.py              # assembly only; imports routers
│       ├── perception/
│       │   ├── detection/
│       │   ├── tracking/
│       │   ├── cameras/
│       │   ├── adapters/
│       │   └── services/
│       ├── simulation/             # existing V2 package stays authoritative
│       │   ├── physics/
│       │   ├── robot/
│       │   ├── grippers/
│       │   ├── control/
│       │   ├── planning/
│       │   ├── environment/
│       │   ├── sensors/
│       │   ├── tasks/
│       │   ├── safety/
│       │   └── telemetry/
│       ├── manipulation/
│       │   ├── grasp/
│       │   ├── motion/
│       │   ├── trajectory/
│       │   └── execution/
│       ├── orchestration/
│       │   ├── task_manager/
│       │   ├── pipeline/
│       │   └── providers/
│       ├── infrastructure/
│       │   ├── database/
│       │   ├── messaging/
│       │   ├── storage/
│       │   └── cloud/
│       ├── application.py          # composition root / factories
│       └── <existing packages retained temporarily as facades>
├── assets/                         # shared visual/URDF/config assets if consolidated
├── ui/                             # SPA static files + thin UI adapter only
├── tests/
├── scripts/
├── docs/
├── config/                         # keep current config/ name; example configs
├── requirements/                   # optional grouping of existing requirements-*.txt
├── pyproject.toml
└── README.md
```

### Namespace decision

The current repository already has working packages with distinct names
(`actuator`, `capture`, `conflict`, `decisions`, `delivery`, `fleet`, `inference`,
`models`, `monitoring`, `providers`, `robot_lab`, `routing`, `runtime`, `vision`).
The target tree folds these concerns into the namespaces above through small
re-export adapters first, then moves implementations once tests cover both paths.

## 3. Package contracts

### `edgegrip.core`

| Subpackage | Responsibility | Owns | Must not own | Depends on |
|---|---|---|---|---|
| `config` | Load/validate settings from env and files into typed objects | settings dataclasses, env parsing, defaults, path resolution | business rules, FastAPI objects, database handles | stdlib + pydantic where already used |
| `logging` | Structured logger factory, redaction helpers, request/run context | logger setup and log formatting | business decisions | stdlib logging |
| `exceptions` | Stable error taxonomy | domain/application/infrastructure error base classes and mapping metadata | HTTP status codes in domain classes | none |
| `events` | Domain event definitions and in-process publisher/subscriber contracts | event dataclasses, publisher protocol | database or MQTT details | interfaces |
| `interfaces` | Protocols shared across layers | repository, storage, provider, camera, actuator, perception and simulation backend protocols | implementations | stdlib typing |

Public interfaces (target): `Settings`/`load_settings`, `get_logger`, `AppError` and
subclasses, `Event`/`EventBus`, and `Protocol` definitions for external seams.

### `edgegrip.api`

| Subpackage | Responsibility | Owns | Must not own | Depends on |
|---|---|---|---|---|
| `routes` | HTTP endpoint declarations; translate request to one application call | path/query/body binding, response models, HTTP status mapping | SQL, file access, simulation loops, provider construction | `dependencies`, `schemas`, `application` services |
| `middleware` | Security gate, request logging/context, error handler | Host/Origin/CSRF/token checks, audit middleware, sanitized error response | business logic | `core`, `infrastructure` audit repository |
| `dependencies` | Dependency injection providers for routers | factories that resolve services from app state/settings | route behavior | `application` |
| `schemas` | Pydantic request/response contracts | API DTOs and validation constraints | domain state mutation | pydantic |
| `app.py` | Build FastAPI app and include routers | router registration, static mount, startup wiring | feature logic | `routes`, `middleware`, `dependencies` |

### `edgegrip.perception`

| Subpackage | Responsibility | Owns | Must not own | Depends on |
|---|---|---|---|---|
| `detection` | Grounding DINO detector, model loader, prompts, image validation | detection model adapter | task decisions, HTTP routes | `core`, optional torch/transformers |
| `tracking` | Stable track ids and object lifecycle | tracking state machine | grasp or task state | `core` |
| `cameras` | Camera capture and calibration helpers | frame sources, pinhole/homography helpers | robot motion | `core` |
| `adapters` | Convert detections to perception result contracts (mock, simulator RGB, real) | adapter selection and labelled source metadata | UI or FastAPI | `interfaces`, detection |
| `services` | Perception use-case orchestration (detect, annotate, return result) | service API used by Robot Lab/vision | transport details | detection/adapters |

Public interfaces: `PerceptionService.detect(...)`, `PerceptionResult`, `CameraSource`,
`PerceptionBackend` protocol, calibration mapping functions. `src/perception` remains a
compatibility shim until Phase M9.

### `edgegrip.simulation`

Keep the existing V2 package layout as the authoritative simulation. Its target
contract is unchanged:

- **Owns:** physics world/configuration, six-axis arm URDF/model, FK/IK/dynamics,
  grippers/tool changer, controllers, planning, workcell/objects/obstacles, cameras,
  safety, pick/place tasks, telemetry, `SimulationEngine`.
- **Must not own:** FastAPI, UI, MQTT, provider routing, Robot Lab task state,
  physical actuation, or a second robot model.
- **Depends on:** stdlib, numpy, optional `pybullet`; import `core` only for shared
  config/logging/exceptions after migration.
- **Public interfaces:** `SimulationEngine`, `SimulationConfig`, `load_robot_spec`,
  `SimulationBackend` implementation contract (via Robot Lab adapter), CLI.
- **Rule:** no other package may load its own copy of arm/gripper URDFs or duplicate
  arm dimensions.

### `edgegrip.manipulation`

| Subpackage | Responsibility | Owns | Must not own | Depends on |
|---|---|---|---|---|
| `grasp` | Grasp geometry, candidate generation, validation and selection | grasp candidates, grasp result | perception model or physics engine | `core`, geometry helpers |
| `motion` | Motion planning, collision checking, kinematics facade | joint paths, collision reports, IK/FK facade over simulation | simulation world or API | `simulation.robot`, `simulation.planning` |
| `trajectory` | Time-parameterized path/trajectory conversion | waypoint/trajectory contracts | low-level motor control | `motion` |
| `execution` | Execute validated plan through backend protocol, verify lift/contact | execution result, backend boundary calls | HTTP or UI | `interfaces`, backend protocol |

This package is the target home for `robot_lab/grasp`, `robot_lab/motion` and executor
logic. During migration, `robot_lab` keeps its public imports as facades.

### `edgegrip.orchestration`

| Subpackage | Responsibility | Owns | Must not own | Depends on |
|---|---|---|---|---|
| `task_manager` | Robot Lab task records, transitions, reservations, history | task store, lifecycle rules | grasp math or physics | `core` |
| `pipeline` | Edge capture → outbox → publish → worker → route → claim → gate → actuate flows | pipeline coordination, live-run orchestration | transport driver internals or SQL schema details | `infrastructure`, domain services |
| `providers` | Provider registry/manager/router contracts | provider selection, failover, health/bandit policy | HTTP server startup or UI | `infrastructure.cloud`, `core` |

`edgegrip.routing`, `delivery`, `conflict`, `runtime`, `providers`, `decisions` and
`robot_lab.engine` are migrated behind these orchestration services.

### `edgegrip.infrastructure`

| Subpackage | Responsibility | Owns | Must not own | Depends on |
|---|---|---|---|---|
| `database` | SQLite repositories, transactions, migrations/read helpers | SQL statements and connection handling | domain decisions | `core`, sqlite3 |
| `messaging` | MQTT publisher/worker transport and message serialization | broker client, topics, ack handling | routing policy | paho-mqtt, `core` |
| `storage` | Filesystem artifacts, manifests, model/decision files, image frames | paths, safe file IO, SHA verification | model math | `core` |
| `cloud` | HTTP cloud provider clients, auth headers, retries | provider HTTP adapters | provider selection policy | `providers` contracts, `core` |

### `edgegrip.application.py`, `ui/`, and remaining packages

- `application.py`: composition root. Builds settings, repositories, services, simulation
  and routers. No business logic.
- `ui/`: serves static SPA assets and, if kept, a thin transport adapter. It must not read
  SQLite directly after migration; UI endpoints call application services through
  `edgegrip.api`.
- Existing `models`, `decisions`, `actuator`, `fleet`, `vision`, `inference`,
  `capture`, `monitoring` stay as domain/adaptor packages; their concrete IO moves to
  `infrastructure` and their public facades remain until callers are migrated.
- `assets/`: only if shared across packages; simulation-specific assets may stay under
  `simulation/assets` because package data and relative ownership are clear.
- `config/` keeps existing name and files. `requirements/` is optional; if introduced,
  keep root requirement filenames as pointers to avoid breaking commands.

## 4. Mapping from current code to target

| Current | Target owner | Migration style |
|---|---|---|
| `ui/server.py` routes | `edgegrip.api.routes` + `application` | move route groups one at a time; keep `/api/*` paths unchanged |
| `ui/security.py`, middleware block | `edgegrip.api.middleware` | move security policy and audit interface |
| `ui/console.py`, `ui/data.py`, `ui/_extras.py` SQL reads | `infrastructure.database` repositories + orchestration services | introduce read repositories; UI calls services |
| `edgegrip.capture` | `orchestration.pipeline` + `infrastructure.storage` | keep package facade |
| `edgegrip.delivery` | `infrastructure.messaging` + `orchestration.pipeline` | split outbox/MQTT IO and worker flow |
| `edgegrip.routing` | `orchestration.providers` + `core.interfaces` | keep public router/failover behavior |
| `edgegrip.conflict` | `infrastructure.database` + `orchestration.pipeline` | keep claim/gate semantics in one transaction boundary |
| `edgegrip.actuator` | domain policy + `infrastructure` device adapters | preserve protocol and claim-before-send |
| `edgegrip.simulation` | stays in `edgegrip.simulation` | no second simulation; only internal boundary cleanup |
| `edgegrip.robot_lab` | `perception`, `manipulation`, `orchestration.task_manager`, `api` | keep facade until all callers/tests move |
| `edgegrip.perception` | `edgegrip.perception.*` subpackages | move files gradually; shim stays |
| `edgegrip.vision` | `perception.services` + vision adapters/routes | preserve `/api/vision/*` |
| `edgegrip.providers` | `orchestration.providers` + `infrastructure.cloud` | split registry/manager from HTTP adapters |
| `edgegrip.models` / `decisions` | domain services + `infrastructure.storage` | remove FastAPI app factory from registry; expose health payload only |
| `edgegrip.fleet` | optional operational domain under `orchestration`/`infrastructure` | keep routes; isolate subprocess/SSH |
| `edgegrip.inference` | `infrastructure`/`orchestration` servers | keep as deployable servers, not imported by UI/domain except via contract |
| `edgegrip.runtime` | `orchestration.pipeline` | split `live_run.py` by responsibility |
| root requirements/config/docs | `config/`, `requirements/` (optional), `docs/` | no breaking renames |

## 5. Target dependency direction

```text
api -> application/orchestration -> domain packages -> core/interfaces
api -> core schemas/exceptions
orchestration -> infrastructure -> core
manipulation -> simulation (robot model/planning contracts) + core
simulation -> core (optional) + stdlib/numpy/pybullet only
infrastructure -> core + external libs
ui -> static only (after migration); no domain imports
```

No package may import `ui`, `api.routes`, or FastAPI from `simulation`, `manipulation`,
`perception.detection`, `models` or `decisions`.

## 6. Definition of done for architecture

- Each target package has explicit public interfaces and tests at its boundary.
- No duplicate simulation package and no duplicate arm/gripper configuration source.
- API routes only validate/translate and delegate to one service call.
- Repositories alone execute SQL; domain and API layers use repository interfaces.
- Configuration is loaded through `core.config` (with compatibility re-exports during
  migration), and logging is structured and consistent.
- Existing API paths, database schemas and user-visible behavior are unchanged unless a
  separately approved phase changes them.

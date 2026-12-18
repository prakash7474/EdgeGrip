# Dependency map and architecture boundaries

## 1. Actual package dependency graph

Derived from an AST scan of `src/edgegrip/**/*.py` on 2026-12-18. Edges point from the
left package to imported `edgegrip` packages (same-package and stdlib imports omitted).

| Package | Imports (edgegrip packages) | Files | Approx. lines |
|---|---|---:|---:|
| `(root)` | `capture`, `inference` | 2 | 333 |
| `actuator` | — | 10 | 1,722 |
| `capture` | — | 2 | 224 |
| `conflict` | — | 3 | 287 |
| `decisions` | `models` | 4 | 2,032 |
| `delivery` | `inference`, `providers`, `routing` | 6 | 720 |
| `fleet` | — | 10 | 2,457 |
| `inference` | — | 9 | 1,118 |
| `models` | — | 2 | 847 |
| `monitoring` | — | 2 | 71 |
| `perception` | — | 12 | 981 |
| `providers` | `inference`, `routing` | 10 | 2,074 |
| `robot_lab` | `perception`, `simulation` | 28 | 5,114 |
| `routing` | `monitoring`, `providers` | 4 | 1,312 |
| `runtime` | `actuator`, `capture`, `conflict`, `delivery`, `providers`, `routing` | 2 | 1,248 |
| `simulation` | — | 49 | 4,426 |
| `vision` | `perception` | 9 | 1,405 |

Top-level `ui` imports:

| Module | Edgegrip/UI imports |
|---|---|
| `ui/server.py` | `decisions.log`, `fleet.api`, `fleet.manager`, `models.registry`, `providers.manager`, `providers.registry`, `robot_lab.api`, `robot_lab.engine`, `vision.api`, `vision.service`, `ui.console`, `ui.data`, `ui.run_control`, `ui.security` |
| `ui/console.py` | `decisions.log`, `models.registry`, `providers.registry`, `ui` |
| `ui/data.py` | `actuator.serial_actuator` |
| `ui/_extras.py` | `ui.console` |
| `ui/__main__.py` | `ui.data`, `ui.server` |
| `ui/run_control.py`, `ui/security.py` | only stdlib/UI-local |

### Notes

- No package-level import cycle exists in this scan. `robot_lab` -> `simulation` and
  `robot_lab` -> `perception` are one-way. `routing` <-> `providers` appears as two
  edges in the summary (`providers` imports `routing` and `routing` imports
  `providers`); verify at module level before refactoring because that is a real
  bidirectional coupling risk even if not a Python import loop.
- `providers` imports `edgegrip.inference.mock_server.app`, tying a provider module to a
  deployable FastAPI server module.
- `ui` is the largest cross-package hub and also contains direct SQLite reads and a
  direct actuator import.
- `robot_lab` depends on both `simulation` and `perception`; it is the bridge that ties
  the simulation package to API-facing picking behavior.
- `simulation` has **no** imports from other `edgegrip` packages, FastAPI or UI. This
  clean boundary should be preserved.

## 2. Internal coupling hotspots

| Hotspot | Evidence | Consequence |
|---|---|---|
| `ui/server.py` | 676 lines; builds app, constructs all sources/managers, defines all legacy routes and middleware | hard to test routes in isolation; changes in domain APIs touch one large file |
| `ui/console.py` + `ui/_extras.py` + `ui/data.py` | demo/live branches, direct SQLite connections (`ui/console.py:729`, `ui/data.py:466`, `ui/_extras.py:75`), dynamic method assignment | UI owns persistence knowledge and duplicate demo/live logic |
| `runtime/live_run.py` | 50 KB, defines monitor, providers, gate/candidate adapters, actuator builder and CLI | pipeline orchestration and infrastructure are mixed |
| `decisions/tree.py` | 58 KB, training/artifact/cascade/savings in one module | hard to reason about; broad changes risk Phase 8 contracts |
| `models/registry.py` | line 701 builds a FastAPI app | data/domain package depends on web framework; invalid boundary |
| `robot_lab` vs `simulation` | arm dimensions/limits in `robot_lab/config.py` mirror `simulation/assets/config/robot.json`; `robot_lab/motion` has separate kinematics facade/collision/planner | two sources of geometric truth can drift |
| `providers` <-> `routing` / `inference` | `providers` imports `routing` and `inference.mock_server`; `routing` imports `providers` | registry/selection/transport responsibilities overlap |

## 3. Allowed dependency rules

### Layer order (target)

```text
Layer 0: core (config, logging, exceptions, events, interfaces)
Layer 1: infrastructure (database, messaging, storage, cloud)
Layer 2: domain (simulation, perception.detection, manipulation, models, decisions,
                 actuator policy, routing policy, vision domain)
Layer 3: orchestration (task manager, pipeline, provider manager, Robot Lab engine)
Layer 4: api (routes, middleware, dependencies, schemas, app)
Layer 5: ui (static presentation only) and composition root (application.py)
```

Dependencies may point **downward only**: Layer N may import Layer N-1 or lower;
never upward. Cross-domain calls must go through `core.interfaces` protocols or
orchestration services. Exceptions to these rules must be listed as explicit migration
debt.

### Concrete rules

1. **API routes** must not contain SQL, file IO, robot math, simulation stepping, provider
   selection or direct object construction. Validate input, call a service, map errors.
2. **Middleware** handles cross-cutting HTTP concerns only: Host/Origin/CSRF/token,
   read-only, audit, request context, error serialization. It must not call domain logic.
3. **Controllers/services:** orchestration services coordinate use cases. They may call
   domain and infrastructure interfaces, but not FastAPI request/response objects.
4. **Repositories/infrastructure** own all SQL and external IO (SQLite, MQTT, filesystem,
   HTTP clients). Domain code must not call `sqlite3.connect` or `requests` directly.
5. **Simulation** must not depend on FastAPI, UI, MQTT, providers, Robot Lab, or a second
   robot model. It owns physics, kinematics, planning, grippers, scene and its URDFs.
6. **Robot control/manipulation** must not depend on dashboard code. It may depend on
   simulation/kinematics contracts and simulation backend protocols.
7. **Perception** communicates through `PerceptionResult`/detector protocols; model
   loaders are lazy and failures are typed. No perception module imports UI or task
   orchestration.
8. **Cloud providers** are accessed through provider abstractions (`Provider`/adapter
   interfaces). Selection/failover policy lives in routing/orchestration, not in HTTP
   adapter classes.
9. **Configuration** is loaded in `core.config` (or a named settings object per bounded
   context during migration). No new `os.getenv` at module import time in domain code.
10. **Shared contracts** (schemas/protocols/events) live in `core` and must not import
    implementations or web frameworks, preventing circular dependencies.
11. **UI** consumes HTTP APIs only; it must not import `edgegrip.*` or read databases.
12. **FastAPI** imports are limited to `api`, deployable server packages
    (`inference.mock_server`, `inference.real_server`, `perception.server`, `vision`
    transport) and `application.py`; never inside `models`, `decisions`, `simulation`,
    `manipulation`, or `infrastructure.database`.

## 4. Current violations to fix during migration

| Rule | Current violation | Priority |
|---|---|---|
| API thin | `ui/server.py` validates IDs, enforces confirmation rules and calls concrete managers inline | High |
| Repositories own SQL | `ui/console.py`, `ui/data.py`, `ui/_extras.py` connect to SQLite directly; several domain modules also open SQLite | High |
| Simulation independent | Holds; only risk is Robot Lab mirroring config/planning | Medium (drift) |
| No FastAPI in domain | `models.registry.build_health_app` builds FastAPI app | High |
| UI no domain imports | `ui/server.py` imports 10+ domain packages; `ui/data.py` imports actuator | High |
| Provider abstraction | `providers` imports `routing` and `inference.mock_server`; two-way conceptual overlap | High |
| Central config | 64 env reads across `src` and `ui`; duplicate pytest config in `pytest.ini` and `pyproject.toml` | Medium |
| No duplicate models | Robot Lab arm/camera/tool geometry duplicates simulation assets/values | Medium |
| Error/log consistency | 157 broad `except Exception` sites; ad hoc prints/logs | Medium |

## 5. Boundary verification plan

- Add an import-lint check (e.g. a small AST test) that fails on forbidden edges:
  `simulation -> {ui, api, fastapi}`; `ui -> edgegrip.*` after migration;
  `models/decisions -> fastapi`; `domain -> sqlite3` outside repositories.
- Preserve package import paths during migration with re-export facades so existing
  tests and user scripts keep working.
- Run the existing baseline after each package move and compare pass/skip/deselect
  counts to `test_baseline.md`.

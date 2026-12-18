# Technical debt register

Prioritization: **Critical** = blocks safe refactoring or breaks active functionality;
**High** = architectural violation or verified risk; **Medium** = maintainability/scaling
risk; **Low** = cleanup. Findings are based on the 2026-12-18 repository inspection.

| ID | Severity | Area | File(s) | Problem | Impact | Recommended fix |
|---|---|---|---|---|---|---|
| TD-01 | High | API layer | `ui/server.py` | One 676-line `create_app` defines all legacy routes, middleware, validation, confirmation checks, manager construction and route error mapping | Hard to test/change; routes cannot be reused without the whole UI; business logic in API | Split routes into `api/routes/*`, move policy/use cases to services, keep `create_app` as assembly only |
| TD-02 | High | UI persistence | `ui/console.py`, `ui/data.py`, `ui/_extras.py` | Direct `sqlite3.connect` in UI layer; demo/live logic duplicated across methods and dynamically patched classes | SQL changes leak into UI; poor test isolation; duplicate behavior risk | Move SQL into repository interfaces under `infrastructure/database`; make console a thin adapter |
| TD-03 | High | Domain imports FastAPI | `src/edgegrip/models/registry.py:701` | `build_health_app` constructs a FastAPI app inside the model registry | Domain/storage package depends on web framework; violates layer rules | Return health dict from registry; construct HTTP app in API/server layer |
| TD-04 | High | Simulation verification | `src/edgegrip/simulation/physics/world.py`, `engine.py`, `robot_lab/pybullet_backend.py` | PyBullet path is not exercised in the default Python 3.14 venv; previous runtime smoke needed removal of invalid `maxVelocities` and pick-and-place ended `GRASP_FAILED` (`TRACKING_ERROR` 2.25 rad) | Physics/pick behavior is unverified; hidden runtime bugs can reach users | Establish a working non-3.14 CI job with pybullet, fix tracking failure, run all 7 `pybullet` simulation + 2 robot_lab + 1 actuator PyBullet tests, record results |
| TD-05 | High | Config duplication | `src/edgegrip/robot_lab/config.py`, `src/edgegrip/simulation/assets/config/robot.json`, `simulation/config.py` | Arm dimensions, joint limits, camera pose/intrinsics, table height, and tool offsets are duplicated between Lab and Simulation | Geometry drift between planner and physics; misleading tests | Make `robot_lab` load arm/camera from V2 config/assets or generated shared settings |
| TD-06 | High | Bidirectional package coupling | `src/edgegrip/providers/` and `src/edgegrip/routing/` | `providers` imports `routing` and `inference.mock_server`; `routing` imports `providers`; provider management and transport overlap | Hard to change provider selection/registry without touching transport; potential circular import fragility | Define provider protocol and registry in orchestration; move HTTP transport to infrastructure/cloud; remove server import |
| TD-07 | High | Testing environment dependency | `tests/phase4/test_tc4_conflict.py`, `tests/test_ui_dashboard.py` | Subprocess tests rely on `edgegrip` being installed; before editable install, 3 tests failed with `ModuleNotFoundError` | Test suite appears broken on clean venv even though CI may differ | Make test helper set `PYTHONPATH=src` for child processes (or package installation step) and document setup |
| TD-08 | Medium | Large multi-responsibility modules | `decisions/tree.py` (58 KB), `runtime/live_run.py` (50 KB), `ui/console.py` (38 KB), `ui/data.py` (36 KB), `routing/bandit.py` (34 KB), `robot_lab/engine.py` (33 KB) | Training/artifacts/cascade, pipeline wiring, demo/live UI, and routing policy are mixed in large files | High cognitive load; risky partial edits; poor reuse | Extract cohesive submodules with interfaces; keep public facades; move gradually with tests |
| TD-09 | Medium | Duplicate simulation-adjacent planning | `robot_lab/motion/*`, `robot_lab/grasp/*` vs `simulation/planning/*` | Two kinematics/collision/motion layers; Robot Lab wrapper delegates FK/IK but reimplements planning/collision | Divergent plans/limits; duplicate tests and bugs | Consolidate shared contracts/geometry into `manipulation` and reuse V2 planners where appropriate |
| TD-10 | Medium | Configuration spread | 64 `os.getenv`/`os.environ` sites across `src` and `ui`; `.env.example`; `providers.yaml`; `config/*.json`; duplicated pytest config in `pytest.ini` and `pyproject.toml` | Hard to know effective config; inconsistent defaults/validation; two pytest sources of truth | Centralize via `core.config` typed settings; keep env var names compatible; keep one pytest config or make one authoritative |
| TD-11 | Medium | Error handling | 157 `except Exception` sites across `src`, `ui`, `tools`, `training` | Broad catches hide bugs and produce inconsistent failure behavior/responses | Review and narrow exceptions; map typed errors at API boundary; log context consistently |
| TD-12 | Medium | Logging inconsistency | `simulation/telemetry/events.py`, `robot_lab` warnings, `print` in CLIs, ad hoc `logging` | No shared structured logging/redaction contract | Add `core.logging` logger factory and use it in API/orchestration; keep domain event logs where they are part of contracts |
| TD-13 | Medium | Perception duplication/shim | `src/perception/` copies `edgegrip.perception` via star imports; old tests import `perception.*` | Two import paths, potential import-order confusion, documentation drift | Keep shim through M9, mark deprecated, migrate tests/tools to `edgegrip.perception`, remove only in approved cleanup |
| TD-14 | Medium | Direct SQLite in domain modules | `actuator/log.py`, `conflict/store.py`, `decisions/log.py`, `delivery/outbox.py`, `delivery/worker.py`, `runtime/live_run.py` | Persistence logic is embedded in domain/pipeline modules | Schema changes touch multiple modules; transaction boundaries hidden | Move schema/access to repositories under `infrastructure/database`; preserve semantics with transactional tests |
| TD-15 | Medium | Missing/shared interfaces | Data sources, decision/model storage, actuator devices, provider registry, camera sources | Some seams have protocols (`SimulationBackend`, providers), others are concrete classes | Tight coupling and hard mocking/reuse | Add protocols in `core.interfaces` and adapter implementations |
| TD-16 | Medium | Duplicate/unclear ownership of assets | Tool URDFs in `robot_lab/assets/tools`; simulation URDFs in `simulation/assets/urdf`; tool geometry catalog in `robot_lab/tools.py` | Ownership split between Robot Lab and Simulation | Packaging/deployment can omit needed assets | Decide asset ownership; reference from single config/manifest; verify package data |
| TD-17 | Low | Type hints | Older UI/domain modules use `Any` or untyped params/returns (e.g. `ui/server.py` manager args, `ui/console.py` methods) | Weaker static checks | Add `mypy`/pyright-friendly types incrementally at new boundaries |
| TD-18 | Low | Packaging/config hygiene | `pyproject.toml` packages only `src`; `ui`, `tools`, `training` are not packaged; `src/data/*.db`, `perception/` top-level exist | Deployment must include repo paths; confusing layout | Document runtime layout and package needs; exclude runtime data from packages; keep `ui` entry point explicit |
| TD-19 | Low | Test external tiers | Docker/Mosquitto, real model/VLM, hardware, webcam, Playwright, botocore skips | External tiers are unverified locally and only CI/optional runs cover some | Keep skips honest; document manual tiers; add CI jobs where credentials/services are available |
| TD-20 | Low | Documentation drift | Multiple historical audit/phase docs describe removed sims; test counts in README/docs differ from current 343 collected tests | Readers may trust stale counts or removed paths | Update docs as phases complete; keep `scripts/check_docs.py` authoritative; link this Phase 0 set from README |

## Recommended order for debt work

1. TD-07 and TD-04 first: make tests reproducible and get PyBullet physics verified.
2. TD-05, TD-06, TD-03: remove cross-layer leaks that block package extraction.
3. TD-01, TD-02, TD-14, TD-15: introduce API services/repositories behind existing
   endpoint contracts.
4. TD-08, TD-09, TD-10, TD-11, TD-12: split large modules and standardize config/errors/logging.
5. TD-13, TD-16, TD-17–TD-20: cleanup, asset ownership, typing and documentation.

## Not debt (intentional design)

- `src/perception` compatibility shim (documented legacy import path; keep until callers
  move).
- Simulation-only separation and absence of a path from Robot Lab to physical actuators.
- Explicit `mock` labels and refusal to fabricate perception results.
- Skipped tests for hardware, real cloud accounts, real models and Docker when those
  dependencies are absent.

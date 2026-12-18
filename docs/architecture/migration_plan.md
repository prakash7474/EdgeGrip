# Migration plan M0–M9

Phase 0 is complete when these docs are reviewed and approved. **Do not start M1 until
approval.** Each phase must keep the existing offline suite green (or at least record
the same pass/skip/deselect baseline) and keep old import paths/endpoints working through
facades until the final cleanup phase.

Baseline command for every phase:

```bash
SKIP_PHASE2_DOCKER_TESTS=1 venv/bin/python -m pytest -q -m "not real_model and not pybullet"
```

## M0 — Repository audit and architecture contracts (current)

1. **Objective:** inspect code, document current flows, simulation, debt, boundaries,
   tests and migration path without changing behavior.
2. **Files/packages affected:** read-only inspection of all packages; new
   `docs/architecture/*.md`.
3. **Dependencies:** none.
4. **Tasks:** finish inventory/import scan and test baseline; review and approve target
   architecture and boundaries; confirm no legacy simulation implementation remains.
5. **Expected outputs:** the eight Phase 0 documents; approved boundary rules; recorded
   baseline.
6. **Tests required:** run baseline offline pytest and `python -m scripts.check_docs`;
   do not claim untested paths.
7. **Acceptance criteria:** all docs present; no code/API/schema/asset changed; baseline
   recorded; no second simulator introduced.
8. **Risks / rollback:** risk of stale docs/incorrect assumptions; rollback is deleting
   only the new docs/architecture files after review. Preserve uncommitted user changes.

## M1 — Core foundation and shared interfaces

1. **Objective:** create `edgegrip.core` foundations without changing behavior.
2. **Files/packages affected:** `src/edgegrip/core/{config,logging,exceptions,events,interfaces}`;
   initial wrappers in `models`, `decisions`, `providers`, `routing`, `ui` to import
   core contracts instead of new concrete dependencies.
3. **Dependencies:** M0 approved.
4. **Tasks:** define typed settings loader; logger factory + redaction rules; error
   taxonomy; event contracts; protocols for repositories, message publisher, storage,
   provider adapter, perception detector and simulation backend. Add import-boundary
   checks as tests. Do not move existing modules yet.
5. **Expected outputs:** core package, interface protocols, thin compatibility re-exports,
   boundary test.
6. **Tests required:** full offline baseline; new unit tests for config validation,
   exception serialization, protocol conformance of existing implementations (e.g.
   `MockBackend`/`PyBulletBackend` satisfy `SimulationBackend`), import boundary test.
7. **Acceptance criteria:** existing callers unchanged; baseline pass counts unchanged;
   forbidden imports enforced in tests for newly written code.
8. **Risks / rollback:** config behavior drift/secret leaks; rollback removes core package
   and boundary wrappers; keep env var names and defaults identical.

## M2 — Unified EdgeGrip Simulation V2 mechanical model

1. **Objective:** make V2 the single source of arm/gripper geometry/configuration and
   remove Robot Lab config mirroring.
2. **Files/packages affected:** `simulation/assets/urdf/*`, `simulation/assets/config/robot.json`,
   `simulation/robot/*`, `robot_lab/config.py`, `robot_lab/motion/kinematics.py`,
   `robot_lab/assets/tools`, docs.
3. **Dependencies:** M1 (core interfaces/config).
4. **Tasks:** add a single robot/camera/tool manifest or derive LabConfig from V2 config;
   preserve `LabConfig` attributes as properties/fields; validate URDF/config at load;
   decide tool asset ownership and provide one reference; verify six-axis constants.
5. **Expected outputs:** one arm model/config source; Robot Lab gets identical geometry
   through shared loader; no duplicate URDF arm.
6. **Tests required:** V2 model tests, Robot Lab config/kinematics/grasp/motion tests,
   import/config consistency test asserting Lab and Simulation limits equal, full baseline.
7. **Acceptance criteria:** changing `robot.json` propagates consistently; all offline
   simulation/Robot Lab tests pass; no second arm URDF exists.
8. **Risks / rollback:** changed limits may break planning tests; rollback keeps old
   `LabConfig` defaults behind a feature flag/revert commit; do not delete old values
   until parity test passes.

## M3 — Physics engine and robot control

1. **Objective:** isolate physics/world and controllers behind stable contracts and get
   PyBullet execution verified in CI/local environment.
2. **Files/packages affected:** `simulation/physics/{world,collision,contacts,dynamics}.py`,
   `simulation/control/*`, `simulation/robot/*`, `simulation/engine.py`,
   `robot_lab/pybullet_backend.py`.
3. **Dependencies:** M2.
4. **Tasks:** define engine/world protocol adapters; keep `SimulationEngine` facade;
   remove direct PyBullet calls outside `physics`; add explicit unavailable error handling;
   establish a CI job with Python version where PyBullet wheel installs and run the 10
   `pybullet` tests; investigate/fix pick-and-place `TRACKING_ERROR` (2.25 rad) observed in
   smoke run.
5. **Expected outputs:** verified PyBullet backend; typed physics/control interfaces;
   documented smoke command/result.
6. **Tests required:** all offline baseline; pybullet-marked tests for simulation,
   Robot Lab and phase5b actuator; tracking-error regression test with recorded assertion.
7. **Acceptance criteria:** PyBullet job passes or failures are documented with exact
   test/status; no direct pybullet imports outside physics/optional adapter; offline
   counts unchanged.
8. **Risks / rollback:** PyBullet unavailable on some interpreters (observed Python 3.14
   build failure due missing Python.h); keep optional import and skip markers; rollback
   backend edits while retaining test failure records.

## M4 — Grippers and tool-changing system

1. **Objective:** stabilize gripper/tool-changer contracts and remove duplicated tool
   metadata.
2. **Files/packages affected:** `simulation/grippers/*`, `simulation/control/gripper_controller.py`,
   `robot_lab/tools.py`, `robot_lab/assets/tools`, `robot_lab/pybullet_backend.py`,
   `robot_lab/mock_backend.py`.
3. **Dependencies:** M2, M3 (physics attach/detach behavior).
4. **Tasks:** define gripper interface; centralize tool catalog/asset mapping; ensure
   attach/detach validation and collision checks; keep mock backend explicit; test both
   parallel and three-finger tools and tool URDF loading.
5. **Expected outputs:** one tool catalog/asset ownership, documented gripper contract,
   tests for both tools and detach.
6. **Tests required:** V2 gripper/tool-changer tests, `test_tool_changer_attaches_both_grippers_in_physics`
   (PyBullet job), Robot Lab UI/tool tests, full baseline.
7. **Acceptance criteria:** both grippers load and switch; tool assets resolved from one
   location; offline mock tests pass; PyBullet tool test passes in the PyBullet job.
8. **Risks / rollback:** asset path/package-data errors; rollback changes asset
   references/catalog in one commit; keep URDF files untouched until verified.

## M5 — Collision detection and motion planning

1. **Objective:** unify or clearly layer Robot Lab planning with V2 kinematics/planning
   and remove duplicate collision/planning logic where safe.
2. **Files/packages affected:** `simulation/planning/*`, `robot_lab/motion/*`,
   `robot_lab/grasp/*`, `src/edgegrip/manipulation/*` (new target facades).
3. **Dependencies:** M2, M4 (geometry/tools).
4. **Tasks:** define motion/grasp/execution interfaces; move generic collision/kinematics
   calls to V2 or shared manipulation package; keep deterministic rule-based selection;
   preserve `robot_lab` import paths as facades; add path/collision contract tests.
5. **Expected outputs:** unified planning contracts, no numeric drift, deterministic
   plan results for fixtures, documented which planner owns what.
6. **Tests required:** existing simulation planning/IK/collision tests; Robot Lab
   grasp/motion/decision/pick tests; full baseline; boundary import check.
7. **Acceptance criteria:** identical or better plan outcomes on existing fixtures;
   no duplicated constants; all offline tests pass.
8. **Risks / rollback:** behavior changes in candidate ordering/tolerance; keep fixture
   snapshots and revert per module; move code only with facade re-exports.

## M6 — Camera, sensors, and perception integration

1. **Objective:** centralize camera/calibration and perception adapter contracts while
   preserving mock/real labels and 503 behavior.
2. **Files/packages affected:** `simulation/sensors/*`, `robot_lab/calibration.py`,
   `robot_lab/perception.py`, `edgegrip/perception/*`, `src/perception`, `vision/*`.
3. **Dependencies:** M1 interfaces, M2 camera config.
4. **Tasks:** define `CameraSource`, `PerceptionBackend`, `PerceptionResult` contracts;
   derive calibration from shared camera config; keep `src/perception` shim delegated to
   `edgegrip.perception`; ensure unavailable model paths return explicit unavailable
   errors, never fake output.
5. **Expected outputs:** shared camera/calibration path; perception adapters behind
   protocols; preserved compatibility imports.
6. **Tests required:** `tests/perception`, `tests/vision`, Robot Lab perception tests,
   full baseline; optional real-model tests remain skipped unless explicitly enabled.
7. **Acceptance criteria:** labels/mock provenance unchanged; real mode failure behavior
   unchanged; shim import tests pass.
8. **Risks / rollback:** model import time/torch dependency; keep lazy imports and revert
   adapter changes independently.

## M7 — Autonomous pick-and-place workflow

1. **Objective:** move Robot Lab task orchestration/execution into clean task/execution
   packages and make pick-and-place reliably pass in simulation where supported.
2. **Files/packages affected:** `robot_lab/engine.py`, `tasks.py`, `safety.py`,
   `motion/executor.py`, `simulation/tasks/*`, target `orchestration/task_manager` and
   `manipulation/execution`.
3. **Dependencies:** M3–M6.
4. **Tasks:** extract task state machine and locks; preserve autonomy modes, approvals,
   stop/pause/resume, task history and duplicate-execution 409; wire execution through
   backend protocol; fix/verify lift/contact verification; preserve mock workflow.
5. **Expected outputs:** task manager service, execution contract, passing mock flow and
   verified PyBullet flow or documented limitation.
6. **Tests required:** Robot Lab pick/task tests, API tests, PyBullet pick-and-place tests,
   full baseline; smoke CLI check.
7. **Acceptance criteria:** all existing Robot Lab tests pass; no physical actuator path;
   task lifecycle and error states unchanged; any PyBullet failure documented.
8. **Risks / rollback:** concurrency/lock regressions and flaky physics; retain previous
   engine facade and revert extraction if duplicate-task or stop/pause tests fail.

## M8 — Backend, API, and UI integration

1. **Objective:** make API thin, move console/UI data access to services/repositories,
   and keep all endpoints/UI contracts unchanged.
2. **Files/packages affected:** `ui/server.py`, `ui/console.py`, `ui/data.py`,
   `ui/_extras.py`, `ui/security.py`, `ui/run_control.py`, `ui/static/*`,
   target `edgegrip/api/*`, `edgegrip/application.py`, repositories, `models` health
   factory, Robot Lab/vision/fleet routers.
3. **Dependencies:** M1, M5–M7; core interfaces.
4. **Tasks:** extract routes by domain; move security/middleware; introduce
   `application.py` factories; return health payload from `models.registry` instead of
   building FastAPI app; move SQL to repositories; keep demo/live split in services;
   document/update static asset contracts only if needed.
5. **Expected outputs:** thin `ui/server.py` (or removed after migration), API router
   modules, repository layer, improved test isolation.
6. **Tests required:** `tests/test_ui_dashboard.py`, `tests/test_ui_live_source.py`,
   parameter tests, phase7–10 API/UI tests, Robot Lab UI tests, vision/fleet API tests,
   full baseline; security/Host/Origin/CSRF/read-only/audit checks.
7. **Acceptance criteria:** route paths, status codes, JSON shapes, security behavior and
   SPA screens unchanged; UI no longer reads SQLite; domain packages have no FastAPI
   dependency; baseline passes.
8. **Risks / rollback:** request/response or security regressions; migrate one route group
   at a time with contract tests; rollback group by restoring old route registration via
   compatibility router.

## M9 — Legacy migration, cleanup, and full regression testing

1. **Objective:** remove compatibility facades/dead code only after all callers move;
   finish docs and full regression evidence.
2. **Files/packages affected:** `src/perception`, old wrappers/aliases, orphaned modules,
   docs/README, test table, optional requirements grouping.
3. **Dependencies:** M1–M8.
4. **Tasks:** confirm no callers of old paths; remove shims/facades in small commits;
   delete dead/duplicate assets/logs carefully within scope; update README test table via
   `scripts/check_docs.py`; run offline suite, PyBullet job, Docker broker tier where
   available, and optional gated tiers; record actual results.
5. **Expected outputs:** clean package layout matching target architecture, updated docs,
   complete test evidence, no duplicate simulation/config.
6. **Tests required:** full offline suite; `scripts/check_docs.py`; PyBullet-marked
   tests; broker tests with Docker/mock server if available; optional real-model/vision/
   hardware tests only with their dependencies and documented as skipped otherwise.
7. **Acceptance criteria:** all offline tests pass; gated tests skip honestly when
   unavailable; no legacy sim/duplicate arm model; no unintended API/schema change.
8. **Risks / rollback:** deleting an import path still used by external scripts; verify
   callers first; keep deprecation shim for one release or revert removal commit.

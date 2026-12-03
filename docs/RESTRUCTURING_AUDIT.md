# EdgeGrip Restructuring Audit

## Existing project structure

Top-level Python packages and entry points before restructuring:

- `actuator/` — actuator protocol, stub/serial/sim implementations, grip policy and actuation log.
- `decisions/` — agent protocol, SQLite decision log, decision-tree cascade.
- `models/` — pinned model registry and CLI.
- `edgegrip.capture/` — frame capture, HTTP inference client, settings, benchmark.
- `edgegrip.delivery/` — message format, SQLite outbox, publisher, worker.
- `edgegrip.routing/` — router, health/circuit breaker, providers, telemetry.
- `edgegrip.conflict/` — task context, conflict store, decision gate.
- `providers/` — provider registry, auth strategies, adapters, manager.
- `routing/` — contextual bandit and offline replay.
- `mock_server/`, `real_server/` — inference servers.
- `ui/` — FastAPI console.
- `training/`, `tools/`, `benchmarks/`, `scripts/` — optional tooling and diagnostics.
- `edgegrip.runtime.live_run.py`, `fault_drill.py` — runtime entry points.

## Module descriptions

- Capture and inference: `edgegrip.capture.camera`, `edgegrip.inference.client`, `edgegrip.inference.config`, `edgegrip.benchmark`.
- Delivery: `edgegrip.delivery.message`, `config`, `outbox`, `publisher`, `worker`.
- Routing and providers: `edgegrip.edgegrip.routing.router`, `config`, `telemetry`, `edgegrip.providers.base`, `http_provider`, `mock_provider*`; root `edgegrip.providers.registry`, `auth`, `adapters`, `manager`.
- Conflict handling: `edgegrip.conflict.context`, `store`.
- Decisions: `edgegrip.decisions.agent`, `edgegrip.decisions.log`, `edgegrip.decisions.tree`.
- Models: `edgegrip.models.registry`.
- Bandit: `edgegrip.routing.bandit`.
- Actuation: `edgegrip.actuator.*`.
- Runtime/UI: `live_run`, `ui.*`, `mock_server`, `real_server`.

## Dependency relationships

- `edgegrip.runtime.live_run.py` depends on capture, delivery, routing, providers, conflict and edgegrip.actuator.
- `edgegrip.delivery.worker` depends on capture, inference client, routing and edgegrip.providers.
- `edgegrip.providers.adapters` depends on `edgegrip.edgegrip.providers.base` and `http_provider`.
- `edgegrip.decisions.tree` depends on `edgegrip.decisions.agent`, `edgegrip.decisions.log`, `edgegrip.models.registry`.
- `ui.*` depends on decisions, models, providers, run control and data sources.
- Tests import the top-level modules directly.

## Duplicate or potentially overlapping modules

- `edgegrip.routing/` and `routing/`: complementary. `edgegrip.routing` is the EWMA router/failover implementation; `routing` is the Phase 8 bandit. They will both live under `edgegrip.routing`.
- `providers/` and `edgegrip.routing/providers/`: complementary. The root package is the Phase 7 registry/auth/manager; `edgegrip.routing/providers` contains the base provider protocol and HTTP adapter. They will be merged under `edgegrip.providers`.
- `edgegrip.capture/` and inference servers: complementary. Capture/client move to `edgegrip.capture` and `edgegrip.inference`; `mock_server` and `real_server` move under `edgegrip.inference`.
- `actuator/` and `firmware/`: complementary. Python actuator code moves to `edgegrip.actuator`; firmware stays under `hardware/firmware`.
- `edgegrip.runtime.live_run.py` and runtime entry points: `edgegrip.runtime.live_run.py` becomes `edgegrip.runtime.live_run`.

## Proposed destination of each module

- `actuator/*` -> `src/edgegrip/actuator/*`
- `decisions/*` -> `src/edgegrip/decisions/*`
- `models/*` -> `src/edgegrip/models/*`
- `edgegrip.capture/capture.py` -> `src/edgegrip/capture/camera.py`
- `edgegrip.capture/client.py` -> `src/edgegrip/inference/client.py`
- `edgegrip.capture/config.py` -> `src/edgegrip/inference/config.py`
- `edgegrip.capture/benchmark.py` -> `src/edgegrip/benchmark.py`
- `edgegrip.delivery/common.py` -> `src/edgegrip/delivery/message.py`
- `edgegrip.delivery/config.py` -> `src/edgegrip/delivery/config.py`
- `edgegrip.delivery/outbox.py` -> `src/edgegrip/delivery/outbox.py`
- `edgegrip.delivery/publisher.py` -> `src/edgegrip/delivery/publisher.py`
- `edgegrip.delivery/worker.py` -> `src/edgegrip/delivery/worker.py`
- `edgegrip.routing/router.py` -> `src/edgegrip/routing/router.py`
- `edgegrip.routing/config.py` -> `src/edgegrip/routing/config.py`
- `edgegrip.routing/telemetry.py` -> `src/edgegrip/monitoring/telemetry.py`
- `edgegrip.routing/providers/*` -> `src/edgegrip/providers/*`
- `edgegrip.conflict/*` -> `src/edgegrip/conflict/*`
- `providers/*` -> `src/edgegrip/providers/*`
- `routing/bandit.py` -> `src/edgegrip/routing/bandit.py`
- `mock_server/*` -> `src/edgegrip/inference/mock_server/*`
- `real_server/*` -> `src/edgegrip/inference/real_server/*`
- `edgegrip.runtime.live_run.py` -> `src/edgegrip/runtime/edgegrip.runtime.live_run.py`
- `firmware/` -> `hardware/firmware/`

## Risks of moving each module

- `PROJECT_ROOT` calculations in moved config modules need adjustment.
- Tests and scripts reference old module paths extensively.
- Docker and CI reference `mock_server` as a module and `mosquitto` volumes.
- `ui` and tests import `ui.*`; keeping `ui/` at the root avoids changing the documented console entry point.
- SQLite databases and logs must retain their relative locations.

## Existing test baseline

Baseline recorded with `SKIP_PHASE2_DOCKER_TESTS=1`:

- 173 passed
- 16 skipped
- 5 deselected (`real_model` and `pybullet` markers)
- 7 broker/Docker tests fail only when Docker is unavailable; they are skipped with the documented environment variable.
}
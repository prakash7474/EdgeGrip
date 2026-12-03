# EdgeGrip Restructuring Changelog

## Files moved

- `actuator/*` -> `src/edgegrip/actuator/*`
- `decisions/*` -> `src/edgegrip/decisions/*`
- `models/*` -> `src/edgegrip/models/*`
- `phase1_pipeline/*` -> `src/edgegrip/capture/*` and `src/edgegrip/inference/*`
- `phase2_reliability/*` -> `src/edgegrip/delivery/*`
- `phase3_router/*` -> `src/edgegrip/routing/*` and `src/edgegrip/providers/*`
- `phase4_conflict/*` -> `src/edgegrip/conflict/*`
- `providers/*` -> `src/edgegrip/providers/*`
- `routing/*` -> `src/edgegrip/routing/*`
- `mock_server/*` -> `src/edgegrip/inference/mock_server/*`
- `real_server/*` -> `src/edgegrip/inference/real_server/*`
- `live_run.py` -> `src/edgegrip/runtime/live_run.py`
- `fault_drill.py` -> `scripts/diagnostics/fault_drill.py`
- `firmware/` -> `hardware/firmware/`
- `architecture-diagram.svg` -> `docs/assets/architecture-diagram.svg`

## Imports changed

- All application imports now use the `edgegrip.*` package namespace.
- Tests and scripts were updated to the new module paths.
- `ui/` remains at the repository root and imports `edgegrip.*`.

## Configuration changes

- Added `pyproject.toml` with src-layout package discovery.
- Updated `pytest.ini` to include `src` and `.` on `pythonpath`.
- Updated CI mock-server invocation and Dockerfile paths.

## Compatibility changes

- Module execution commands changed from top-level packages to `edgegrip.*` (for example `python -m edgegrip.models.registry`).
- Default outbox database path changed to `data/outbox.db`.
- Default decision database references in affected tests were updated to `decisions.db`.

## Files archived

- None. Old top-level package directories were removed after migration.

## Tests executed

- `SKIP_PHASE2_DOCKER_TESTS=1 python -m pytest -q -m "not real_model and not pybullet"`

## Test results

- 173 passed
- 16 skipped
- 5 deselected

## Known issues

- Docker/broker, real-model, hardware and webcam tests remain skipped in this environment.
- Optional PyBullet tests remain skipped because pybullet is not installed.
}
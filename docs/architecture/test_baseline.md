# Test baseline

Date recorded: 2026-12-18
Environment: Linux/WSL workspace, project `venv` using Python 3.14.4, `edgegrip` installed
editable in that venv (`venv/bin/pip install -e . --no-deps`), `pybullet` not installed
in `venv`.

## 1. Commands executed and actual results

### Offline suite (recorded from `logs/pytest_full.log`)

```bash
SKIP_PHASE2_DOCKER_TESTS=1 venv/bin/python -m pytest -q -m "not real_model and not pybullet"
```

Result: **308 passed, 19 skipped, 16 deselected, 13 warnings in 161.91s** (exit code 0).

### Documentation consistency check

```bash
venv/bin/python -m scripts.check_docs
```

Result: `Documentation check passed: 343 collected tests map to 171 README rows (171 IDs).`

### Notes on first run

A first offline run before editable install had 3 failures (2 Phase 4 subprocess tests,
1 UI subprocess bind test) because child processes could not import `edgegrip`
(`ModuleNotFoundError`). After `venv/bin/pip install -e . --no-deps`, those 3 tests passed
and the full rerun was green. This is an environment/test-harness issue (TD-07), not a
recorded code regression.

## 2. Collection map (343 tests)

| Test location / tier | Collected | Selected by `-m` filter | External/gated notes |
|---|---:|---:|---|
| `tests/perception` | 19 | 18 | 1 `real_model` deselected |
| `tests/simulation` | 43 | 36 | 7 `pybullet` deselected |
| `tests/robot_lab` | 33 | 31 | 2 `pybullet` deselected |
| `tests/phase5b` | 32 | 31 | 1 `pybullet` deselected; 2 hardware-gated skip |
| `tests/vision` | 35 | 34 | 1 `real_model` deselected |
| `tests/phase4` | 12 | 12 | subprocess tests require importable package |
| `tests/phase3` | 13 | 13 | 1 broker/Docker skip |
| `tests/phase2` | 6 | 6 | all 6 skipped via `SKIP_PHASE2_DOCKER_TESTS=1` |
| `tests/phase7` | 39 | 39 | 2 botocore skips, 1 real-account skip |
| `tests/phase8` | 32 | 32 | 3 real-VLM/token/outcome skips |
| `tests/phase9` | 14 | 14 | 1 Playwright skip |
| `tests/phase10` | 19 | 19 | 1 Docker daemon skip |
| Root `tests/*` files | 46 | 42 | 4 `real_model` deselected; 2 skipped (webcam, Playwright) |
| **Total** | **343** | **308 passed + 19 skipped** | **16 deselected** |

Deselected markers: 10 `pybullet` tests (1 phase5b, 2 robot_lab, 7 simulation) and
6 `real_model` tests (`tests/test_real_model.py` ×4, `tests/perception/test_real_model.py`
×1, `tests/vision/test_vision_real.py` ×1).

## 3. Skipped tests in the recorded run (19)

| File/test | Count | Reason |
|---|---:|---|
| `tests/phase10/test_tc10_docker_sshd.py` | 1 | Docker daemon unavailable |
| `tests/phase2/test_tc2_1..6` | 6 | Phase 2 Docker/broker tests skipped (`SKIP_PHASE2_DOCKER_TESTS=1`) |
| `tests/phase3/test_tc3_extra.py` | 1 | broker/docker required |
| `tests/phase5b/test_tc5b_actuator.py` | 2 | hardware/firmware serial rail not present |
| `tests/phase7/test_tc7_adapters.py`, `test_tc7_auth.py` | 2 | optional `botocore` missing |
| `tests/phase7/test_tc7_auth.py` | 1 | real cloud accounts/credentials needed |
| `tests/phase8/test_tc8_real.py` | 3 | real VLM agent / billing / physical outcome labels needed |
| `tests/phase9/test_tc9_console.py` | 1 | Playwright not installed |
| `tests/test_phase6_classification.py` | 1 | webcam + physical parts needed |
| `tests/test_ui_dashboard.py` | 1 | Playwright not installed |
| **Total** | **19** | |

## 4. Feature-to-test mapping and preservation contract

| Feature area | Main tests | Offline status |
|---|---|---|
| Phase 1 inference contract | root `test_tc1_1..4`, `tests/test_phase5a_token.py` | passed (offline) |
| Phase 2 delivery/broker | `tests/phase2/*` | skipped (needs Mosquitto/Docker) |
| Phase 3 routing/failover | `tests/phase3/*` | offline tests passed; broker integration skipped |
| Phase 4 conflict/gate | `tests/phase4/test_tc4_conflict.py` | passed (12 tests; subprocess tests require package importable) |
| Phase 5b actuator/protocol | `tests/phase5b/*` | offline passed; 1 pybullet deselected; hardware skipped |
| Phase 6 dataset/training | `tests/test_phase6_classification.py`, tools/training tests | offline passed; webcam skipped |
| Phase 7 providers/auth | `tests/phase7/*` | offline passed; optional/real skips |
| Phase 8 models/decisions/bandit | `tests/phase8/*` | offline passed; real skips |
| Phase 9 console | `tests/phase9/*` | offline passed; Playwright skip |
| Phase 10 fleet/deploy | `tests/phase10/*` | offline passed; Docker daemon skip |
| Dashboard/UI APIs | `tests/test_ui_dashboard.py`, `test_ui_live_source.py` | offline passed; Playwright skip |
| Perception M1 | `tests/perception/*` | 18 offline passed; 1 real_model deselected |
| Vision/Mirage | `tests/vision/*` | 34 offline passed; 1 real_model deselected |
| Simulation V2 | `tests/simulation/*` | 36 offline passed; 7 pybullet deselected |
| Robot Lab simulation-only picking | `tests/robot_lab/*` | 31 offline passed; 2 pybullet deselected |

## 5. PyBullet and simulation smoke evidence (separate from offline suite)

- Default `venv` (Python 3.14) lacks `pybullet`; `pip install pybullet` failed to build
  because `Python.h` is missing. All `pybullet` tests remain deselected, not reported as
  passing.
- In a temporary Python 3.11 environment with PyBullet 3.2.7, a CLI smoke run
  (`PYTHONPATH=src python -m edgegrip.simulation --headless --steps 240 --pick-and-place --json`)
  loaded the six-axis arm and stepped the world. The pick-and-place task ended
  `GRASP_FAILED`; `pre_pick` reported `TRACKING_ERROR` with final error 2.25091 rad vs
  0.0800 rad limit.
- That smoke run first hit an invalid PyBullet keyword (`maxVelocities`) in
  `simulation/physics/world.py`; the working tree now omits it. The full `pybullet`-marked
  pytest tests were **not** executed as part of this baseline.

## 6. What the baseline does not verify

- Real cloud latency/credentials, real VLM/model inference, real hardware/firmware,
  webcam capture, real browser screenshots, Docker/Mosquitto broker tier.
- Physical robot behavior, payload (2 kg design target only), or real grasp success.
- PyBullet physics/pick-and-place correctness until the 10 marked tests run in an
  environment with a working PyBullet install.

## 7. Refactoring acceptance rule

Every migration phase must rerun the offline command and report the same counts
(308 passed / 19 skipped / 16 deselected) unless a phase deliberately changes tests with
approval. Skipped/deselected tests must stay skipped/deselected with their reason, never
be reported as passed.

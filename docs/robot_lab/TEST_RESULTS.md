# Robot Lab test results

Every number below was produced in this workspace with the commands shown.
Nothing is copied from a vendor datasheet or estimated. Re-run the commands to
reproduce them.

## Environment

| Item | Value |
|---|---|
| OS | Linux (WSL) |
| Python | 3.14.4 (project virtualenv `venv/`) |
| PyBullet | **not installed** — `No module named 'pybullet'`; PyBullet tests skip with that reason |
| torch / transformers | not installed; real Grounding DINO and SAM 2 not executed |
| Robot Lab backend used | `mock` (deterministic, no physics) |
| Perception used | `mock` (fixture projection), plus gated 503 path test |
| Network | none |

## Automated tests (after Simulation V2 refactor)

```bash
python -m pytest tests/robot_lab -q
# 31 passed, 2 skipped (pybullet not installed)
```

```bash
python -m pytest tests/simulation -q
# 36 passed, 7 skipped (pybullet not installed)
```

```bash
SKIP_PHASE2_DOCKER_TESTS=1 python -m pytest -q -m "not real_model and not pybullet"
# 305 passed, 3 failed, 19 skipped, 16 deselected
```

The 3 failures are environment-related and were also failing before this
refactor: `tests/phase4/test_tc4_conflict.py::test_tc4_10_*`,
`tests/phase4/test_tc4_conflict.py::test_tc4_11_*` (subprocess tests) and
`tests/test_ui_dashboard.py::test_ui_default_bind_is_loopback_and_remote_bind_needs_flag_and_token`
(`python -m ui` subprocess cannot import `edgegrip` because the package is not
installed in the venv; pytest adds `src` via `pythonpath`).

The 31 offline Robot Lab tests cover TC-RL-01 … TC-RL-31 in the README table.
TC-RL-32/33 are the PyBullet backend tests; they are marked `pybullet` and skip
with the exact import reason in this workspace. The Robot Lab suite covers the
API, dashboard screen contract, plan-only refusal, duplicate execution,
emergency stop, low-confidence filtering, tracking/loss, ambiguity, obstacle
collision, grasp rejection, contacts, lift verification and the complete mock
camera-to-pick flow, now using the six-axis Simulation V2 arm model.

The Simulation V2 suite covers TC-SIM-01…13, SIM-V2 and SIM-V2-PB (see
`docs/simulation/README.md`). `python -m scripts.check_docs` verifies that every
collected test maps to a README row.

## Planning and mock-backend measurements

These timings are from the pure-Python mock backend, not from PyBullet
physics or model inference; they are **not** re-measured after the six-axis
refactor and must not be read as current performance numbers. Re-run the mock
pipeline and record new values if timing evidence is needed. The previous
4-DOF figures are replaced by Simulation V2 and are no longer valid.

What is verified today:

* Offline kinematics, IK, collision checking, RRT-Connect, pick/place
  planning, gripper logic, camera projection/depth math and the Robot Lab API
  use the six-axis V2 model and pass their offline tests.
* The mock backend executes the full Robot Lab pipeline (`infer → create task
  → plan → execute`) in-process; this verifies plumbing and planning, not
  physics.

A simulated success is not evidence of a real grasp.

## Not run / skipped — reported as limitations, not passes

| Item | Why |
|---|---|
| PyBullet scene, contacts, lift verification, camera render | `pybullet` is not installed in this workspace; the backend is implemented but unexecuted here |
| 2 kg payload physical validation | no physical test; only a static gravity-torque estimate exists in the simulator; `payload_validated` is `false` |
| Real Grounding DINO detection and latency | torch/transformers not installed; the M1 real-model tests remain gated by `RUN_REAL_MODEL=1` |
| SAM 2 segmentation | optional and disabled; no weights, no run |
| Physical actuator commands | out of scope by design; Robot Lab has no path to hardware |
| Browser screenshot of the Robot Lab screen | Playwright is not installed in this workspace |

On a machine with PyBullet available:

```bash
pip install -r requirements-simulation.txt
ROBOT_LAB_BACKEND=pybullet python -m ui --port 8080
python -m pytest -m pybullet -q
```

If PyBullet imports but a run fails, the API surfaces the error and the engine
falls back to the mock backend with `status().backend.error` explaining why —
it does not silently pretend the physics ran.

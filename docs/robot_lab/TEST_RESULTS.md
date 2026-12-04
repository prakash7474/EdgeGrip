# Robot Lab test results

Every number below was produced in this workspace. Nothing is copied from a
vendor datasheet or estimated. Re-run the commands to reproduce them.

## Environment

| Item | Value |
|---|---|
| OS | Windows 11 |
| Python | 3.14.5 |
| PyBullet | **not usable** — `ImportError: DLL load failed ... Application Control policy blocked` |
| torch / transformers | torch DLLs blocked by the same policy; real Grounding DINO and SAM 2 not executed |
| Robot Lab backend used | `mock` (deterministic, no physics) |
| Perception used | `mock` (fixture projection), plus one gated 503 path test |
| Network | none |

## Automated tests

```bash
python -m pytest tests/robot_lab -q
# 31 passed, 2 skipped (pybullet DLL policy)
```

```bash
SKIP_PHASE2_DOCKER_TESTS=1 python -m pytest -q -m "not real_model and not pybullet"
# 222 passed, 16 skipped, 8 deselected
```

The 31 offline Robot Lab tests cover TC-RL-01 … TC-RL-31 in the README table, plus
TC-RL-32/33 for the PyBullet backend, which are gated by the pybullet marker and
skip with the exact import reason in this workspace. All of these include
the API, the dashboard screen contract, plan-only refusal, duplicate execution,
emergency stop, low confidence filtering, tracking/loss, ambiguity, obstacle
collision, grasp rejection, contacts, lift verification and the complete
mock camera-to-pick flow.

`python -m scripts.check_docs` verifies that every collected test maps to a
README row.

## Measured timings (pure Python planning, mock backend)

Method: 10 fresh engines, each `infer → create_task("Pick the screwdriver.") →
plan → execute`, on the development machine above.

| Metric | Measured |
|---|---|
| Mock perception + inventory (warm) | 0.89 ms |
| Grasp planning p50 | 1.087 ms |
| Motion planning p50 (incl. collision checks) | 6.34 ms |
| IK solve p50 (four waypoints) | 0.049 ms |
| Link/obstacle collision samples per plan | 2,837 |
| Simulated execution loop p50 | 0.001 s |
| Simulated grasp success | 10 / 10 |
| Verified lift (screwdriver, repeated) | 95.5 mm |

These are **not** model-inference and **not** physics timings. The mock backend
is in-process and near-instant; PyBullet stepping, contact solving and real
Grounding DINO latency are unmeasured here. The engine keeps `perception_mock_ms`
and `perception_real_ms` in separate series and labels the scope in
`metrics.summary()`.

Per-tool simulation trials with the mock backend (same fixed scene):

| Tool | Plan | Execution | Lift |
|---|---|---|---|
| Screwdriver | VALID | COMPLETED | 95.5 mm |
| Wrench | VALID | COMPLETED | 103.5 mm |
| Hammer | VALID | COMPLETED | 93.0 mm |
| Pliers | VALID | COMPLETED | 100.5 mm |
| Spanner | VALID | COMPLETED | 104.5 mm |
| Adjustable wrench | VALID | COMPLETED | 101.5 mm |

A simulated success is not evidence of a real grasp.

## Not run / skipped — reported as limitations, not passes

| Item | Why |
|---|---|
| PyBullet scene, IK, contacts and camera render | `pybullet` cannot import on this machine (DLL policy); the backend is implemented but unexecuted here |
| Real Grounding DINO detection and latency | torch DLLs blocked; the M1 real-model tests remain gated by `RUN_REAL_MODEL=1` |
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

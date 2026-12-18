# EdgeGrip architecture refactor — Simulation V2 report

Branch: `feature/edgegrip-simulation-v2` (base commit `01c6f7e`). Commits
are local; nothing was pushed or merged. Pre-existing uncommitted changes were preserved; a patch of the
working tree before the refactor is at `/tmp/edgegrip_backup/working-tree.patch`.

## 1. Audit before changes

The repository contained three overlapping simulation stacks and two extra
untracked copies:

| Location | What it was | Problem |
|---|---|---|
| `edgegrip_sim/` | early 4-DOF prototype with proxy gripper/screwdriver, own tests and docs | not the Robot Lab model; duplicated simulation logic |
| `src/edgegrip/panda_sim/` | 7-DOF Franka Panda simulation with `/api/panda/*`, `#/panda` screen, tests and docs | unrelated robot model; second simulation API and UI screen |
| `src/edgegrip/robot_lab/` | perception-driven pick pipeline with its own 4-DOF arm URDF and three-finger hand | third robot model; duplicated kinematics/planning |
| `EdgeGrip-PyBullet-Sim/`, `EdgeGrip-PyBullet-Sim.zip`, `EdgeGrip_Simulation_V2_PyBullet/` | untracked starter/legacy copies | duplicate URDFs and assets |
| `tests/panda_sim/`, `docs/panda_sim/`, `logs/panda_smoke.jsonl`, `simulation_result.json` | tests, screenshots, logs and result of the legacy sims | stale artefacts |
| `pytest.ini` and `[tool.pytest.ini_options]` in `pyproject.toml` | duplicate pytest configuration | maintenance debt (still present, see §7) |

Baseline offline test run before any change:
`269 passed, 3 failed, 20 skipped, 9 deselected`. The 3 failures were
environment-related (two Phase 4 subprocess tests and one UI subprocess bind
test). `python -m scripts.check_docs` passed with 300 collected tests and 156
README rows.

## 2. Target architecture

```text
ui/static (dashboard, #/robot-lab)
        |  JSON + JPEG over /api/robot-lab/*
ui/server.py  ->  edgegrip.robot_lab.api  ->  RobotLabEngine
                                               |  perception/calibration/tracking
                                               |  target selection, grasp, motion
                                               +-- PyBulletBackend -> SimulationEngine
                                               +-- MockBackend (offline tests)
edgegrip.simulation (single authoritative simulation)
  config + assets (6-DOF arm, parallel-jaw, adaptive three-finger, robot.json)
  robot (URDF loader, FK/Jacobian, limits, static payload estimate)
  planning (IK, collision checker, RRT-Connect, Cartesian, quintic trajectories)
  grippers (parallel, three-finger, tool changer)
  control, environment, sensors, safety, tasks, telemetry, engine, CLI
```

* **One simulation owner:** `src/edgegrip/simulation/` is the only simulation
  package. Robot Lab and the dashboard use it through `PyBulletBackend` and
  `SimulationEngine`; the offline mock backend remains for tests.
* **Robot:** custom six-axis EdgeGrip Industrial Arm V2
  (`assets/urdf/edgegrip_arm_v2.urdf`) with six revolute joints, separate
  visual and collision geometry, inertias, joint limits, effort/velocity
  limits, damping and friction. `assets/config/robot.json` is validated
  against the URDF at load time.
* **Grippers:** parallel-jaw (two prismatic jaws) and adaptive three-finger
  (three independently driven revolute fingers) URDFs with a simulated tool
  changer (attach, detach, identity, attachment validation, collision check).
* **Workcell:** table, back rail, divider, box/cylinder objects and URDF
  objects; RGB-D camera model; joint/trajectory/gripper controllers; safety
  limits and emergency stop; pick/place tasks; telemetry.
* **Frontend:** Robot Lab screen (`#/robot-lab`) now exposes six-axis joint
  control, end-effector pose, tool selection/attach/detach, gripper open/close,
  workcell objects, camera frame, task timeline and telemetry. The Panda screen,
  nav entry, JS and CSS were removed. `/api/panda/*` is no longer mounted.
* **Payload:** 2 kg is a design target. `RobotSpec.payload_validated` is
  `false`; `validate_payload(2.0)` is a static gravity-torque estimate against
  URDF effort limits, not a physical payload rating.

## 3. Removed

* `edgegrip_sim/` (prototype package, assets, tests, design notes).
* `src/edgegrip/panda_sim/` (7-DOF Panda package, API, perception, planning,
  safety, tasks).
* `tests/panda_sim/` and `docs/panda_sim/` (tests, acceptance result,
  screenshots).
* `EdgeGrip-PyBullet-Sim/`, `EdgeGrip-PyBullet-Sim.zip`,
  `EdgeGrip_Simulation_V2_PyBullet/` (untracked/legacy copies).
* `simulation_result.json`, `logs/panda_smoke.jsonl`.
* `src/edgegrip/robot_lab/assets/edgegrip_lab_arm.urdf` (old 4-DOF arm) and
  the duplicate `src/edgegrip/simulation/assets/tools/` copies (tool URDFs
  live only in `src/edgegrip/robot_lab/assets/tools/`).
* Panda router/state in `ui/server.py`; Panda nav, screen, JS and CSS in
  `ui/static/{index.html,app.js,app.css}`.

## 4. Created

* `src/edgegrip/simulation/` (new package, ~40 modules):
  `__init__.py`, `__main__.py`, `engine.py`, `config.py`;
  `robot/{loader,kinematics,joints,dynamics,workspace}.py`;
  `physics/{world,collision,contacts,dynamics}.py`;
  `planning/{ik,fk,collision_checker,motion_planner,trajectory}.py`;
  `grippers/{base,parallel_jaw,adaptive_three_finger,tool_changer}.py`;
  `control/{joint_controller,trajectory_controller,gripper_controller}.py`;
  `environment/{workcell,objects,obstacles}.py`;
  `sensors/{rgb_camera,depth_camera,sensor_manager}.py`;
  `safety/{limits,validation,emergency_stop}.py`;
  `tasks/{pick,place,task_manager}.py`;
  `telemetry/{events,metrics}.py`.
* `src/edgegrip/simulation/assets/urdf/edgegrip_arm_v2.urdf`,
  `parallel_jaw_gripper.urdf`, `adaptive_three_finger_gripper.urdf`,
  `assets/config/robot.json`.
* `tests/simulation/`: `test_tc_sim_model.py` (TC-SIM-01…07),
  `test_tc_sim_planning.py` (TC-SIM-08…11), `test_tc_sim_pybullet.py`
  (TC-SIM-12…13), `test_simulation_v2.py` (SIM-V2, 22 tests),
  `test_simulation_pybullet.py` (SIM-V2-PB, 5 tests).
* `docs/simulation/README.md` (architecture, commands, limits) and this report.

## 5. Refactored / modified

* `src/edgegrip/robot_lab/config.py` — `ArmConfig` now describes the six-axis
  V2 arm (0.295 m shoulder height, 0.35 m upper arm, 0.30 m forearm, 0.16 m
  wrist assembly, 0.085 m tool length, V2 joint limits, `default_tool`,
  `supported_tools`).
* `robot_lab/motion/kinematics.py` — delegates FK/IK to
  `edgegrip.simulation.robot.kinematics` and
  `edgegrip.simulation.planning.ik.solve_topdown_tip`.
* `robot_lab/motion/planner.py`, `grasp/validator.py`, `mock_backend.py` —
  updated for six-axis joints and V2 kinematics.
* `robot_lab/pybullet_backend.py` — wraps `SimulationEngine`; arm joints
  `J1_base`…`J6_wrist_yaw`, finger joints `left_jaw_joint`/`right_jaw_joint`,
  tool URDFs from the Robot Lab catalog, V2 camera and scene.
* `robot_lab/engine.py`, `robot_lab/api.py` — six-axis status, joint command,
  tool attach/detach, gripper command and telemetry endpoints.
* `ui/server.py` — removed Panda router/state; Robot Lab router remains.
* `ui/static/index.html`, `app.js`, `app.css` — removed Panda; Robot Lab screen
  gained joint inputs, tool changer and gripper controls, end-effector pose,
  workcell and telemetry; joint-input CSS renamed from `.panda-*` to
  `.joint-inputs`.
* `tests/phase9/test_tc9_console.py` — 16 screens/routes (Panda removed).
* `tests/phase10/test_tc10_ui.py` — 16 screens/badges (Panda removed).
* `tests/robot_lab/test_tc_rl_pybullet.py` — six-axis V2 backend assertions.
* `scripts/check_docs.py` — maps `test_tc_sim_NN_*` to `TC-SIM-NN` and the
  generic Simulation V2 test files to `SIM-V2` / `SIM-V2-PB`.
* `README.md` — Robot Lab section updated to six-axis Simulation V2; Simulation
  V2 section replaces the prototype section; test table has TC-SIM-01…13,
  SIM-V2 and SIM-V2-PB rows; test status updated.
* `docs/robot_lab/{ROBOT_MODEL,ARCHITECTURE,GRASP_PLANNING,API,TEST_RESULTS}.md`
  — updated for the six-axis V2 model, new endpoints and current test results.
* `docs/ARCHITECTURE.md` — added Simulation V2 section and component rows.
* `pyproject.toml` — package data: `edgegrip.robot_lab` = `assets/tools/*.urdf`;
  `edgegrip.simulation` = `assets/urdf/*.urdf`, `assets/config/*.json`.
* `requirements-simulation.txt` — now describes Simulation V2 (PyBullet,
  NumPy, Pillow, OpenCV, pytest).

## 6. Dependencies

No new third-party dependency was added to the core offline stack. Simulation
V2 uses NumPy for kinematics/planning/camera math and imports PyBullet lazily
in `physics/world.py`; PyBullet is optional for offline tests and required at
runtime for physics. `requirements-simulation.txt` lists PyBullet, NumPy,
Pillow, OpenCV and pytest. In this workspace `pybullet` is not installed, so
PyBullet tests skip with `No module named 'pybullet'`.

## 7. Test results

Commands (from the repository root, using the project `venv/`):

```bash
SKIP_PHASE2_DOCKER_TESTS=1 python -m pytest -q -m "not real_model and not pybullet"
python -m pytest tests/simulation -q
python -m pytest tests/robot_lab -q
python -m scripts.check_docs
```

| Check | Before | After |
|---|---|---|
| Full offline suite | 269 passed, 3 failed, 20 skipped, 9 deselected | 305 passed, 3 failed, 19 skipped, 16 deselected |
| `tests/simulation` | (did not exist) | 36 passed, 7 skipped (pybullet) |
| `tests/robot_lab` | 31 passed, 2 skipped (pybullet) | 31 passed, 2 skipped (pybullet) |
| `scripts.check_docs` | passed: 300 tests, 156 rows | passed: 343 tests, 171 rows |

The 3 failures are the same pre-existing environment failures as the baseline:
`tests/phase4/test_tc4_conflict.py::test_tc4_10_worker_crashes_after_inference_before_ack`,
`tests/phase4/test_tc4_conflict.py::test_tc4_11_edge_killed_mid_task_restarted_in_separate_process`
and
`tests/test_ui_dashboard.py::test_ui_default_bind_is_loopback_and_remote_bind_needs_flag_and_token`
(the last fails because `python -m ui` in a subprocess cannot import `edgegrip`
when the package is not installed in the venv). The 16 deselected tests are
marked `pybullet`; they skip when PyBullet is unavailable.

## 8. Remaining debt and limitations

* **PyBullet not executed here.** The engine, physics contacts, grasp/lift
  verification, camera rendering and the 2 kg payload object test are
  implemented and marked `pybullet`, but they were not run in this workspace
  (`pybullet` is not installed). No physics or payload claim is verified by
  execution here.
* **2 kg payload is not validated.** It is a design target checked only by a
  static gravity-torque estimate; `payload_validated` is `false` and there is
  no physical payload test.
* **Model fidelity.** Link inertias, damping, friction, effort limits and
  gripper geometry are plausible engineering values, not identified from a
  physical arm. IK is numerical and can fail to converge; collision checking
  uses sampled link capsules, not mesh self-collision.
* **Pre-existing environment failures.** The 3 failing tests above were not
  fixed; they are unrelated to the simulation refactor and fail because of the
  subprocess/venv setup in this workspace.
* **Duplicate pytest config.** `pytest.ini` and `[tool.pytest.ini_options]` in
  `pyproject.toml` both define markers and pythonpath; they are kept in sync
  but remain duplicated.
* **Historical docs.** `docs/ROBOT_LAB_AUDIT.md`, `docs/RESTRUCTURING_AUDIT.md`
  and `docs/RESTRUCTURING_CHANGELOG.md` describe earlier states and still
  mention the old 4-DOF/Panda layouts as history.
* **Not run:** Docker/broker tests, real model inference, Playwright
  screenshots, hardware/firmware tests, and real provider/cloud tests (same
  environment limits as before).
* **Mock timings.** The old 4-DOF mock timing numbers in
  `docs/robot_lab/TEST_RESULTS.md` were removed rather than carried forward;
  no new timing benchmark was measured for the six-axis model.

## 9. Exact commands

```bash
# Install (offline core + simulation extras)
pip install -r requirements.txt
pip install -r requirements-simulation.txt   # includes pybullet

# Simulation V2 CLI
python -m edgegrip.simulation --headless --steps 240 --json
python -m edgegrip.simulation --headless --gripper three_finger
python -m edgegrip.simulation --headless --pick-and-place
python -m edgegrip.simulation --gui

# Dashboard / Robot Lab
python -m ui --port 8080
# open http://127.0.0.1:8080/#/robot-lab

# Tests
python -m pytest tests/simulation -q -m "not pybullet"
python -m pytest tests/robot_lab -q -m "not pybullet"
python -m pytest -m pybullet -q
SKIP_PHASE2_DOCKER_TESTS=1 python -m pytest -q -m "not real_model and not pybullet"
python -m scripts.check_docs
```

## 10. Final tree (top level)

```text
src/edgegrip/
  simulation/        # Simulation V2 (single authoritative simulation)
  robot_lab/         # perception-driven picking engine/API/UI backend
  ...                # existing Phase 1-11 packages unchanged
ui/                  # dashboard server + static Robot Lab screen (no Panda)
tests/
  simulation/        # Simulation V2 tests
  robot_lab/         # Robot Lab tests
  ...                # existing tests (panda_sim removed)
docs/
  simulation/README.md
  robot_lab/         # updated for V2
  REFACTOR_V2_REPORT.md
  ...                # existing docs
requirements-simulation.txt   # updated for Simulation V2
pyproject.toml                # package data for simulation + robot_lab tools
```

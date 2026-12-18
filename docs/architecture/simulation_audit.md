# Simulation audit

Date: 2026-12-18

## 1. Inventory of simulation-related code in the current tree

| Location | Kind | Status |
|---|---|---|
| `src/edgegrip/simulation/` | Physics workcell, robot model, planning, grippers, sensors, tasks, CLI | **Active — single authoritative implementation** |
| `src/edgegrip/robot_lab/` | Perception-to-pick orchestration with backend boundary | Active front end; wraps V2 or mock |
| `src/edgegrip/robot_lab/mock_backend.py` | Deterministic stand-in | Active offline/test backend, explicitly not physics |
| `src/edgegrip/robot_lab/pybullet_backend.py` | Adapter from Robot Lab to `SimulationEngine` | Active, depends on V2 and optional PyBullet |
| `src/edgegrip/actuator/sim.py` | `SimActuator` kinematic/visual simulation for Phase 5b actuation tests | Active optional test helper; not a robot-arm simulator |
| `src/edgegrip/simulation/assets/` | `edgegrip_arm_v2.urdf`, gripper URDFs, `robot.json` | Active |
| `src/edgegrip/robot_lab/assets/tools/` | Six tool URDFs | Active scene assets |
| `tests/simulation/` | V2 model/planning/PyBullet tests | Active |
| `tests/robot_lab/` | Robot Lab unit/integration/PyBullet tests | Active |
| `tests/phase5b/test_tc5b_actuator.py` | Includes optional `SimActuator` PyBullet test | Active, marked `pybullet` |

No `edgegrip_sim/`, `src/edgegrip/panda_sim/`, `EdgeGrip-PyBullet-Sim/` or
`EdgeGrip_Simulation_V2_PyBullet/` exists in the current working tree. Existing design
records (`docs/REFACTOR_V2_REPORT.md`, `docs/ROBOT_LAB_AUDIT.md`) document that these
legacy implementations were removed before this audit. They are included below for the
migration-history comparison requested.

## 2. Comparison of all simulation implementations

| Aspect | EdgeGrip Simulation V2 (active) | Robot Lab front end (active) | `edgegrip_sim/` (historical, removed) | `panda_sim/` (historical, removed) | Robot Lab old 4-DOF model (historical, removed) | `actuator/sim.py` (helper) |
|---|---|---|---|---|---|---|
| Location | `src/edgegrip/simulation/` | `src/edgegrip/robot_lab/` | repo root (historical) | `src/edgegrip/panda_sim/` (historical) | `robot_lab/assets` old URDF (historical) | `src/edgegrip/actuator/sim.py` |
| Purpose | Full workcell physics + planning + tasks | Perception-driven picking and API/UI | Early prototype demo | Unrelated Panda simulation and `/api/panda/*` | Original Lab arm/pipeline | Sim actuator for Phase 5b grip tests |
| Robot model / DOF | Custom **6-DOF EdgeGrip Industrial Arm V2** (`J1_base`, `J2_shoulder`, `J3_elbow`, `J4_wrist_roll`, `J5_wrist_pitch`, `J6_wrist_yaw`) | Uses V2 via PyBullet backend; mock uses same kinematic dimensions | 4-DOF proxy / kinematic XYZ stage | 7-DOF Franka Panda | 4-DOF arm | Not an arm model |
| Physics engine / config | PyBullet (`PhysicsWorld`, `PhysicsConfig`: dt 1/240, 100 solver iterations, gravity -9.81); optional import | PyBullet backend or deterministic MockBackend; `LabConfig` backend preference `auto` | PyBullet optional/fixture | PyBullet (historical) | PyBullet optional (historical) | Optional PyBullet visual/kinematic helper |
| URDF / mesh assets | `assets/urdf/edgegrip_arm_v2.urdf`, `parallel_jaw_gripper.urdf`, `adaptive_three_finger_gripper.urdf`; `assets/config/robot.json` | Tool URDFs in `assets/tools/*.urdf`; no second arm URDF | Proxy gripper + screwdriver URDFs (historical) | Panda URDFs (historical) | Old arm URDF (removed) | None required |
| Joint config / control | URDF-derived joints, limits, effort/velocity, damping/friction; `JointController`, `TrajectoryController`, `GripperController` | `command_joints`, `command_fingers`, step; arm config mirror in `LabConfig` | Interpolated base pose; no real joints | Panda joint controllers (historical) | Old 4-DOF joint control | Serial/sim actuator protocol |
| FK / IK | Independent URDF-derived FK/Jacobian; damped least-squares numerical IK (`planning/ik.py`) | `motion/kinematics.py` delegates FK/IK to V2; `motion/planner.py` builds paths | None (kinematic XYZ stage) | Panda-specific (historical) | Old local kinematics | None |
| Collision detection | `planning/collision_checker.py` (table, obstacle boxes, robot links via geometry) and physics contacts | `motion/collision_checker.py` (separate Lab checker) + V2 contacts via backend | None | Historical | Old local checker | None |
| Motion planning | RRT-Connect, Cartesian waypoint planner, trajectory validation/quintic timing | `motion/planner.py` joint-waypoint planner; collision-checked; executor | Scripted linear base movement | Historical | Old planner | None |
| Grippers | Parallel-jaw and adaptive three-finger URDFs; `ToolChanger` attach/detach/identity/validation; gripper controller | Selects V2 tool; mock models fingers and lift | Single two-finger proxy | Panda hand (historical) | Old three-finger hand approximation | Grip open/close policy |
| Camera / sensors | RGB camera, depth camera, calibration/transforms, `SensorManager`, PyBullet `getCameraImage` when available | `render_frame()` from backend; camera calibration via pinhole homography; mock renders fixture | None/simple | Historical | Old camera | None |
| Perception integration | None directly in `simulation`; sensors expose RGB-D/camera payload for bridge | Adapters: mock fixture, Grounding DINO, simulator RGB; inventory/calibration/tracking | Hard-coded object pose, no real detection | Historical separate perception | Reused M1 perception | None |
| Pick-and-place workflow | `tasks/pick.py`, `tasks/place.py`, `TaskManager`, `SimulationEngine.pick_and_place` | Full `IDLE -> ... -> COMPLETED` lifecycle with safety/approval and lift verification | Scripted open/position/close/lift/verify | Historical | Lab pipeline | Actuation grip only |
| API integration | CLI only; used by `robot_lab.api` through `PyBulletBackend` | `/api/robot-lab/*` routes | Historical own API/tests | Historical `/api/panda/*` | Wrapped by Robot Lab API | Used by runtime/actuator tests |
| UI integration | No UI dependency; shown through Robot Lab | `#/robot-lab` dashboard screen | Historical screen | Historical `#/panda` screen | Old Robot Lab screen | No UI |
| Tests | `tests/simulation/`: 43 collected, 7 marked `pybullet`, 36 offline | `tests/robot_lab/`: 33 collected, 2 marked `pybullet`, 31 offline | Removed tests | Removed tests | Removed tests | 1 `pybullet` test in phase5b |
| Known limitations | Payload 2 kg is design target only; inertias/friction placeholders; PyBullet unverified in default venv; smoke pick-and-place failed tracking | Planning duplicated from simulation; fallback labels must stay explicit; no physical actuation | Prototype, not real arm | Wrong robot model, duplicate API/UI | Replaced by V2 | Not a physics robot simulator |

## 3. Detailed active V2 notes

### 3.1 Robot and physics

- `assets/config/robot.json` defines name, 2 kg payload target, dimensions, six joint
  names and limits, and physics timestep/solver/gravity.
- `robot/loader.py` parses URDF and validates config; `robot/kinematics.py` computes FK
  and Jacobian; `robot/dynamics.py` provides static payload estimate; `robot/workspace.py`
  defines reach/workspace checks.
- `physics/world.py` wraps PyBullet connection, URDF loading, motors, joints, contacts,
  dynamics, camera rendering; `physics/collision.py`, `contacts.py`, `dynamics.py`
  support collision/contact/force handling.
- `SimulationEngine` owns world, kinematics, workcell, sensors, tool changer,
  controllers, safety, events/metrics, task manager, collision checker, planners and
  object constraints.

### 3.2 Kinematics, planning and control

- `planning/fk.py` and `ik.py` provide forward kinematics and numerical top-down IK.
- `planning/collision_checker.py` checks table/obstacle/robot collisions;
  `motion_planner.py` implements RRT-Connect and Cartesian planning;
  `trajectory.py` validates and interpolates joint trajectories.
- `control/joint_controller.py`, `trajectory_controller.py` and
  `gripper_controller.py` command the simulation world and read state feedback.
- `safety/limits.py`, `validation.py`, `emergency_stop.py` enforce joint limits,
  validation and latched emergency stop.

### 3.3 Grippers, tool changer, environment, sensors, tasks

- `grippers/base.py` defines shared gripper interface/geometry; `parallel_jaw.py` and
  `adaptive_three_finger.py` load their URDFs; `tool_changer.py` manages attachment,
  detachment, tool identity, attachment validation and collision checks.
- `environment/workcell.py`, `objects.py`, `obstacles.py` build the table, rail,
  divider, obstacles, box/cylinder/ URDF objects.
- `sensors/rgb_camera.py`, `depth_camera.py`, `sensor_manager.py` model RGB-D output and
  camera transforms.
- `tasks/pick.py`, `place.py`, `task_manager.py` plan and track pick/place; telemetry
  events/metrics expose status for tests and CLI.

## 4. Robot Lab relationship and reuse decisions

- **Keep and reuse:** `edgegrip.simulation` as the single physics/geometry/planning
  platform. `robot_lab.PyBulletBackend` should remain a thin adapter, not a second
  simulation.
- **Refactor:** move Robot Lab grasp/motion/trajectory/execution into the target
  `edgegrip.manipulation` package; make `robot_lab` a facade. Remove duplicated arm and
  camera numbers from `robot_lab/config.py` by deriving them from
  `simulation.assets/config/robot.json` and shared camera config. Keep the mock backend
  explicit and contract-tested.
- **Retire:** any future reappearance of legacy `edgegrip_sim/`, `panda_sim/`, standalone
  V2 copies or duplicate URDFs. They are already absent from the tree; migration must not
  reintroduce them.
- **Do not delete** historical documentation or tests unless an approved migration phase
  covers cleanup and the README test-ID map is updated.

## 5. Execution observations and risks

- Default project venv (Python 3.14) has no `pybullet`; installing PyBullet 3.2.7 on
  Python 3.14 failed to build because `Python.h` is missing. Offline simulation tests
  still run; all 7 `pybullet`-marked simulation tests are deselected by the standard
  command.
- In a temporary Python 3.11 environment with PyBullet 3.2.7, `python -m
  edgegrip.simulation --headless --steps 240 --pick-and-place --json` loaded the
  six-axis arm and stepped the world. The pick-and-place task ended `GRASP_FAILED`:
  `pre_pick` reported `TRACKING_ERROR` with final tracking error 2.25091 rad against a
  0.0800 rad limit.
- That smoke run initially failed on an invalid `maxVelocities` keyword passed to
  PyBullet's `setJointMotorControlArray` in `simulation/physics/world.py`. The working
  tree now omits that keyword; this was an observed runtime fix, not part of the Phase 0
  documentation change. PyBullet integration tests remain unverified in the default env.
- Risks: hidden divergence between `robot_lab/config.py` and `simulation/assets/config/robot.json`;
  smoke failure in pick-and-place tracking; no hardware validation of arm/gripper/payload;
  physical realism limits documented in `docs/simulation/README.md`.

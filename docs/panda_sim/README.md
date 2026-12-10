# EdgeGrip Panda 7-DOF simulation

A physics-based Franka Emika Panda workcell integrated into the existing
EdgeGrip console. It loads the real Panda URDF, discovers its joints at runtime,
and exposes joint, Cartesian, gripper, RGB-D, planning, grasp and autonomous
pick-and-place services through the existing FastAPI backend and dashboard.

Simulation only. No physical actuator is commanded by this subsystem.

## Verified status

| Item | Result |
|---|---|
| Robot | Franka Emika Panda, 7 revolute arm joints + 2 prismatic finger joints |
| Physics | PyBullet 3.2.7, fixed step 1/240 s, 60 solver iterations |
| Automated tests | **48 passed** (`tests/panda_sim`) |
| Acceptance demo | **2 / 2 headless runs COMPLETED** |
| Grasp verification | Both fingers in contact, object lifted **0.16995 m** |
| Placement error | **0.001 m** from the requested destination |
| Object displacement | **0.2785 m** table-to-table |
| Dashboard | Real rendered frame stream, controls and live task timeline |

## Files

### Created

```
src/edgegrip/panda_sim/
  __init__.py, __main__.py, config.py, errors.py, engine.py, api.py, demo.py
  simulation/  manager.py, environment.py, object_manager.py, camera.py
  robot/       loader.py, joints.py, gripper.py, kinematics.py, workspace.py
  planning/    ik.py, collision.py, motion_planner.py, trajectory.py,
               cartesian.py, grasp.py
  perception/  depth.py, mirage.py
  safety/      controller.py, emergency_stop.py, validation.py
  tasks/       pick_place.py, manager.py
  telemetry/   state.py
tests/panda_sim/
  conftest.py + 9 test modules (api, camera, gripper, ik, kinematics,
  perception, pick_place, planning, robot_loader)
docs/panda_sim/
  README.md, acceptance_result.json, screenshots/*.png
```

### Modified

- `ui/server.py` — mounts `create_panda_router` at `/api/panda`, lazy engine.
- `ui/static/index.html` — new **Panda 7-DOF** dashboard screen.
- `ui/static/app.js` — Panda route, polling, camera stream, controls, task view;
  also fixes the shared JSON `Content-Type` header for all console writes.
- `ui/static/app.css` — Panda panel layout.
- `requirements-simulation.txt` — pybullet, numpy, Pillow, OpenCV, pytest.

## Robot model

`pybullet_data/franka_panda/panda.urdf` (the official Panda hand URDF shipped
with PyBullet) is loaded with `useFixedBase=True` on a pedestal at table height.
No joint index is hardcoded: `loader.py` reads `getJointInfo` and validates:

| Joint | Type | Limits (rad) | Effort (Nm) | Velocity (rad/s) |
|---|---|---|---|---|
| panda_joint1 | revolute | -2.9671 … 2.9671 | 87 | 2.175 |
| panda_joint2 | revolute | -1.8326 … 1.8326 | 87 | 2.175 |
| panda_joint3 | revolute | -2.9671 … 2.9671 | 87 | 2.175 |
| panda_joint4 | revolute | -3.1416 … 0.0 | 87 | 2.175 |
| panda_joint5 | revolute | -2.9671 … 2.9671 | 12 | 2.61 |
| panda_joint6 | revolute | -0.0873 … 3.8223 | 12 | 2.61 |
| panda_joint7 | revolute | -2.9671 … 2.9671 | 12 | 2.61 |
| panda_finger_joint1 | prismatic | 0 … 0.04 m | 20 | 0.2 |
| panda_finger_joint2 | prismatic | 0 … 0.04 m | 20 | 0.2 |

End-effector frame: `panda_grasptarget` (fixed child of `panda_hand`, 0.105 m
below the hand). Home pose: `[0, -0.785, 0, -2.356, 0, 1.571, 0.785]`; the
tool points down at home.

Gripper width is `finger1 + finger2` (0–0.08 m). The default force is 45 N, with
the URDF finger effort limit of 20 N applied by the motor model. Grasp success
requires contact on **both** fingers and a blocked closing motion; there is no
attachment constraint. `createConstraint` exists only behind an explicit,
disabled-by-default demo flag and is never used by autonomous pick-and-place.

## Coordinate frames

- **World**: PyBullet frame, metres, Z up.
- **Base**: same axes, origin at the Panda base body (reported at z = 0.45 m;
  the URDF root is 0.05 m above the requested mount position).
- **Camera**: OpenGL convention, X right, Y up, Z backwards. Deprojection flips
  Y and Z to match pixel rows and the forward axis.
- **Quaternions**: `[x, y, z, w]`, matching PyBullet.

## Kinematics and inverse kinematics

- FK reads `getLinkState(..., computeForwardKinematics=True)` for the real link
  pose; it never computes a simplified analytic model.
- Arbitrary-configuration FK temporarily resets arm joints, reads the link
  transform and restores the exact state; this is validation only.
- IK uses `calculateInverseKinematics` with joint limits, ranges, a rest pose,
  damping and a 50-iteration cap. Every candidate is checked for finite values,
  joint limits, then verified by FK. Position and orientation errors are
  reported; invalid solutions are rejected.
- Iterations are capped at 50 because the PyBullet 3.2.7 solver can stall for
  long periods at 80+ iterations on unreachable targets in this build.

## RGB-D camera and calibration

Static eye/target extrinsics, 640×480, 60° vertical FOV, near 0.05 m, far 3.0 m.
`computeProjectionMatrixFOV` yields:

```
fx = fy = 415.692 px,  cx = 320 px,  cy = 240 px
```

The depth buffer is converted with

```
depth_m = far * near / (far - (far - near) * buffer)
```

and `buffer >= 1` becomes invalid (0 m). Pixels are back-projected with
`x=(u-cx)z/fx`, `y=-(v-cy)z/fy`, `z_cam=-z`, then transformed by the inverse
view matrix. A unit test projects a point known to lie on the optical axis and
checks the result to <1e-5 m; another localises a spawned cube from its
segmentation mask to within 2.5 cm.

## Perception

Pipeline: RGB → detector → boxes → depth fusion → 3-D estimate → target.

- **Mirage**: `perception/mirage.py` wraps the existing
  `edgegrip.vision.VisionAnalyzer`. Mirage supplies labels and 2-D boxes; it does
  **not** supply depth. When `MIRAGE_ENABLED=true` and the model is available,
  it is used first.
- **Fallback**: an explicitly labelled colour-class detector (OpenCV HSV) for
  the demo palette (`red cube`, `blue cylinder`, `yellow box`). It is not a
  general object detector.
- Each observation uses all valid depth pixels inside the box (optionally
  refined by the simulator segmentation mask) and reports: bbox, pixel centre,
  metric depth, median/std/MAD, valid ratio, surface point in world metres,
  estimated width, and uncertainty.
- Estimates with fewer than 12 valid depth pixels, a valid ratio below 0.15,
  excessive depth spread, or depth MAD above 20 mm are **rejected** and cannot
  be grasped.
- The autonomous task uses the perception estimate, not the simulator body
  pose. Ground-truth body poses are used only for evaluation (estimate error,
  lift/release measurement) and for the collision-filter body id.

## Planning and control

- **Joint control**: position control by default, plus separate velocity and
  torque modes. Targets are validated against URDF limits; motion is closed-loop
  with tolerance and timeout.
- **Cartesian control**: linear waypoints (≤15 mm), slerp orientation, IK per
  waypoint, collision revalidation, then a quintic joint trajectory. The robot
  is never teleported.
- **Collision checking**: `getClosestPoints` against ground/table/pedestal/
  obstacles and robot self-collision, excluding adjacent links and the
  designed-to-overlap wrist/hand cluster (links 5–11). Paths are sampled at
  0.12 rad so contacts between waypoints are not missed.
- **Motion planning**: direct path first; deterministic RRT-Connect (seed
  20261209, 0.25 rad step, 700 iterations) when blocked, followed by shortcut
  smoothing and full revalidation.
- **Trajectories**: quintic smoothstep, duration derived from velocity and
  acceleration limits, velocities verified before execution.
- **Grasp planning**: top-down and side candidates from object dimensions,
  opening/clearance checks, IK reachability at grasp/pregrasp/retreat, and
  collision checks that ignore only the target object.
- **Workspace**: rectangular envelope `x 0.20–0.78, y -0.28–0.28,
  z 0.40–1.08`. This is a safety bound, not a reachability claim; IK decides
  reachability separately.

## Pick-and-place state machine

`IDLE → PERCEPTION → TARGET_SELECTION → GRASP_PLANNING → PREGRASP → APPROACH →
GRASP → GRASP_VERIFICATION → LIFT → TRANSFER → PLACE_APPROACH → PLACE →
RELEASE → RELEASE_VERIFICATION → RETREAT → COMPLETED`, with `FAILED` and
`EMERGENCY_STOP` terminals. A failed grasp may retry once. Success requires:

1. contacts on both fingers,
2. a measured physical lift of at least 12 mm during verification,
3. contacts still present after the lift,
4. zero contacts after release,
5. the object settled at the destination within 50 mm, and
6. less than 20 mm of motion during retreat.

## Safety

Every motion passes through `SafetyController`: latched software emergency stop,
paused simulation, joint limits, workspace envelope, finite values, normalised
quaternions and motion timeouts. An e-stop cancels the active task, pauses
physics, and cannot be bypassed by perception, UI or API input. `clear` is
explicit. This is not a hardware e-stop and cannot cut servo power.

## HTTP API (`/api/panda`)

| Method | Path | Purpose |
|---|---|---|
| GET | `/status` | full state snapshot |
| GET | `/telemetry` | periodic robot telemetry |
| GET | `/details` | robot, IK, planner, camera, perception metadata |
| POST | `/start`, `/stop`, `/reset` | lifecycle |
| POST | `/pause`, `/resume`, `/speed` | simulation control |
| GET | `/stream/frame` | latest RGB JPEG |
| GET/POST | `/objects`, DELETE `/objects/{name}` | spawn/list/remove |
| POST | `/move/joints`, `/move/cartesian`, `/move/home` | motion |
| POST | `/gripper/open`, `/gripper/close`, `/gripper/width` | gripper |
| POST | `/perception/run`, GET `/perception/status` | RGB-D perception |
| POST | `/pick` | start autonomous task |
| GET | `/tasks`, `/tasks/{id}`, POST `/tasks/{id}/cancel` | task polling |
| POST | `/estop`, `/estop/clear` | safety latch |

Requests are validated by Pydantic and mapped to 400 (safety), 409 (task
conflict), 422 (IK/validation) and 503 (PyBullet unavailable). The existing
console host/token/CSRF/audit middleware applies unchanged.

## Setup and run

```bash
pip install -r requirements-simulation.txt
```

Acceptance demo (headless, two runs, writes screenshots + result JSON):

```bash
PYTHONPATH=src:. python -m edgegrip.panda_sim
```

GUI:

```bash
PYTHONPATH=src:. python -m edgegrip.panda_sim --gui
```

Dashboard:

```bash
PYTHONPATH=src:. PANDA_SIM_PERCEPTION=color python -m ui --demo --port 8080
# open http://127.0.0.1:8080/#/panda and click "Start / connect"
```

Tests:

```bash
PYTHONPATH=src:. python -m pytest tests/panda_sim -q
```

Environment overrides: `PANDA_SIM_GUI`, `PANDA_SIM_REAL_TIME`,
`PANDA_SIM_MAX_JOINT_SPEED`, `PANDA_SIM_MAX_CARTESIAN_SPEED`,
`PANDA_SIM_MOTION_TIMEOUT`, `PANDA_SIM_TASK_TIMEOUT`,
`PANDA_SIM_PERCEPTION` (`auto|mirage|color`), `PANDA_SIM_EVENT_LOG`.
Enable Mirage with the existing `MIRAGE_ENABLED=true` plus
`requirements-vision.txt`.

> On this Windows machine the project `.venv` PyBullet DLL was blocked by an
> Application Control policy (`ImportError: DLL load failed`). The demo and
> tests above were executed with the system CPython 3.14 interpreter, which has
> PyBullet 3.2.7 installed. This is an environment policy limitation, not a
> code dependency.

## Measured results (this machine, CPU)

From `acceptance_result.json` (2 headless runs, 1/240 s step, 2.0 rad/s joint
limit, TinyRenderer):

| Measurement | Value |
|---|---|
| 240 physics steps | 21.818 ms → ~10,992 steps/s |
| IK solve | 0.495 ms |
| RGB-D capture (640×480, TinyRenderer) | 400.5 ms |
| Perception (capture + colour detection + depth fusion) | 446.5 ms |
| Motion planning (direct) | 6.43 ms |
| Complete pick-and-place | 2.79 s / 2.80 s |
| Physical lift | 0.16995 m |
| Place error | 0.001 m |
| Estimate error (surface estimate vs body centre) | 0.01595 m |

Camera rendering dominates latency; it is a software rasteriser. Hardware
OpenGL can be selected with `CameraConfig(renderer="hardware")` in a GUI build,
but was not benchmarked here.

## Screenshots

All frames are actual renders from the acceptance run:

- `screenshots/01_initial_rgb.png` — camera view with the three objects
- `screenshots/02_workcell_3d.png` — 3-D workcell with the Panda
- `screenshots/03_perception_overlay.png` — RGB detections
- `screenshots/04_depth.png` — metric depth visualisation
- `screenshots/05_final_after_place.png` — cube at the destination
- `screenshots/06_final_after_place.png` — second headless run
- `screenshots/07_dashboard.png` — integrated Panda dashboard after a completed
  pick (lift 169.9 mm, place 1.0 mm, contacts L1/R1)

## Known limitations

- This is a simulator. No servo calibration, real gripper force or physical
  safety function is validated.
- The colour detector is a demo-palette fallback, not general vision. Mirage was
  not run because its model weights were not present in this environment; the
  adapter fails over rather than fabricating output.
- RRT-Connect is implemented and unit-checked for direct planning, but the
  acceptance workcell reaches targets with direct paths, so a dense-obstacle
  RRT run is not part of the recorded demo.
- Depth is a rendered z-buffer, not a noise-modelled sensor. Uncertainty is
  estimated from depth spread, not a full sensor error model.
- The planner handles rigid primitive objects; no deformables, multiple grasps
  per object, hand-eye calibration or real camera intrinsics calibration.
- The PyBullet GUI cannot be embedded in the browser; the dashboard streams the
  offscreen RGB camera and live telemetry instead.

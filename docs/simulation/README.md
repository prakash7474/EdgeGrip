# EdgeGrip Simulation V2

`src/edgegrip/simulation/` is the single authoritative simulation package for
EdgeGrip. It replaces the old `edgegrip_sim/` prototype, the `panda_sim/`
7-DOF model and the standalone V2 zip copies.

## What is included

- **Robot**: custom 6-DOF EdgeGrip Industrial Arm V2
  (`assets/urdf/edgegrip_arm_v2.urdf`) with six revolute joints, separate
  visual and collision geometry, link masses, centres of mass, inertia tensors,
  joint limits, damping/friction, effort and velocity limits.
- **Design targets**: 140 mm base, 240 mm upper arm, 200 mm forearm, 120 mm
  wrist assembly, 560 mm nominal reach, 2 kg payload target (design target,
  not a physically validated rating).
- **Grippers**: interchangeable parallel-jaw gripper
  (`parallel_jaw_gripper.urdf`) and adaptive three-finger gripper
  (`adaptive_three_finger_gripper.urdf`), with a simulated tool changer
  (attach, detach, tool identity, attachment validation, collision check).
- **Physics**: PyBullet world, workbench, obstacles, configurable box/cylinder
  objects and URDF objects, contact queries and dynamics configuration.
- **Kinematics and planning**: independent URDF-derived FK and Jacobian,
  damped least-squares numerical IK, quintic trajectories, Cartesian waypoint
  execution, collision checking, RRT-Connect and path shortcutting.
- **Control and safety**: six-joint position control with feedback, trajectory
  controller, gripper controller, joint/velocity limits, validation and
  emergency stop latch.
- **Sensors**: shared pinhole camera model (`sensors/cameras.py`), fixed
  top-down RGB camera calibrated to the table, depth camera, world/camera/robot
  transforms and a perception payload bridge. Robot Lab adds overview, side and
  follow-gripper preset views that reuse the same view/projection matrices for
  rendering and overlay projection.
- **Tasks**: pick and place planning and execution, task manager, telemetry
  events and metrics.
- **Integration**: Robot Lab backend (`PyBulletBackend` wraps
  `SimulationEngine`), API routes under `/api/robot-lab/*` and the Robot Lab
  dashboard screen.

## Package layout

```text
src/edgegrip/simulation/
├── __init__.py, __main__.py, engine.py, config.py
├── assets/urdf/{edgegrip_arm_v2,parallel_jaw_gripper,adaptive_three_finger_gripper}.urdf
├── assets/config/robot.json
├── physics/{world,collision,contacts,dynamics}.py
├── robot/{loader,joints,kinematics,dynamics,workspace}.py
├── grippers/{base,adaptive_three_finger,parallel_jaw,tool_changer}.py
├── control/{joint_controller,trajectory_controller,gripper_controller}.py
├── planning/{fk,ik,trajectory,motion_planner,collision_checker}.py
├── sensors/{rgb_camera,depth_camera,sensor_manager}.py
├── environment/{workcell,objects,obstacles}.py
├── tasks/{pick,place,task_manager}.py
├── safety/{limits,validation,emergency_stop}.py
└── telemetry/{events,metrics}.py
```

## Install

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
pip install -r requirements-simulation.txt
```

`pybullet` is required to run the physics engine. The offline model, planning,
camera and API tests do not need it.

## Run

```bash
# Headless demonstration
python -m edgegrip.simulation --headless --steps 240 --json

# Select a gripper
python -m edgegrip.simulation --headless --gripper three_finger

# Headless pick-and-place
python -m edgegrip.simulation --headless --pick-and-place

# PyBullet GUI
python -m edgegrip.simulation --gui
```

Robot Lab and the dashboard use the same engine:

```bash
python -m ui --port 8080
# open http://127.0.0.1:8080/#/robot-lab
```

The Robot Lab screen shows six joint states, joint target inputs, end-effector
pose, gripper selection and attach/detach, gripper open/close, workcell
objects, the camera frame, task timeline and telemetry.

## Tests

```bash
python -m pytest tests/simulation -q -m "not pybullet"
python -m pytest tests/robot_lab -q -m "not pybullet"
python -m pytest tests/simulation -q
```

PyBullet tests are marked `pybullet`. If PyBullet is missing or its DLLs are
blocked by machine policy, they skip with the exact import error and are never
reported as passing.

## Engineering limits

- Link inertias, friction and motor limits are plausible starter values, not
  identified from CAD or measurements.
- The 2 kg payload figure is a design target. The simulator checks a static
  gravity-torque estimate against URDF effort limits; it is not a physical
  payload rating.
- The three-finger gripper uses simplified revolute finger geometry and an
  opening-to-angle mapping. Adaptive closing is contact-driven when PyBullet is
  available.
- Grasp attachment uses validated physical finger contacts before a fixed
  constraint is created for transport; it is not an unconditional attachment.
- A simulated pick-and-place success is not evidence of real-world grasp
  success or safety.

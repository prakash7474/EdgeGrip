# Robot model and workspace

Robot Lab uses **EdgeGrip Simulation V2**, a custom **6-DOF industrial arm**
with interchangeable **parallel-jaw** and **adaptive three-finger** grippers.
The model is a simulation baseline, not a validated physical robot.

## Kinematic chain

```text
base_link (fixed, 140 mm base)
  J1_base          revolute +Z      -170° … 170°
  shoulder_link
  J2_shoulder      revolute +Y      -90° … 120°
  upper_arm_link   L1 = 0.24 m
  J3_elbow         revolute +Y      -150° … 150°
  forearm_link     L2 = 0.20 m
  J4_wrist_roll    revolute +X      -180° … 180°
  wrist_roll_link
  J5_wrist_pitch   revolute +Y      -120° … 120°
  wrist_pitch_link
  J6_wrist_yaw     revolute +X      -180° … 180°
  wrist_yaw_link
  tool_flange      fixed, wrist assembly total 0.12 m
```

- Nominal reach: 0.24 + 0.20 + 0.12 = **0.56 m** to the flange; the tool tip is
  a further 0.085 m along the flange +X axis.
- Visual geometry uses rounded light-grey links and orange spherical joint caps
  (under 8 cm). Collision geometry uses simple boxes and cylinders.
- Joint velocity limits: 2.0, 2.0, 2.5, 3.0, 3.0, 3.5 rad/s.
- Joint effort limits: 180, 180, 120, 55, 45, 35 N·m.
- URDF: `src/edgegrip/simulation/assets/urdf/edgegrip_arm_v2.urdf`.
- Config: `src/edgegrip/simulation/assets/config/robot.json` and
  `ArmConfig` in `src/edgegrip/robot_lab/config.py`.

## Kinematics and IK

`edgegrip.robot_lab.motion.kinematics.ArmKinematics` delegates to the
URDF-derived `edgegrip.simulation.robot.kinematics.RobotKinematics`.
Forward kinematics computes the full chain and geometric Jacobian without
PyBullet. Inverse kinematics uses damped least-squares numerical IK
(`edgegrip.simulation.planning.ik`) with joint-limit clamping and deterministic
multi-start seeds. Top-down grasps point the tool +X axis straight down and
set the hand yaw through the wrist joints.

## Grippers and tool changer

| Tool | Fingers | Opening | Joints |
|---|---|---|---|
| Parallel-jaw | 2 opposing, synchronized | 0 … 85 mm | `left_jaw_joint`, `right_jaw_joint` (prismatic) |
| Adaptive three-finger | 3 independent | 0 … 85 mm | `finger_1_joint`, `finger_2_joint`, `finger_3_joint` (revolute) |

The tool changer attaches a gripper to the `tool_flange` link with a common
mounting interface, validates the attachment, checks collisions after
attachment and supports detach. Grasp validation requires physical finger
contacts (both parallel jaws, or at least two of three fingers).

## Tool catalog

Six tools are defined in `tools.py` with compound primitive geometry, mass,
friction, dimensions and a handle width used for grasp opening:

| Tool | L × W × H (m) | Mass | Handle width |
|---|---|---|---|
| Screwdriver | 0.16 × 0.028 × 0.026 | 0.12 kg | 28 mm |
| Wrench | 0.18 × 0.032 × 0.014 | 0.28 kg | 18 mm |
| Hammer | 0.24 × 0.095 × 0.030 | 0.75 kg | 24 mm |
| Pliers | 0.16 × 0.050 × 0.018 | 0.20 kg | 20 mm |
| Adjustable wrench | 0.21 × 0.046 × 0.016 | 0.36 kg | 22 mm |
| Spanner | 0.20 × 0.036 × 0.012 | 0.24 kg | 18 mm |

Generate or refresh the tool URDF files after editing the catalog:

```bash
python -m edgegrip.robot_lab.assets_build
```

## Workspace

| Property | Value |
|---|---|
| Table | 0.90 m × 0.60 m, top at z = 0.75 m |
| Tray | 0.64 × 0.38 m, centre (0.0, 0.11) m, tools at least 8 cm apart |
| Arm base | (0.0, 0.42, 0.75) m on a pedestal at the back table edge |
| Planning workspace | x -0.40…0.40, y -0.28…0.28, z 0.755…1.20 m |
| Nominal reach | 0.56 m to the flange |
| Obstacles | back rail and a divider, each an AABB |
| Top-down perception camera | 640×480, 58° FOV, eye (0.0, 0.0, 1.36), target (0.0, 0.0, 0.75) |
| Overview camera | 640×480, 46° FOV, three-quarter table view |
| Named poses | `home` (parked behind the base, outside top-down view), `ready` (raised, elbow bent) |

Reachability requires both the workspace XY bounds and a radius between 0.10 m
and `max_reach - 0.03 m` from the base. A pose inside the box can still be
rejected if inverse kinematics or the collision check fails.

## Limitations

- Link inertias and friction values are plausible placeholders. They were not
  identified from a real mechanism.
- The 2 kg payload is a design target checked only by a static torque estimate.
- The simulated mass/friction of a tool is not evidence of a real grasp force.

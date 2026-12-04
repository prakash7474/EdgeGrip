# Robot model and workspace

The simulation uses a configurable **4-DOF arm approximation** with a
**three-finger hand approximation**. It is a virtual mechanism for testing
software, not a validated model of the physical EdgeGrip hand or any specific
industrial robot.

## Kinematic chain

```text
base_link (fixed)
  base_yaw          revolute +Z      -180° … 180°
  column_link
  shoulder_pitch    revolute -Y      -155° … 52°
  upper_arm_link    L1 = 0.30 m
  elbow_pitch       revolute -Y      -11° … 155°
  forearm_link      L2 = 0.29 m
  wrist_pitch       revolute -Y      -178° … 178°
  wrist_link (palm)
  three prismatic fingers (120° apart)
```

* The negative Y joint axes make a positive pitch lift the link in +Z; this
  matches `motion/kinematics.py`.
* The shoulder sits at `base_z + 0.35 m` (0.05 m base plate + 0.30 m column).
  The column height is part of the model so the elbow can stay above the table
  during a top-down approach.
* `wrist_to_tool_m = 0.11 m` is the distance from the wrist joint to the tool
  tip. A top-down grasp therefore puts the wrist 11 cm above the fingertip.
* Joint velocity limits: 1.2, 1.0, 1.2, 1.6 rad/s. Motion is interpolated at
  240 Hz; teleporting the base is not used for robot motion.

URDF: `src/edgegrip/robot_lab/assets/edgegrip_lab_arm.urdf`.
Config: `ArmConfig` / `HandConfig` in `config.py`.

## Three-finger hand

| Property | Value |
|---|---|
| Fingers | 3, prismatic, 120° around the tool axis |
| Prismatic stroke | 0 … 42 mm per finger |
| Opening range | 12 … 85 mm |
| Preshape | `spread` (open) / `pinch` |
| Finger force | 25 N |
| Finger joints | `finger_0_slide`, `finger_1_slide`, `finger_2_slide` |

The legacy two-finger `edgegrip_sim` gripper is preserved unchanged as a
baseline; Robot Lab uses its own URDF so the prototype demo keeps working.

## Tool catalog

Six tools are defined in `tools.py` with compound primitive geometry, mass,
friction, dimensions and a **handle width** used for grasp opening:

| Tool | L × W × H (m) | Mass | Handle width |
|---|---|---|---|
| Screwdriver | 0.20 × 0.032 × 0.030 | 0.12 kg | 32 mm |
| Wrench | 0.22 × 0.040 × 0.014 | 0.28 kg | 20 mm |
| Hammer | 0.30 × 0.120 × 0.035 | 0.75 kg | 28 mm |
| Pliers | 0.18 × 0.055 × 0.020 | 0.20 kg | 22 mm |
| Adjustable wrench | 0.25 × 0.052 × 0.018 | 0.36 kg | 26 mm |
| Spanner | 0.24 × 0.038 × 0.012 | 0.24 kg | 20 mm |

Tools are not identical boxes: each is a compound of boxes/cylinders with a
distinct colour. Each tool has a unique body id in the simulator, a category,
pose, collision geometry, mass, friction and bounding dimensions.

Generate or refresh the URDF files after editing the catalog:

```bash
python -m edgegrip.robot_lab.assets_build
```

## Workspace

| Property | Value |
|---|---|
| Table | 0.90 m × 0.56 m, top at z = 0.75 m |
| Arm base | (-0.30, -0.05) m |
| Planning workspace | x -0.20…0.38, y -0.28…0.28, z 0.755…1.20 m |
| Max reach | 0.59 m from the shoulder |
| Obstacles | back rail and a divider, each an AABB |
| Camera | 640×480, 58° FOV, eye (0.06, -0.62, 1.34), table target |

Reachability requires both the workspace XY bounds and a radius between 0.10 m
and `max_reach - 0.03 m` from the base. A pose inside the box can still be
rejected if inverse kinematics or the collision check fails.

## Adding a tool

1. Add a `ToolSpec` to `TOOL_CATALOG` (length, width, height, mass, handle
   width, alphanumeric aliases, primitive parts).
2. Run `python -m edgegrip.robot_lab.assets_build`.
3. Add a `ToolPlacement` to `config.default_scene()` inside the workspace.
4. Add the label to `SUPPORTED_TOOL_PROMPTS`/`ALLOWED_PROMPTS` for real
   Grounding DINO prompts.
5. Add a test next to `tests/robot_lab/test_tc_rl_grasp.py` for the new tool's
   grasp opening and reach.

## Limitations

* A 4-DOF arm cannot rotate the hand about Z independently; the base aims at
  the target and the hand inherits that yaw. A three-finger hand tolerates the
  residual orientation offset, but a requested tool-axis yaw is a preference,
  not an independently achievable rotation.
* Link inertias and friction values are plausible placeholders. They were not
  identified from a real mechanism.
* The simulated mass/friction of a tool is not evidence of a real grasp force.

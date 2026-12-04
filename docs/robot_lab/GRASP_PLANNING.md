# Grasp planning and motion

Grasp planning is deterministic, geometry-based and conservative. Detection
alone never makes a grasp valid.

## Pipeline

```text
InventoryObject
  -> ObjectGeometry        centre, major axis, length/width/height, grasp width
  -> GraspCandidate[]      offsets along the major axis, top-down pose
  -> GraspValidator        hand range, workspace, IK, collision, score
  -> GraspPlan             best valid candidate or NO_VALID_GRASP + reasons
  -> MotionPlan            home / pre-grasp / approach / close / lift
  -> MotionExecutor        joint commands, contacts, lift verification
```

### Geometry (`grasp/geometry.py`)

The pixel box is projected through the table homography. Length and width come
from the catalog for known tool categories (a rotated elongated box is much
larger than the tool); the centroid and coarse direction come from the
detection. An optional mask can refine the direction. The estimate is labelled
`catalog_prior`, `bounding_box` or `mask` in the plan.

### Candidates (`grasp/candidate_generator.py`)

* offsets at -30 %, -12 %, +12 %, +30 % of the tool length from the centre,
* top-down pose: tool tip at `table_top + max(height/2, 18 mm)`, wrist 11 cm above,
* approach 10 cm higher, lift 10 cm higher,
* opening = handle width + 12 mm, preshape `spread`.

The preferred grasp region is the handle, but a single RGB box cannot prove
which end is the handle, so candidates are generated symmetrically and scored.
For compact objects a perpendicular candidate is added.

### Validation (`grasp/validator.py`)

Every rejection is machine-readable and surfaced unchanged by the API:

| Reason prefix | Meaning |
|---|---|
| `finger_opening_exceeds_limit` | handle needs more than the 85 mm hand opening |
| `finger_opening_below_minimum` | object smaller than the 12 mm minimum |
| `outside_workspace` | grasp/approach/lift outside the configured bounds |
| `unreachable_grasp` / `_approach` / `_lift` | inverse kinematics failed; reason included |
| `collision` / `approach_collision` | link sample hit the table, rail, divider or another obstacle |

Quality (only for valid candidates) combines detection confidence (0.45),
centrality along the tool (0.30), axis alignment (0.15) and opening fit (0.10).
The highest quality valid candidate is selected; ties prefer the smaller
opening.

## Motion (`motion/`)

`ArmKinematics.inverse()` solves a vertical-hand pose analytically:

```text
base yaw   = atan2(y - base_y, x - base_x)
wrist     = tip + 0.11 m upward
2R solve   = upper arm / forearm with elbow-up and elbow-down attempts
wrist     = -90° - shoulder - elbow   (tool points down)
```

Both elbow solutions are tried against joint limits; unreachable or
limit-violating targets return a reason instead of a clamped pose. The base
aims at the target, so the hand yaw equals the base yaw (a 4-DOF limitation).

`MotionPlanner` builds `home → pre_grasp → approach → close_fingers → lift`
waypoints with interpolation steps derived from the joint velocity limits, and
rejects a plan whose total step count exceeds `max_motion_steps` (a movement
cap in addition to per-joint velocity limits). Every
waypoint and a sampled path are checked for joint limits, workspace bounds and
collisions (link capsules sampled against obstacle AABBs and the table plane).
The result records `ik_ms`, `planning_ms`, `collision_checks` and an estimated
duration. A plan that fails validation is never executed.

## Execution and verification

`MotionExecutor` commands interpolated joint targets at 240 Hz, checks the
safety controller before every step, closes the fingers only at the grasp pose,
then lifts. Verification is explicit:

* `contacts`: number of finger contacts reported by the simulator,
* `object_lift_m`: object height change measured by the simulator,
* `lift_verified`: contacts > 0 **and** lift ≥ 45 % of the configured lift,
* `verification_source: "simulator_ground_truth"`.

Success is reported only for the simulation. A simulated lift is not evidence of
a real grasp, real finger force or real object stability.

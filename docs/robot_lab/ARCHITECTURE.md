# Robot Lab architecture

Robot Lab is the simulation-only front end for Simulation V2
(`edgegrip.simulation`). It observes a table
through an RGB camera, detects tools, selects a target deterministically, plans
a grasp and a joint-space motion path, executes it in a simulation backend and
verifies the lift. It never sends commands to physical actuators and does not
change the Phase 1–9 pipeline, MQTT delivery, provider routing or the existing
dashboard screens.

## Layers

```text
dashboard (ui/static, #/robot-lab)
        |  JSON + JPEG over /api/robot-lab and /stream
FastAPI router (edgegrip.robot_lab.api)
        |  typed requests, error mapping, sync handlers in the worker threadpool
RobotLabEngine (edgegrip.robot_lab.engine)
        |
        +-- perception adapters  -> M1 Grounding DINO, mock fixture, simulator RGB
        +-- calibration          -> image pixels <-> table plane homography
        +-- tracking + inventory -> stable track ids, lifecycle states
        +-- target selector      -> instruction -> one validated target
        +-- grasp planner        -> geometry -> candidates -> validation -> best
        +-- motion planner       -> joint waypoints, limits, collisions, timing
        +-- safety controller    -> modes, e-stop, pause, staleness, duplicates
        +-- task store           -> unique ids, history, reservations
        +-- executor             -> joint commands + contact/lift verification
        +-- simulation backend   -> PyBullet (optional) or deterministic mock
```

## Core invariants

1. **Simulation only.** There is no path from this package to
   `edgegrip.actuator`, serial devices or motor drivers. The API labels every
   response `simulation_only: true`, `physical_actuation: "disabled"`.
2. **Ground truth is evaluation-only.** The inventory is built exclusively from
   detections plus the table homography. Simulator body poses are read only in
   `scene()` (labelled) and in lift verification, which reports
   `verification_source: "simulator_ground_truth"`.
3. **No fabricated perception.** Mock detections carry
   `source: "mock"` and a `MOCK PERCEPTION` label. Real modes fail with 503 when
   the model cannot run instead of returning a placeholder.
4. **Deterministic control.** Instruction parsing, candidate generation,
   validation and motion are rule-based; no LLM produces servo positions.
5. **One simulation owner.** A re-entrant state lock guards inventory/tasks; a
   separate non-blocking motion lock allows only one execution while keeping
   stop/pause responsive. The API uses synchronous handlers so FastAPI's
   threadpool, not the event loop, waits for simulation work.

## Task lifecycle

```text
IDLE -> DETECTING -> OBJECT_SELECTED -> PLANNING -> VALIDATING
     -> AWAITING_APPROVAL -> EXECUTING -> VERIFYING -> COMPLETED
```

Failure states: `NO_TARGET`, `AMBIGUOUS_TARGET`, `UNREACHABLE`, `COLLISION`,
`GRASP_FAILED`, `TIMEOUT`, `CANCELLED`, `SAFETY_STOP`. Every transition is
appended to the task history with a UTC timestamp and detail. Only one active
task may reserve an object; duplicate executions are refused with HTTP 409.

## Autonomy modes

| Mode | Detect | Plan | Execute |
|---|---|---|---|
| `OBSERVE_ONLY` (default) | yes | no | no |
| `PLAN_ONLY` | yes | yes | no |
| `ASSISTED` | yes | yes | only with `approved=true` |
| `AUTO_SIMULATION` | yes | yes | yes, validated plans only |

`AUTO_SIMULATION` always requires `confirm=true` when selected through the API.

## Backend boundary

`edgegrip.robot_lab.backend.SimulationBackend` is the seam between planning and
physics. Current implementations:

* `PyBulletBackend` — wraps `edgegrip.simulation.engine.SimulationEngine`
  (Simulation V2): loads the six-axis `edgegrip_arm_v2.urdf`, the selected
  parallel-jaw or adaptive three-finger gripper and the catalog tool URDFs,
  drives position motors, reads contacts, renders the camera with
  `getCameraImage` and exposes the V2 tool changer and safety state.
* `MockBackend` — deterministic in-process stand-in. It is explicitly **not**
  physics; it models contact against the tool's handle axis and moves an
  attached object with the tool tip. It exists so the full pipeline and UI can
  be verified offline.

`ROBOT_LAB_BACKEND=auto` uses PyBullet when it imports and otherwise falls back
to the mock backend, recording the reason in `status().backend.error`.

## Adding a new capability

* New tool: extend `tools.TOOL_CATALOG`, run
  `python -m edgegrip.robot_lab.assets_build`, add a fixture placement.
* New perception source: implement `detect(image) -> PerceptionResult` and
  select it in `build_perception`; keep the source label distinct.
* New backend: implement the protocol in `backend.py`; planning code must not
  change.

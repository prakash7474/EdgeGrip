# Robot Lab API

All routes are served by the existing dashboard app (`ui/server.py`) and are
simulation-only. They sit behind the console's existing Host, Origin/CSRF,
`X-API-Token` and read-only gates.

Base: `http://127.0.0.1:8080`

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/robot-lab/status` | backend, perception mode, arm joints/limits, end effector, active tool, safety, inventory summary, metrics |
| GET | `/api/robot-lab/scene` | inventory + labelled simulator ground truth + overlay points |
| GET | `/api/robot-lab/frame` | cached simulated RGB JPEG (`no-store`) |
| GET | `/api/robot-lab/objects` | object inventory with confidence, table coordinates, reachability and state |
| GET | `/api/robot-lab/tasks?limit=20` | recent tasks and the active task id |
| GET | `/api/robot-lab/tasks/{task_id}` | one task with history, selection, grasp and motion plans |
| POST | `/api/robot-lab/perception/run` | capture (real modes) and run the selected detector |
| POST | `/api/robot-lab/tasks` | parse an instruction and select/reserve one target |
| POST | `/api/robot-lab/tasks/{task_id}/plan` | grasp plan + motion plan + validation |
| POST | `/api/robot-lab/tasks/{task_id}/execute` | execute the validated plan in the simulator |
| POST | `/api/robot-lab/joints` | command six joint targets (rad) inside the arm limits |
| POST | `/api/robot-lab/tool` | attach `parallel` or `three_finger` through the tool changer |
| POST | `/api/robot-lab/tool/detach` | detach the active tool |
| POST | `/api/robot-lab/gripper` | open/close the active gripper or set `opening_m` |
| GET | `/api/robot-lab/telemetry` | events, metrics and simulation-only flags |
| POST | `/api/robot-lab/stop` | latch the simulation stop (not a hardware e-stop) |
| POST | `/api/robot-lab/pause` / `/resume` | pause or resume the execution loop |
| POST | `/api/robot-lab/clear-estop` | clear the simulation stop latch |
| POST | `/api/robot-lab/reset` | reset world, cancel active tasks and clear the stop |
| POST | `/api/robot-lab/mode` | change autonomy mode |

## Request bodies

```json
{"instruction": "Pick the nearest reachable screwdriver."}
```

```json
{"approved": true}
```

```json
{"joints": [0.0, -1.39, 2.17, 0.0, 0.79, 0.0]}
{"tool": "three_finger"}
{"action": "close"}
{"opening_m": 0.04}
```

```json
{"mode": "AUTO_SIMULATION", "confirm": true}
```

`AUTO_SIMULATION` requires `confirm: true`. `ASSISTED` execution requires
`approved: true`. `PLAN_ONLY` and `OBSERVE_ONLY` never execute.

## Task response

```json
{
  "task": {
    "task_id": "task-001",
    "instruction": "Pick the screwdriver.",
    "state": "AWAITING_APPROVAL",
    "track_id": "track-005",
    "label": "screwdriver",
    "reasons": [],
    "history": [
      {"state": "OBJECT_SELECTED", "timestamp": "2026-12-04T12:00:00Z", "detail": "selected screwdriver (track-005)"}
    ],
    "selection": {"status": "SELECTED", "request": {"intent": "pick", "label": "screwdriver", "policy": "unique"}},
    "grasp_plan": {
      "status": "VALID",
      "selected": {
        "candidate_id": "grasp-02",
        "grasp_position": {"x": 0.0145, "y": 0.0502, "z": 0.768},
        "opening_m": 0.044,
        "quality": 0.83,
        "joint_solution": [0.11, -0.81, 1.77, 0.00, 0.61, 0.11]
      },
      "reasons": []
    },
    "motion_plan": {
      "status": "VALID",
      "waypoints": [{"label": "pre_grasp", "joints": [0.11, -0.85, 1.65, 0.00, 0.65, 0.11], "steps": 31}],
      "collision_checks": 2837
    },
    "result": null
  }
}
```

Values are illustrative; re-run the demo for current numbers.

After execution, `result.execution` contains:

```json
{
  "status": "COMPLETED",
  "phases": ["home", "pre_grasp", "approach", "close_fingers", "lift"],
  "contacts": 3,
  "object_lift_m": 0.0955,
  "lift_verified": true,
  "verification_source": "simulator_ground_truth"
}
```

## States and errors

Task states: `IDLE`, `DETECTING`, `OBJECT_SELECTED`, `PLANNING`, `VALIDATING`,
`AWAITING_APPROVAL`, `EXECUTING`, `VERIFYING`, `COMPLETED`, `NO_TARGET`,
`AMBIGUOUS_TARGET`, `UNREACHABLE`, `COLLISION`, `GRASP_FAILED`, `TIMEOUT`,
`CANCELLED`, `SAFETY_STOP`.

| Status | When |
|---|---|
| 400 | invalid threshold/instruction, unvalidated plan, malformed mode request |
| 403 | dashboard read-only mode refuses the write |
| 404 | unknown task id |
| 409 | duplicate execution, finished task, stop latched, mode refuses motion, another execution active |
| 422 | body validation error (values are not echoed) |
| 503 | PyBullet backend requested but unavailable, or real perception cannot run |

`NO_TARGET` and `AMBIGUOUS_TARGET` are **200** responses with a task record:
the request was processed correctly, it just has no single safe target. The
reasons and candidate list explain why.

## Example

```bash
curl -s -X POST http://127.0.0.1:8080/api/robot-lab/mode \
  -H 'Content-Type: application/json' \
  -d '{"mode":"PLAN_ONLY"}'

curl -s -X POST http://127.0.0.1:8080/api/robot-lab/perception/run \
  -H 'Content-Type: application/json' -d '{}'

curl -s -X POST http://127.0.0.1:8080/api/robot-lab/tasks \
  -H 'Content-Type: application/json' \
  -d '{"instruction":"Pick the screwdriver."}'
```

Handlers are synchronous; FastAPI runs them in its worker threadpool, so a
PyBullet step never blocks the async event loop. The engine serialises backend
access and refuses concurrent executions.

# Architecture

This document describes the implemented pipeline, the data that moves through
it, and the failure handling that the tests exercise. It is a description of
the code in this repository, not a production deployment guide.

## Diagram

![Architecture diagram](assets/architecture-diagram.svg)

```mermaid
flowchart LR
    C[Camera / sample images] --> E[Edge capture]
    E --> O[(SQLite outbox\npending before send)]
    O --> P[Publisher]
    P -- MQTT QoS 1 --> M[(Mosquitto broker)]
    M --> W[Worker]
    W -- dedup by task_id --> R[Router]
    R --> PA[Provider A / mock or real]
    R --> PB[Provider B / mock or real]
    PA --> S[(Results claim\nfirst writer wins)]
    PB --> S
    S --> G[Robot decision gate]
    G --> A[Actuation policy]
    A --> L[(actuation_log\nclaim before send)]
    L --> D[Actuator: stub / serial / sim]
```

The broker and worker are expected to run on the edge machine. Only inference
providers are remote.

## Data flow

1. **Capture.** `edgegrip.capture/capture.py` takes a frame from a camera or
   falls back to the bundled sample images. A `Frame` carries the JPEG bytes,
   a name and its dimensions.
2. **Outbox.** `edgegrip.delivery/outbox.py` inserts a row with state
   `pending` before any network call. The row includes a UUID4 `task_id`
   (also the message ID), the encoded frame, an attempt number, the frame
   timestamp and a deadline.
3. **Publish.** `edgegrip.delivery/publisher.py` publishes the message over
   MQTT QoS 1 and moves the row to `sent`. It subscribes to the ACK topic and
   moves the row to `acked` only when the worker acknowledges it. Unacked rows
   are resent oldest-first with exponential backoff (1 s, 2 s, 4 s, capped at
   30 s).
4. **Broker.** Mosquitto delivers the message to the worker. QoS 1 permits
   duplicates, so the worker must tolerate redelivery.
5. **Worker dedup.** `edgegrip.delivery/worker.py` records `task_id` in
   `processed_ids`. A duplicate is acknowledged again but not processed again.
6. **Routing.** `edgegrip.routing/router.py` selects exactly one healthy provider,
   calls it sequentially, and fails over only if the attempt fails. Provider
   responses must echo the `task_id`; a mismatch is rejected and recorded.
7. **Claim.** The worker writes the decision to `results` with
   `INSERT … ON CONFLICT DO NOTHING`. The first valid writer wins; later
   responses are written to `discarded` with a reason (`duplicate`, `late`,
   `mismatch`).
8. **Decision gate.** `edgegrip.conflict/store.py` applies a decision only if it
   is not already in `applied_ids`, the deadline has not passed, and no newer
   frame has already been decided.
9. **Actuation.** `actuator/grip.py` maps `(label, score)` through a
   configuration policy to at most one action. The task is claimed in
   `actuation_log` before the command is sent, and the command ID is derived
   from the task ID.
10. **Device.** `actuator/protocol.py` frames commands as
    `command_id|command|parameters|checksum` and parses `ACK`/`NACK` replies.
    `FakeDevice` implements the same protocol for tests; `SerialActuator`
    speaks it over a serial port.

## Failure handling

| Failure | Handling | Verified by |
|---|---|---|
| Frame produced while the broker is down | Row stays `pending` in the outbox; publisher retries and drains oldest-first on reconnect | TC2.3 (broker/Docker; skipped locally) |
| Broker restarts | Unacked rows are resent; the worker re-ACKs duplicates | TC2.2 (broker/Docker; skipped locally) |
| Duplicate delivery | `processed_ids` dedup; duplicate ACK is re-sent without reprocessing | TC2.4 (broker/Docker; skipped locally) |
| Provider returns an error or times out | Router marks the attempt failed and moves to the next provider within the remaining deadline | TC3.2, TC3.3, TC3.4 |
| Provider hangs | Per-attempt read timeout derived from the deadline; failover to the next provider | TC3.8, TC4.9 |
| Every provider fails | Router returns a failure result; the gate may apply the safe default | TC3.4, TC4.7 |
| Two workers return different answers | First claim wins; the loser is recorded as `duplicate` | TC4.2, TC4.5 |
| Response arrives after the deadline | Gate refuses it and records `late`; safe default is used | TC4.7, TC4.12 |
| Worker crashes after inference, before ACK | Redelivery is deduplicated by `processed_ids`; the claim is already durable | TC4.10 |
| Edge process is killed mid-task | Restarted process sees the claim/`applied_ids` and does not apply twice | TC4.11 |
| Actuator duplicate command | `actuation_log` claim rejects a second action; the device's 32-command ring ACKs but does not re-execute | TC5b.3, TC5b.7 |
| Device does not answer | `SerialActuator` returns an unacknowledged result with reason `timeout`; it does not raise | TC5b.6 |
| Heartbeat stops | Firmware/FakeDevice drops to safe state and refuses motion until re-armed | TC5b.8 |

The tested scope is limited to these cases. Storage corruption, a full disk
during a write, and untested broker/network partitions are outside it.

## Deadlines

- Every task carries a `deadline` from the edge.
- The router computes each attempt's budget from the remaining deadline divided
  by the number of remaining providers, with a floor. The budget is split into
  connect and read timeouts.
- A provider that hangs consumes only its share; the next provider still gets a
  usable budget.
- After the deadline, the gate applies the configured safe default and refuses
  late answers. Late answers are logged, not applied.

TC4.9 measures the deadline-derived attempt timeout with two mock providers
(one hanging, one healthy, 1.5 s deadline). The committed numbers are in
[measurements.md](measurements.md).

## Claim-before-send logic

Three claims are made before an external side effect:

1. **Outbox before publish.** The `pending` row is committed before MQTT sees
   the frame. A crash between capture and send leaves a durable pending row,
   not an untracked frame.
2. **Result before application.** `INSERT … ON CONFLICT DO NOTHING` on
   `results` makes the first response the only one that can drive the robot.
3. **Actuation before command.** `actuation_log.task_id` is the primary key and
   the row is written before the actuator call. The command ID is derived from
   the task ID, so a retry after a crash reuses the same ID.

The actuation trade-off is deliberately fail-safe: a crash after the claim but
before the send leaves an unconfirmed row and no motion. The row is reported
for operator review; it is not retried automatically.

## Phase 8 decision routing

Phase 8 adds four optional layers around the existing pipeline. None of them
replaces the Phase 4 gate or the actuation claim; the cascade still calls
`ActuationGrip.try_apply`, so both the tree and the agent path are gated and
claimed before anything is sent.

```
pinned manifest ──► ModelStore.pull ──► SHA-256 verify ──► /health
                                         (safetensors only)

frame features ──► decision tree ──► in training range? ──no──┐
                         │                                    │
                         │ leaf Wilson bound/support ok? ──no─┤
                         │ yes                                │
                         ├──────────────► action              │
                         │                                    │
                         └─ random audit sample ──► agent     │
                                                              ▼
                                              pluggable agent ──► action
                                                              │
                                                              ▼
        ActuationGrip: Phase 4 gate → policy → actuation claim → send
                                                              │
                                                              ▼
                                                     decision_log (SQLite)

healthy + circuit-closed + local_only + remaining deadline
                         ──► bandit (ε-greedy / Thompson)
                                  │
                                  └─ reward = -latency_weight*ms
                                               - cost_weight*cost
                                               - failure_penalty
```

Leaf evidence is the 95% Wilson lower bound of the validation-split accuracy,
not the raw training frequency.

**Registry.** The manifest pins one `(model_id, version)` per model. A server
pulls the artifact, verifies the pinned SHA-256, and refuses anything that is
not safetensors. Pickle formats are rejected by suffix and by declared format
before a byte is copied, because unpickling executes code. The model's
`model_id` and `version` are exposed on `/health`. A router-level filter uses
the same pin: a provider reporting a different version is skipped.

**Decision log.** One row per decision: task id, timestamp, model/tree version,
decider (`rule|tree|agent`), leaf id, structured features, action, confidence,
gate result, latency, tokens, cost, outcome and explanation. Only a SHA-256 of
the frame is kept by default. Small thumbnails are opt-in and have their own
(shorter) retention. `audited` marks a task that also went to the agent;
`audit_sampled` (separate column) records that the cascade chose it by random
sampling, so a manual review and an automatic audit can be told apart.

**Tree cascade.** Training uses structured features only and only `success` or
audited `unknown` rows, split in time order. The fitted sklearn tree is
converted to arrays and stored as safetensors, with text rules and JSON
metadata beside it; the metadata also carries the dataset snapshot used for
retraining, the training min/max per feature, the lowest training top score and
the declared label set.

Leaf confidence is computed on the validation split only: for each leaf the
trainer records how many held-out rows reached it and how many were classified
correctly, and stores the 95% Wilson lower bound. A leaf is trusted only when
that bound and its validation sample count clear the per-action thresholds;
grip is stricter than release/hold. Novel inputs — a feature outside the
training dataset range, an unseen label, or a top score below the training
minimum — escalate to the agent without consulting the thresholds.

Shadow mode compares predictions with the acting agent. Audit sampling draws a
random, seeded fraction of tree-handled tasks for the agent. Disagreement over
a sliding window disables the tree; later tasks go to the agent. `retrain_tree`
merges the saved dataset snapshot with new log rows and reports accuracy on
audited rows that carry a supervised outcome.

**Bandit.** The bandit is only reached after the router's hard filters: a
provider must be healthy, its circuit must allow a request, a `local_only` task
must not see a cloud or non-local provider, and a provider whose expected
latency exceeds the remaining deadline is skipped by exploitation and
exploration alike. The reward is measured latency, cost and a failure penalty,
weighted by config with documented units (reward per millisecond, per cost unit
and per failed attempt). Offline replay uses the EWMA preference as the
comparison arm; it is biased because only the chosen provider's outcome exists,
so it is reported as a sanity check rather than evidence of improvement. The
A/B switch assigns by task-id hash, and only the bandit arm learns from live
outcomes.

## Components

| Path | Responsibility |
|---|---|
| `edgegrip.capture/` | capture, HTTP client, benchmark and configuration |
| `edgegrip.delivery/` | outbox, publisher, worker, message format |
| `edgegrip.routing/` | health checks, circuit breaker, EWMA preference, failover, providers |
| `edgegrip.conflict/` | task context, result claims, discard log, decision gate |
| `actuator/` | actuator interface, policy, actuation log, serial protocol, fake device |
| `mock_server/` | deterministic HTTP inference mock used by tests |
| `real_server/` | optional detection/classification endpoint with token auth |
| `tools/` | Phase 6 webcam capture and session-based dataset splitting |
| `training/` | Phase 6 fine-tuning, locked-test evaluation and model card |
| `config/` | Phase 6 training config and classification policy example |
| `ui/` | Phase 7 FastAPI dashboard, demo/live sources and static page |
| `edgegrip.routing/telemetry.py` | opt-in, non-blocking JSONL provider telemetry for the dashboard |
| `models/registry.py` | pinned manifests, SHA-256 verification, safetensors-only loading, health and rollback |
| `decisions/log.py` | SQLite decision log, hash-only frames, thumbnail/row retention |
| `decisions/agent.py` | pluggable agent interface and deterministic fake agent |
| `decisions/tree.py` | structured-feature training, validation Wilson bound, novelty guards, safetensors artifact, cascade, shadow/random-audit/drift, retraining, savings |
| `routing/bandit.py` | contextual bandit, hard constraints incl. deadline, weighted reward, biased offline replay and live A/B switch |
| `firmware/` | untested ESP32/Arduino sketch |
| `benchmarks/` | loopback router overhead benchmark |
| `edgegrip.simulation/` | Simulation V2: six-axis arm URDF, physics, kinematics/IK, planning, grippers and tool changer, workcell, RGB-D sensors, safety, tasks and telemetry |
| `edgegrip.robot_lab/` | Robot Lab engine/API/UI: perception adapters, calibration, tracking, target selection, grasp/motion planning, execution and verification using Simulation V2 (PyBullet backend) or a deterministic mock backend |

## Simulation V2

`src/edgegrip/simulation/` is the single simulation implementation. It
contains the custom six-axis EdgeGrip Industrial Arm V2 URDF (separate
visual and collision geometry, inertias, limits and effort/velocity
limits), parallel-jaw and adaptive three-finger grippers with a tool
changer, a workcell with obstacles and configurable objects, RGB-D camera
models, joint/trajectory/gripper controllers, safety limits and emergency
stop, damped least-squares IK, FK/Jacobian, collision checking, RRT-Connect
and Cartesian planning, quintic trajectories, pick/place tasks and telemetry.

Robot Lab (`src/edgegrip/robot_lab/`) is the perception-driven picking front
end and dashboard API (`/api/robot-lab/*`). Its PyBullet backend wraps
`SimulationEngine`; its mock backend allows offline pipeline tests. The
dashboard screen `#/robot-lab` exposes six-axis joint control, tool
attach/detach, gripper open/close, mode, stop/pause/resume/reset, task
planning/execution and telemetry. The legacy `edgegrip_sim/` prototype,
`panda_sim/` 7-DOF Panda model, standalone V2 folder/zip and the Panda API
and screen were removed.

The 2 kg payload figure is a design target; it is checked only by a static
torque estimate against URDF effort limits (`payload_validated` is false)
and has no physical payload test. PyBullet was not installed in this
workspace, so physics behaviour is implemented but unverified here. See
`docs/simulation/README.md` and `docs/robot_lab/TEST_RESULTS.md`.

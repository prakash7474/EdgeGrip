> **Historical audit.** This document records the pre-migration Robot Lab.
> The 4-DOF arm and `edgegrip_sim/` prototype were replaced by EdgeGrip
> Simulation V2 (`src/edgegrip/simulation/`); see `docs/simulation/README.md`.

# Robot Lab — repository audit (Stage 1)

Date: 2026-12-04. Scope: inspect before editing; record what exists, what is
reused and what must be added. No code was changed to produce this document.

## 1. What exists today

| Area | Location | State |
|---|---|---|
| Tool detection (M1) | `src/edgegrip/perception/` + `perception/` shim | Working offline: config, lazy Grounding DINO loader, detector with prompt/threshold validation, image validation, annotated output, FastAPI app, CLI. 18 offline tests pass; the real model is gated by `RUN_REAL_MODEL=1`. |
| Simulation | `edgegrip_sim/` | Prototype only: one table, one two-finger proxy gripper URDF, one screwdriver proxy URDF, a kinematic XYZ stage (`VirtualXYZStage`), scripted open→position→close→lift→verify demo, planar homography helper. 3 offline tests pass; 1 PyBullet smoke test skips here. |
| Dashboard | `ui/` | FastAPI app (`ui/server.py`) + plain HTML/CSS/JS (`ui/static/`). Hash router, 13 screens, Host/Origin/CSRF/token gate, read-only mode, append-only audit log, demo/live data layer with explicit "insufficient data" states. |
| Tests | `tests/` | pytest, `testpaths = tests`. Names map to milestone IDs; `scripts/check_docs.py` requires every collected test to have a README row and vice versa. `tests/perception/` holds the M1 suite. |
| Docs | `docs/` | Phase docs, M1 perception docs, measurements, UI/security/testing. No Robot Lab docs. |
| Dependencies | `requirements*.txt`, `pyproject.toml`, `pytest.ini` | Base: FastAPI, numpy, Pillow, OpenCV, pydantic. Perception: transformers/torch (not installed/runnable here). Simulation: `pybullet` (no wheel for Python 3.14; its DLL is blocked by an Application Control policy on this machine). Markers: `real_model`, `pybullet`. |

## 2. Existing robot / scene model

* `edgegrip_parallel_gripper.urdf`: `wrist_base` + two prismatic fingers
  (`left_finger_slide`, `right_finger_slide`, 0–60 mm, 60 N, 0.15 m/s).
* `VirtualXYZStage` interpolates the **base pose** of the gripper by repeated
  `resetBasePositionAndOrientation` calls. It is a fixture, not a robot arm:
  no joints, no IK, no collision-aware planning.
* The screwdriver proxy is a single URDF at a fixed start pose. `tasks.py`
  hard-codes the grasp point to the object's start position: the "perception"
  is a configured constant, not a detection.
* `perception_bridge.PlanarCalibration` only accepts a homography supplied by
  the caller; nothing builds one from camera parameters.

## 3. Existing perception interface (reused, not duplicated)

`GroundingDinoDetector.detect(image, prompts=..., box_threshold=...,
text_threshold=..., task_id=...) -> DetectionResult` with
`Detection(label, score, box{x1,y1,x2,y2})` and measured `inference_ms`.
The model is loaded once through `GroundingDinoModelLoader` and guarded by a
lock. Robot Lab will wrap this object; it will not load a second model.

Limitations to carry forward honestly:

* Grounding DINO scores are not calibrated probabilities.
* A single RGB frame has no metric depth. Table-plane coordinates come from a
  homography, so only planar tabletop poses are recoverable.
* No SAM 2 code or weights exist in the repository.

## 4. Existing dashboard architecture (extended, not replaced)

* `create_app(...)` builds one FastAPI app, registers middleware, mounts
  `/static`, and returns it. Screens are `<section data-screen="...">` blocks
  driven by a hash router in `app.js`; every screen reuses the `.panel`,
  `.screen-head`, `.data-table` and `.button` classes in `app.css`.
* Data comes from `/api/*` JSON endpoints; frames from `/stream/frame` with
  `Cache-Control: no-store`.
* Existing security invariants that a new route must respect: Host check,
  Origin/CSRF check on unsafe methods, optional `X-API-Token`, read-only mode,
  and no secret echoing in errors.

## 5. Dependency and platform constraints (important)

* `import pybullet` fails here: `ImportError: DLL load failed ... An
  Application Control policy has blocked this file` (Python 3.14). It is not
  installed for any interpreter available in this workspace.
* `import torch` fails the same way (`c10.dll`), so real Grounding DINO
  inference and SAM 2 cannot be executed here.
* Consequence: Robot Lab is built with a **backend boundary**. Planning,
  selection, inventory, tracking, safety and the task state machine are pure
  Python and fully testable. The PyBullet backend is optional and gated by the
  `pybullet` marker. A deterministic mock backend supports the offline demo and
  is labelled as a mock everywhere it appears.

## 6. What Robot Lab adds

| Stage | New package/module |
|---|---|
| Robot model | `src/edgegrip/robot_lab/assets/` (4-DOF arm + 3-finger hand URDF, six tool URDFs), `motion/kinematics.py` |
| Workspace | `tools.py` catalog, `sim_backend.py` scene builder |
| Perception pipeline | `perception.py` adapters (mock, M1 Grounding DINO, simulator RGB, optional SAM 2), `calibration.py`, `tracking.py`, `inventory.py` |
| Decision engine | `target_selector.py` |
| Grasp planning | `grasp/{geometry,candidate_generator,validator,planner}.py` |
| Motion + safety | `motion/{planner,collision_checker,executor}.py`, `safety.py`, `tasks.py` |
| API + UI | `api.py` mounted by `ui/server.py`; new `#/robot-lab` screen |
| Tests + docs | `tests/robot_lab/`, `docs/robot_lab/`, README section |

## 7. Non-goals and preserved behaviour

* No physical actuator commands. Every motion path ends at the simulation
  backend; the existing actuator package is untouched.
* No change to Phase 1–9 code paths, MQTT delivery, provider routing, conflict
  handling, or the existing dashboard screens.
* No LLM in the control loop: target parsing and every movement decision are
  deterministic rules.
* No second Grounding DINO loader; no new heavyweight tracking model (IoU +
  centroid only).
* Existing proxy gripper and screwdriver demo are preserved for regression;
  the new arm is a separate URDF and does not modify `edgegrip_sim`.

## 8. Verification plan

Each stage runs its own checks: `python -m pytest tests/robot_lab -q` for the
new engine, the full offline suite for regressions, and
`python -m scripts.check_docs` for documentation consistency. PyBullet-only
tests run only where `pybullet` imports successfully and are reported as
skipped — never as passed — everywhere else.

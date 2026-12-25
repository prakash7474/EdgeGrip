# M4 integration-readiness report

Date: 2026-12-24
Milestone: M4 (end-to-end Robot Lab pick-and-place workflow)
Verdict: **not ready**. M4 implementation did not start.

M4 may not be built until the M3 simulation corrections are available in the
development baseline. This report records the measured evidence.

## 1. Environment

- WSL2 Ubuntu, `/mnt/c/Users/Prakash/EdgeGrip` (main worktree).
- Project venv: `./venv/bin/python` 3.14.4 (no PyBullet wheel exists for
  Python 3.14).
- PyBullet runs used a separate environment:
  `/tmp/eg-m4-venv` (Python 3.11.18, PyBullet 3.2.7, API 202010061, `DIRECT`),
  the same approach the M3 report documents. Offline gates used the project
  venv.
- No Docker/Mosquitto, so the Phase 2 broker tests remain environment-skipped.

## 2. Repository state

| Ref | SHA | Notes |
| --- | --- | --- |
| `feature/edgegrip-sim` (checked out) | `fb312f0` | development baseline; contains the M2 composition root |
| `M2` reference HEAD (report) | `fb7a7e5` | ancestor of the baseline |
| `M3` reference HEAD (report) | `fb7a7e5` | ancestor of the baseline |
| `feature/edgegrip-m3-physics-validation` | `fb7a7e5` | M3 work in `/mnt/c/Users/Prakash/EdgeGrip-m3`, **uncommitted** |
| `main` / `origin/main` | `01c6f7e` / `9c5eb4d` | no `application/` package |

- The baseline diff of the main worktree is 71 files, 17715 insertions and
  17715 deletions, and is **line-ending only**: `git diff --ignore-all-space`
  is empty. No content is uncommitted in the main worktree.
- `git diff --check` fails on that CRLF churn (trailing whitespace), so gate 9
  is already red before any M4 change.
- `python -m scripts.check_docs` already exits 1 on the baseline: seven
  collected tests (`test_local_*`, `test_frame_gated_perception_*`,
  `test_extract_json_*`) have no derivable test ID in `scripts/check_docs.py`
  and no README table row. Gate 8 is red independent of M4.

## 3. M2 status: available and integrated

- `src/edgegrip/application/` (`composition.py`, `context.py`, `lifecycle.py`,
  `settings.py`) and `tests/application/` are committed (`13a7020`) on the
  baseline branch.
- `tests/core tests/application`: **24 passed** on the baseline.

## 4. M3 status: complete, but not integrated

- M3 exists only as uncommitted changes in the `/mnt/c/Users/Prakash/EdgeGrip-m3`
  worktree (11 content-modified files, 3 untracked files:
  `docs/simulation/M3_PHYSICS_VALIDATION.md`, `tests/simulation/test_m3_model.py`,
  `tests/simulation/test_m3_physics.py`). No branch contains them.
- Verified in its own worktree: `tests/simulation -m pybullet` -> **18 passed**.
  So M3 is not incomplete; it is simply not merged.
- The baseline branch carries a *different, partial* copy of the same ideas
  (mount rotation in `tool_changer.py`, `robot.json`, `config.py`), not the M3
  corrections. `PhysicsWorld.set_collision_filter` does not exist in the
  baseline.
- The M3 worktree diff does **not** apply to the baseline: `robot.json`,
  `config.py`, `tool_changer.py` and `physics/world.py` all reject the patch.
  Integration needs a real port, not a cherry-pick.

## 5. Measured consequence in the baseline

`tests/simulation -m pybullet` on `fb312f0`: **12 passed, 2 failed**
(79 deselected).

```
FAILED tests/simulation/test_simulation_pybullet.py::test_physical_contact_and_pick_and_place
FAILED tests/simulation/test_simulation_pybullet.py::test_payload_2kg_object_can_be_spawned_and_held
```

Reproduced directly against `SimulationEngine.pick_and_place` with the existing
`0.35 kg`, `0.08 m` block fixture:

```
status: PLAN_FAILED
reasons: start: forearm collides with the table at z=0.729
         start: forearm collides with the table at z=0.717
         start: forearm collides with the table at z=0.706
         start: forearm collides with the table at z=0.695
```

`Robot Lab` PyBullet tests pass (12 passed in the combined run), and the
zero-joint start pose is collision-free (`checks=36`), so the failure is in the
transition to the pre-grasp pose: the collision model and the workcell layout
disagree.

Probable cause, for the M3 owner to confirm:

- `SimulationConfig.base_position = (0.0, 0.42, 0.75)` puts the arm on a
  pedestal outside the `0.90 x 0.60 m` table, but `CollisionChecker` applies the
  `table_top_z = 0.75` plane everywhere, including over the pedestal. The M3
  report was written for `base_position = (-0.30, -0.05, 0.75)`.
- With that base, every pre-grasp transition that dips a forearm below the
  table plane is rejected, so no pick plan can be produced.

The existing pick-and-place acceptance test therefore cannot pass, and M4
cannot obtain the physical grasp/lift/place evidence it is required to report.

## 6. Blockers for M4

1. M3 corrections are absent from every branch, and the baseline's substitute
   implementation fails the pick-and-place acceptance test.
2. Gate 5 (simulation, PyBullet) is red on the baseline.
3. M4 verification requires exactly the broken path (grasp contact, lift
   height, placement pose) inside `SimulationEngine`.
4. Gate 9 is red from pre-existing CRLF churn; it must be reset before M4
   results are meaningful.

## 7. What would unblock M4

Any one of these, chosen by the repository owner:

- Port the M3 worktree corrections onto the baseline (resolve the four
  conflicting files), then re-run `tests/simulation -m pybullet` until the
  pick-and-place test passes.
- Re-base the simulation layout so the collision model matches
  `base_position` (pedestal-aware table bounds), then re-validate.
- Restore the M3-era layout (`base_position = (-0.30, -0.05, 0.75)`) if the
  newer pedestal layout is not intended.

After that, create `../EdgeGrip-m4` from the corrected baseline and implement
M4: coordinate pipeline, target selection, grasp planning, motion integration,
task state machine, physical verification, Robot Lab UI, telemetry, tests.

## 8. Changes made by this investigation

- None to source, tests or configuration.
- Added this report only.
- The M3 worktree was read and its tests were run with
  `PYTHONDONTWRITEBYTECODE=1` and `-p no:cacheprovider`; nothing in it was
  written.
- No commit, push, merge, cherry-pick or PR change.

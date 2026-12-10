"""Acceptance demonstration for the Panda 7-DOF simulation.

Usage::

    python -m edgegrip.panda_sim            # headless, twice
    python -m edgegrip.panda_sim --gui      # watch the PyBullet window
    python -m edgegrip.panda_sim --repeat 1 --output-dir docs/panda_sim/screenshots

The demo spawns the three acceptance objects, captures RGB-D, runs perception,
executes an autonomous pick-and-place and saves real rendered frames. It prints
measurements from this run; no benchmark number is estimated.
"""

from __future__ import annotations

import argparse
import json
import math
import time
from dataclasses import replace
from pathlib import Path

import numpy as np

from .config import PandaSimConfig, load_config
from .engine import PandaSimEngine

DEFAULT_SCREENSHOT_DIR = Path(__file__).resolve().parents[3] / "docs" / "panda_sim" / "screenshots"
DEFAULT_RESULT = Path(__file__).resolve().parents[3] / "docs" / "panda_sim" / "acceptance_result.json"


def _save_rgb(frame, path: Path) -> None:
    from PIL import Image

    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(frame.rgb.astype(np.uint8)).save(path)


def _save_depth(frame, path: Path) -> None:
    from PIL import Image

    depth = frame.depth_m.copy()
    valid = depth > 0
    if valid.any():
        lo, hi = np.percentile(depth[valid], 2), np.percentile(depth[valid], 98)
        normalized = np.clip((depth - lo) / max(1e-6, hi - lo), 0.0, 1.0)
    else:
        normalized = np.zeros_like(depth)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        import cv2

        coloured = cv2.applyColorMap(
            (normalized * 255).astype(np.uint8), cv2.COLORMAP_INFERNO
        )
        coloured = cv2.cvtColor(coloured, cv2.COLOR_BGR2RGB)
        coloured[~valid] = 0
        Image.fromarray(coloured).save(path)
    except Exception:
        Image.fromarray((normalized * 255).astype(np.uint8)).save(path)


def _save_overlay(frame, observations, path: Path) -> None:
    from PIL import Image, ImageDraw

    image = Image.fromarray(frame.rgb.astype(np.uint8))
    draw = ImageDraw.Draw(image)
    for observation in observations:
        x1, y1, x2, y2 = observation.box
        colour = (80, 230, 140) if observation.valid else (255, 120, 120)
        draw.rectangle([x1, y1, x2, y2], outline=colour, width=2)
        label = f"{observation.label} {observation.confidence:.2f}"
        draw.text((x1 + 3, max(0, y1 - 12)), label, fill=colour)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path)


def _render_aux(engine, eye, target, path: Path, width=800, height=600) -> None:
    p = engine.manager.p
    view = p.computeViewMatrix(eye, target, [0, 0, 1])
    projection = p.computeProjectionMatrixFOV(
        fov=55, aspect=width / height, nearVal=0.05, farVal=4.0
    )
    _, _, rgba, _, _ = p.getCameraImage(
        width,
        height,
        view,
        projection,
        renderer=p.ER_TINY_RENDERER,
        shadow=1,
        lightDirection=[0.4, -0.4, 1.0],
        physicsClientId=engine.manager.client_id,
    )
    from PIL import Image

    rgb = np.reshape(np.asarray(rgba, dtype=np.uint8), (height, width, 4))[:, :, :3]
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(rgb).save(path)


def _spawn_scene(engine) -> list[str]:
    engine.spawn_object(
        "cube", position=(0.45, -0.08, 0.42), mass=0.10,
        color=(0.85, 0.22, 0.18, 1.0), name="red_cube",
    )
    engine.spawn_object(
        "cylinder", position=(0.52, 0.10, 0.44), size=(0.02, 0.08), mass=0.12,
        color=(0.20, 0.35, 0.90, 1.0), name="blue_cylinder",
    )
    engine.spawn_object(
        "small_box", position=(0.38, 0.14, 0.415), size=(0.015, 0.015, 0.015),
        mass=0.06, color=(0.85, 0.62, 0.15, 1.0), name="small_box",
    )
    engine.manager.step(180)
    return ["red_cube", "blue_cylinder", "small_box"]


def _timed(fn, *args, **kwargs):
    started = time.perf_counter()
    value = fn(*args, **kwargs)
    return value, (time.perf_counter() - started) * 1000.0


def run_demo(
    config: PandaSimConfig,
    *,
    repeat: int = 2,
    output_dir: Path | str = DEFAULT_SCREENSHOT_DIR,
    result_path: Path | str = DEFAULT_RESULT,
) -> dict:
    output_dir = Path(output_dir)
    result_path = Path(result_path)
    screenshot_paths: list[str] = []
    runs: list[dict] = []
    benchmarks: dict[str, object] = {}
    engine = PandaSimEngine(config)
    try:
        engine.start()
        _spawn_scene(engine)

        # --- deterministic measurements on this machine --------------------
        started = time.perf_counter()
        engine.manager.step(240)
        benchmarks["physics_240_steps_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
        benchmarks["physics_frequency_hz"] = round(240 / max(1e-6, (time.perf_counter() - started)), 1)

        _, ik_ms = _timed(engine.ik.solve, (0.45, -0.08, 0.60))
        benchmarks["ik_solve_ms"] = round(ik_ms, 3)
        frame, camera_ms = _timed(engine.capture)
        benchmarks["camera_capture_ms"] = round(camera_ms, 3)
        _, perception_ms = _timed(engine.run_perception, "Pick the red cube.")
        benchmarks["perception_ms"] = round(perception_ms, 3)
        start_joints = engine.kinematics.get_joint_positions()
        goal = [0.1, -0.6, 0.0, -2.2, 0.0, 1.5, 0.8]
        plan, planning_ms = _timed(engine.planner.plan_joint_path, start_joints, goal)
        benchmarks["motion_planning_ms"] = round(planning_ms, 3)
        benchmarks["motion_plan_method"] = plan.method

        frame = engine.capture()
        initial = output_dir / "01_initial_rgb.png"
        _save_rgb(frame, initial)
        screenshot_paths.append(str(initial))
        aux = output_dir / "02_workcell_3d.png"
        _render_aux(engine, (1.05, -1.15, 1.05), (0.40, 0.0, 0.55), aux)
        screenshot_paths.append(str(aux))

        perception = engine.run_perception("Pick the red cube.")
        overlay = output_dir / "03_perception_overlay.png"
        _save_overlay(perception.frame, perception.observations, overlay)
        screenshot_paths.append(str(overlay))
        depth_image = output_dir / "04_depth.png"
        _save_depth(perception.frame, depth_image)
        screenshot_paths.append(str(depth_image))

        for index in range(max(1, repeat)):
            before = engine.objects.get("red_cube").position
            record = engine.run_pick("Pick the red cube.")
            final = engine.wait_for_task(record.task_id, timeout=config.task_timeout_s)
            engine.objects.refresh()
            after = engine.objects.get("red_cube").position
            run = {
                "run": index + 1,
                "task_id": record.task_id,
                "state": final["state"],
                "success": final["success"],
                "reasons": final["reasons"],
                "lift_m": final["lift_m"],
                "place_error_m": final["place_error_m"],
                "grasp_contacts": final["contacts"].get("grasp") if final.get("contacts") else None,
                "release_contacts": final["contacts"].get("after_release") if final.get("contacts") else None,
                "estimate_error_m": final.get("target", {}).get("estimate_error_m"),
                "object_start_m": [round(value, 5) for value in before],
                "object_end_m": [round(value, 5) for value in after],
                "object_displacement_m": round(math.dist(before, after), 5),
                "task_total_ms": final.get("latencies_ms", {}).get("task_total_ms"),
                "perception_ms": final.get("latencies_ms", {}).get("perception_ms"),
                "history": [event["state"] for event in final["history"]],
            }
            runs.append(run)
            final_frame = output_dir / f"0{5 + index}_final_after_place.png"
            _save_rgb(engine.capture(), final_frame)
            screenshot_paths.append(str(final_frame))
            if index + 1 < repeat:
                engine.reset()
                engine.manager.step(180)

        result = {
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "mode": "GUI" if config.gui else "DIRECT (headless)",
            "robot": {
                "model": "Franka Emika Panda",
                "urdf": config.robot_urdf,
                "dof": 7,
                "gripper": "parallel jaw (panda_finger_joint1/2)",
                "joints": engine.robot.to_dict()["arm_joints"],
                "finger_joints": engine.robot.to_dict()["finger_joints"],
                "home_joints": list(config.home_joints),
            },
            "camera": config.camera.to_dict(),
            "workspace": config.workspace.to_dict(),
            "benchmarks": benchmarks,
            "runs": runs,
            "screenshots": screenshot_paths,
            "success": all(run["success"] for run in runs),
            "limitations": [
                "Simulation only; no physical actuator was commanded.",
                "Colour-class perception is calibrated for the demo palette. Mirage is used when MIRAGE_ENABLED=true and the model is available.",
                "Depth is the PyBullet depth buffer; uncertainty is reported per observation and unreliable estimates are rejected.",
                "Collision-aware planning is RRT-Connect when a direct joint path collides; this workcell usually plans directly.",
                "No GPU was used; timing numbers above are from this machine's CPU run.",
            ],
        }
        result_path.parent.mkdir(parents=True, exist_ok=True)
        result_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
        return result
    finally:
        engine.stop()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="EdgeGrip Panda 7-DOF acceptance demo")
    parser.add_argument("--gui", action="store_true", help="open the PyBullet viewer")
    parser.add_argument("--repeat", type=int, default=2, help="number of pick runs (default 2)")
    parser.add_argument("--output-dir", default=str(DEFAULT_SCREENSHOT_DIR))
    parser.add_argument("--result", default=str(DEFAULT_RESULT))
    parser.add_argument("--speed", type=float, default=2.0, help="joint speed limit rad/s")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = replace(
        load_config(),
        gui=args.gui,
        max_joint_speed_rad_s=max(0.2, min(2.61, args.speed)),
    )
    result = run_demo(config, repeat=max(1, args.repeat), output_dir=args.output_dir, result_path=args.result)
    summary = {
        "success": result["success"],
        "mode": result["mode"],
        "benchmarks": result["benchmarks"],
        "runs": [
            {
                key: run[key]
                for key in (
                    "run", "state", "success", "lift_m", "place_error_m",
                    "object_displacement_m", "task_total_ms",
                )
            }
            for run in result["runs"]
        ],
        "screenshots": result["screenshots"],
    }
    print(json.dumps(summary, indent=2))
    return 0 if result["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

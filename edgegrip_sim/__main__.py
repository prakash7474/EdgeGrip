"""Command-line entry point for EdgeGrip simulation."""
from __future__ import annotations

import argparse
import json
import sys

from .config import SimulationConfig
from .models import load_gripper, load_screwdriver
from .tasks import run_screwdriver_pick
from .world import SimulationWorld


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="EdgeGrip PyBullet virtual pick test")
    parser.add_argument("--gui", action="store_true", help="Open the interactive PyBullet viewer")
    parser.add_argument("--headless", action="store_true", help="Run without a GUI")
    parser.add_argument("--test", action="store_true", help="Run one deterministic screwdriver pick test")
    parser.add_argument("--target", default="screwdriver", help="Prototype target; currently screwdriver only")
    parser.add_argument("--task-id", default="sim-pick-001")
    parser.add_argument("--result", default="simulation_result.json", help="Path for JSON result")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.target.lower() != "screwdriver":
        print("Only the screwdriver proxy is implemented in this prototype.", file=sys.stderr)
        return 2
    gui = bool(args.gui or not args.headless)
    config = SimulationConfig(gui_sleep=gui)
    try:
        with SimulationWorld(gui=gui, config=config) as world:
            object_id = load_screwdriver(world)
            gripper_id, joints = load_gripper(world)
            world.step(120)
            if args.test or args.headless:
                result = run_screwdriver_pick(
                    world, gripper_id, joints, object_id, task_id=args.task_id,
                )
                with open(args.result, "w", encoding="utf-8") as handle:
                    json.dump(result.to_dict(), handle, indent=2)
                print(json.dumps(result.to_dict(), indent=2))
                # Keep the GUI open after a visual test so the user can inspect
                # the final pose and object state. Close the PyBullet window to exit.
                if gui:
                    print("Simulation finished. Close the PyBullet window to exit.")
                    while world.p.isConnected(world.client_id):
                        world.step(1)
                return 0 if result.success else 1
            print("EdgeGrip simulation ready. Close the PyBullet window to exit.")
            while world.p.isConnected(world.client_id):
                world.step(1)
        return 0
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())

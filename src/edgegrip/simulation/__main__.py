"""Run EdgeGrip Simulation V2 from the command line.

Examples:
    python -m edgegrip.simulation --headless --steps 240
    python -m edgegrip.simulation --gui --gripper three_finger
    python -m edgegrip.simulation --headless --pick-and-place
"""

from __future__ import annotations

import argparse
import json

from .engine import SimulationEngine


def main() -> int:
    parser = argparse.ArgumentParser(description="EdgeGrip Simulation V2 (PyBullet six-axis arm)")
    parser.add_argument("--gui", action="store_true", help="open the PyBullet GUI")
    parser.add_argument("--headless", action="store_true", help="run without a GUI")
    parser.add_argument("--steps", type=int, default=240)
    parser.add_argument("--gripper", choices=["parallel", "three_finger"], default="parallel")
    parser.add_argument("--pick-and-place", action="store_true")
    parser.add_argument("--json", action="store_true", help="print JSON status")
    args = parser.parse_args()

    gui = args.gui and not args.headless
    engine = SimulationEngine(gui=gui)
    try:
        engine.start()
        engine.select_tool(args.gripper)
        engine.step(args.steps)
        result: dict = {"status": engine.status()}
        if args.pick_and_place:
            if engine.workcell.objects.get("test_block") is None:
                from .environment.objects import ObjectSpec

                engine.add_object(
                    ObjectSpec(
                        "test_block",
                        0.05,
                        0.0,
                        engine.config.table_top_z + 0.04,
                        half_x=0.04,
                        half_y=0.04,
                        half_z=0.04,
                        mass_kg=0.35,
                    )
                )
            result["pick_and_place"] = engine.pick_and_place("test_block", (0.20, 0.05))
        if args.json:
            print(json.dumps(result, indent=2, default=str))
        else:
            status = result["status"]
            print("EdgeGrip Simulation V2")
            print("Robot:", status["robot"]["name"])
            print("Joints:", ", ".join(status["robot"]["joint_names"]))
            print("Active tool:", status["tool"]["tool_name"])
            print("Joint positions (rad):", status["joint_positions"])
            if "pick_and_place" in result:
                print("Pick and place:", result["pick_and_place"]["status"])
        if gui:
            print("GUI running. Close the PyBullet window to exit.")
            while engine.world.connected:
                engine.step(1)
        return 0
    finally:
        engine.close()


if __name__ == "__main__":
    raise SystemExit(main())

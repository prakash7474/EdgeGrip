"""Stable paths to simulation assets."""
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
ASSETS_DIR = PACKAGE_DIR / "assets"
GRIPPER_URDF = ASSETS_DIR / "edgegrip_parallel_gripper.urdf"
SCREWDRIVER_URDF = ASSETS_DIR / "screwdriver_proxy.urdf"

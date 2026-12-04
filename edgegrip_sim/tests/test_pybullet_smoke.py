import pytest

pybullet = pytest.importorskip("pybullet")

from edgegrip_sim.models import load_gripper, load_screwdriver
from edgegrip_sim.world import SimulationWorld


def test_world_loads_gripper_and_screwdriver_in_direct_mode():
    with SimulationWorld(gui=False) as world:
        screwdriver = load_screwdriver(world)
        gripper, joints = load_gripper(world)
        assert screwdriver >= 0
        assert gripper >= 0
        assert "left_finger_slide" in joints
        assert "right_finger_slide" in joints
        world.step(10)

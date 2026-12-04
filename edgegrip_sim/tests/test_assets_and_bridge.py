from pathlib import Path
import xml.etree.ElementTree as ET

from edgegrip_sim.paths import GRIPPER_URDF, SCREWDRIVER_URDF
from edgegrip_sim.perception_bridge import PlanarCalibration, detection_center_to_table


def test_urdf_assets_are_well_formed():
    assert GRIPPER_URDF.exists()
    assert SCREWDRIVER_URDF.exists()
    assert ET.parse(GRIPPER_URDF).getroot().tag == "robot"
    assert ET.parse(SCREWDRIVER_URDF).getroot().tag == "robot"


def test_planar_calibration_maps_image_point():
    calibration = PlanarCalibration(((0.001, 0, 0), (0, 0.001, 0), (0, 0, 1)))
    result = detection_center_to_table(
        {"box": {"x1": 100, "y1": 200, "x2": 300, "y2": 400}}, calibration,
    )
    assert result == (0.2, 0.3)


def test_planar_calibration_rejects_invalid_box():
    calibration = PlanarCalibration(((1, 0, 0), (0, 1, 0), (0, 0, 1)))
    try:
        detection_center_to_table(
            {"box": {"x1": 5, "y1": 5, "x2": 5, "y2": 10}}, calibration,
        )
    except ValueError as exc:
        assert "positive area" in str(exc)
    else:
        raise AssertionError("Invalid box should be rejected")

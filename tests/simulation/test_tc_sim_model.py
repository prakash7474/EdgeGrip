"""Simulation V2: robot model, kinematics, IK, limits and config.

These tests do not need PyBullet. They validate the six-axis arm URDF, both
gripper URDFs, forward kinematics, inverse kinematics, safety limits, the
static payload estimate and configuration error handling.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from edgegrip.simulation.config import (
    ARM_URDF,
    GRIPPER_URDFS,
    CameraConfig,
    GripperConfig,
    PhysicsConfig,
    SimulationConfig,
    SimulationConfigError,
    load_robot_spec,
)
from edgegrip.simulation.robot.dynamics import validate_payload, payload_supported
from edgegrip.simulation.robot.kinematics import (
    RobotKinematics,
    downward_orientation,
    quaternion_to_matrix,
    matrix_to_quaternion,
)
from edgegrip.simulation.robot.loader import (
    load_arm_model,
    load_gripper_model,
    parse_urdf,
)
from edgegrip.simulation.safety.limits import (
    check_velocity_step,
    enforce_joint_limits,
    limits_from_kinematics,
)
from edgegrip.simulation.safety.validation import (
    validate_gripper_opening,
    validate_joint_command,
    validate_joint_limits,
    validate_payload_mass,
)
from edgegrip.simulation.planning.ik import solve_topdown_tip, IK_NOT_CONVERGED, IK_UNREACHABLE


def _kinematics() -> RobotKinematics:
    config = SimulationConfig()
    return RobotKinematics(
        load_arm_model(),
        base_position=config.base_position,
        tool_length=config.tool_tip_offset_m,
    )


# ------------------------------------------------------------------ TC-SIM-01
def test_tc_sim_01_arm_urdf_matches_config_and_has_six_axes():
    model = load_arm_model()
    spec = load_robot_spec()
    assert Path(ARM_URDF).exists()
    assert len(model.revolute_joints) == 6
    assert model.joint_names == spec.joint_names
    assert len(model.chain) == 7  # six revolute joints plus the fixed flange
    assert len([j for j in model.chain if j.joint_type == "revolute"]) == 6
    for joint, (low, high) in zip(model.revolute_joints, spec.joint_limits_rad):
        assert joint.lower == pytest.approx(low, abs=1e-3)
        assert joint.upper == pytest.approx(high, abs=1e-3)
        assert joint.effort and joint.effort > 0
        assert joint.velocity and joint.velocity > 0
    for link in model.links.values():
        assert link.has_visual and link.has_collision
        assert link.inertial.mass > 0
        matrix = link.inertial.inertia_matrix
        assert matrix[0][0] > 0 and matrix[1][1] > 0 and matrix[2][2] > 0
    assert model.total_mass_kg > 0
    assert spec.payload_target_kg == 2.0
    assert spec.payload_validated is False


# ------------------------------------------------------------------ TC-SIM-02
def test_tc_sim_02_gripper_urdfs_are_valid_and_interchangeable():
    assert set(GRIPPER_URDFS) == {"parallel", "three_finger"}
    parallel = load_gripper_model("parallel")
    parallel_movable = [j for j in parallel.joints if j.joint_type in {"revolute", "prismatic"}]
    names = {j.name for j in parallel_movable}
    assert {"left_jaw_joint", "right_jaw_joint"} <= names
    assert all(j.lower is not None and j.upper is not None for j in parallel_movable)
    three = load_gripper_model("three_finger")
    finger_joints = [
        j for j in three.joints if j.joint_type in {"revolute", "prismatic"}
    ]
    assert len(finger_joints) == 3
    for joint in finger_joints:
        assert joint.lower is not None and joint.upper is not None
        assert joint.lower < joint.upper
    with pytest.raises(SimulationConfigError):
        load_gripper_model("unknown_gripper")


# ------------------------------------------------------------------ TC-SIM-03
def test_tc_sim_03_forward_kinematics_is_consistent_with_flange_and_tip():
    kinematics = _kinematics()
    home = (0.0, -0.40, 1.00, 0.0, 0.90, 0.0)
    result = kinematics.forward(home)
    assert result.flange.shape == (4, 4) and result.tip.shape == (4, 4)
    for key in ("J2_shoulder_origin", "J3_elbow_origin", "J4_wrist_roll_origin", "tool_flange"):
        assert key in result.frames
    flange_rotation = result.flange[:3, :3]
    assert np.allclose(flange_rotation @ flange_rotation.T, np.eye(3), atol=1e-8)
    assert np.linalg.det(flange_rotation) == pytest.approx(1.0, abs=1e-8)
    flange_position = result.flange[:3, 3]
    tip_position = result.tip[:3, 3]
    expected = flange_position + flange_rotation @ np.array(
        [kinematics.tool_length, 0.0, 0.0]
    )
    assert np.allclose(tip_position, expected, atol=1e-9)
    assert np.all(np.isfinite(kinematics.tip_position(home)))
    jacobian = kinematics.jacobian(home)
    assert jacobian.shape == (6, 6)
    assert np.all(np.isfinite(jacobian))
    assert kinematics.tip_position(kinematics.clamp_joints((9.0, -9.0, 0.0, 0.0, 0.0, 0.0))) is not None
    valid, problems = kinematics.validate_joints(home)
    assert valid and problems == []
    valid, problems = kinematics.validate_joints((0.0, -3.0, 0.0, 0.0, 0.0, 0.0))
    assert not valid and problems
    with pytest.raises(ValueError):
        kinematics.forward((0.0, 0.0, 0.0))
    quaternion = matrix_to_quaternion(flange_rotation)
    assert np.allclose(quaternion_to_matrix(quaternion), flange_rotation, atol=1e-8)


# ------------------------------------------------------------------ TC-SIM-04
def test_tc_sim_04_topdown_ik_reaches_workspace_and_rejects_unreachable():
    kinematics = _kinematics()
    for x, y, z in ((0.15, 0.0, 0.80), (0.05, -0.10, 0.80)):
        result = solve_topdown_tip(kinematics, x, y, z)
        assert result.ok, result.reason
        assert result.status == "ok"
        assert result.joints is not None and len(result.joints) == 6
        assert abs(result.pos_error) <= 2e-3
        assert result.rot_error <= 2e-2
        forward = kinematics.forward(result.joints)
        tip = forward.tip_position
        assert tip[0] == pytest.approx(x, abs=3e-3)
        assert tip[1] == pytest.approx(y, abs=3e-3)
        assert tip[2] == pytest.approx(z, abs=3e-3)
        # Tool approach axis points straight down for a top-down grasp.
        assert np.allclose(forward.flange[:3, 0], np.array([0.0, 0.0, -1.0]), atol=5e-2)
    assert np.allclose(downward_orientation(0.0)[:, 0], [0.0, 0.0, -1.0])
    far = solve_topdown_tip(kinematics, 2.0, 2.0, 1.5)
    assert not far.ok
    assert far.joints is None
    assert far.status in {IK_UNREACHABLE, IK_NOT_CONVERGED}
    assert far.reason


# ------------------------------------------------------------------ TC-SIM-05
def test_tc_sim_05_joint_and_velocity_limits_are_enforced():
    kinematics = _kinematics()
    limits = limits_from_kinematics(kinematics)
    assert len(limits.lower) == 6 and len(limits.upper) == 6
    home = (0.0, -0.4, 1.0, 0.0, 0.9, 0.0)
    assert enforce_joint_limits(home, limits) == home
    validate_joint_command(kinematics, home)
    with pytest.raises(ValueError):
        validate_joint_command(kinematics, (0.0, -3.0, 0.0, 0.0, 0.0, 0.0))
    valid, problems = validate_joint_limits(
        (math.pi * 2.0, 0.0, 0.0, 0.0, 0.0, 0.0), limits
    )
    assert not valid and problems
    with pytest.raises(ValueError):
        enforce_joint_limits((0.0, 0.0, 0.0), limits)
    jumps = check_velocity_step(home, (3.0, 0.0, 0.0, 0.0, 0.0, 0.0), limits, dt=0.01)
    assert jumps and "velocity" in jumps[0]
    assert check_velocity_step(home, home, limits, dt=0.01) == []
    ok, problems = validate_gripper_opening(0.05, 0.0, 0.085)
    assert ok and problems == []
    ok, problems = validate_gripper_opening(0.2, 0.0, 0.085)
    assert not ok and problems
    ok, problems = validate_payload_mass(2.0, target_kg=2.0)
    assert ok and problems == []
    ok, problems = validate_payload_mass(2.5, target_kg=2.0)
    assert not ok and problems
    assert not validate_payload_mass(0.0)[0]


# ------------------------------------------------------------------ TC-SIM-06
def test_tc_sim_06_payload_target_check_is_a_static_estimate_only():
    spec = load_robot_spec()
    payload = spec.to_dict()
    assert payload["payload_target_kg"] == 2.0
    assert payload["payload_validated"] is False
    assert "not been validated" in payload["payload_note"]
    checks = validate_payload(spec.payload_target_kg)
    assert len(checks) == 6
    assert [check.joint for check in checks] == list(spec.joint_names)
    for check in checks:
        assert check.estimated_torque_nm >= 0
        assert check.effort_limit_nm > 0
        assert "not a physical payload rating" in check.to_dict()["note"]
    assert payload_supported(spec.payload_target_kg) is True
    heavy = validate_payload(50.0)
    assert any(not check.within_limit for check in heavy)


# ------------------------------------------------------------------ TC-SIM-07
def test_tc_sim_07_config_defaults_and_urdf_error_handling(tmp_path):
    config = SimulationConfig()
    assert config.default_tool in GRIPPER_URDFS
    assert config.table_top_z > 0
    assert isinstance(config.physics, PhysicsConfig)
    assert isinstance(config.camera, CameraConfig)
    assert isinstance(config.grippers, GripperConfig)
    assert config.camera.width == 640 and config.camera.height == 480
    assert load_robot_spec() is load_robot_spec()
    bad_xml = tmp_path / "bad.urdf"
    bad_xml.write_text("<robot><link name='x'><inertial>", encoding="utf-8")
    with pytest.raises(SimulationConfigError):
        parse_urdf(bad_xml)
    with pytest.raises(SimulationConfigError):
        parse_urdf(tmp_path / "missing.urdf")
    no_inertial = tmp_path / "no_inertial.urdf"
    no_inertial.write_text(
        "<robot name='x'><link name='base'><visual/></link></robot>", encoding="utf-8"
    )
    with pytest.raises(SimulationConfigError):
        parse_urdf(no_inertial)

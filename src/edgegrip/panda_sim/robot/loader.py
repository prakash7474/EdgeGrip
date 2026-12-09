"""Load the Franka Panda URDF and discover its structure at runtime.

No joint index is guessed. Every name, index, limit, force and velocity is read
from ``getJointInfo`` and validated against the expected 7-DOF arm plus the
two-finger gripper. A mismatched asset raises rather than silently driving the
wrong joint.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..errors import RobotLoadError

EXPECTED_ARM_JOINTS = tuple(f"panda_joint{index}" for index in range(1, 8))
EXPECTED_FINGER_JOINTS = ("panda_finger_joint1", "panda_finger_joint2")
EXPECTED_EE_LINK = "panda_grasptarget"
EXPECTED_HAND_LINK = "panda_hand"
EXPECTED_FINGER_LINKS = ("panda_leftfinger", "panda_rightfinger")


@dataclass
class JointSpec:
    name: str
    index: int
    joint_type: int
    lower: float
    upper: float
    max_force: float
    max_velocity: float
    link_name: str
    axis: tuple[float, float, float]

    @property
    def is_prismatic(self) -> bool:
        return self.joint_type == 1

    @property
    def is_revolute(self) -> bool:
        return self.joint_type == 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "index": self.index,
            "type": "prismatic" if self.is_prismatic else "revolute" if self.is_revolute else "fixed",
            "lower": round(self.lower, 6),
            "upper": round(self.upper, 6),
            "max_force": round(self.max_force, 4),
            "max_velocity": round(self.max_velocity, 6),
            "link": self.link_name,
            "axis": [round(value, 4) for value in self.axis],
        }


@dataclass
class PandaRobotConfig:
    """Discovered Panda metadata, bound to one body id."""

    body_id: int
    base_position: tuple[float, float, float]
    base_orientation: tuple[float, float, float, float]
    joints: list[JointSpec] = field(default_factory=list)
    fixed_joints: dict[str, int] = field(default_factory=dict)
    link_indices: dict[str, int] = field(default_factory=dict)
    arm_joint_indices: list[int] = field(default_factory=list)
    finger_joint_indices: list[int] = field(default_factory=list)
    arm_link_indices: list[int] = field(default_factory=list)
    ee_link_index: int = -1
    hand_link_index: int = -1
    finger_link_indices: list[int] = field(default_factory=list)
    home_joints: tuple[float, ...] = ()

    @property
    def arm_joint_names(self) -> list[str]:
        return [self.joints[index].name for index in self.arm_joint_indices]

    @property
    def finger_joint_names(self) -> list[str]:
        return [self.joints[index].name for index in self.finger_joint_indices]

    @property
    def lower_limits(self) -> list[float]:
        return [self.joints[index].lower for index in self.arm_joint_indices]

    @property
    def upper_limits(self) -> list[float]:
        return [self.joints[index].upper for index in self.arm_joint_indices]

    @property
    def max_forces(self) -> list[float]:
        return [self.joints[index].max_force for index in self.arm_joint_indices]

    @property
    def max_velocities(self) -> list[float]:
        return [self.joints[index].max_velocity for index in self.arm_joint_indices]

    def joint(self, name: str) -> JointSpec:
        for spec in self.joints:
            if spec.name == name:
                return spec
        raise KeyError(name)

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": "Franka Emika Panda",
            "dof": len(self.arm_joint_indices),
            "body_id": self.body_id,
            "base_position": [round(value, 4) for value in self.base_position],
            "ee_link": EXPECTED_EE_LINK,
            "ee_link_index": self.ee_link_index,
            "arm_joints": [self.joints[index].to_dict() for index in self.arm_joint_indices],
            "finger_joints": [self.joints[index].to_dict() for index in self.finger_joint_indices],
            "fixed_joints": dict(self.fixed_joints),
            "links": dict(self.link_indices),
            "home_joints": list(self.home_joints),
            "validated": True,
        }


def load_panda(manager, config) -> PandaRobotConfig:
    """Load the Panda and validate the discovered structure."""

    p = manager.p
    cid = manager.client_id
    if p is None or not manager.connected:
        raise RobotLoadError("Simulation is not connected")
    try:
        body = p.loadURDF(
            config.robot_urdf,
            basePosition=list(config.base_position),
            useFixedBase=True,
            flags=p.URDF_USE_INERTIA_FROM_FILE,
            physicsClientId=cid,
        )
    except Exception as exc:
        raise RobotLoadError(f"Could not load {config.robot_urdf}: {exc}") from exc
    if body < 0:
        raise RobotLoadError(f"PyBullet refused to load {config.robot_urdf}")

    specs: dict[int, JointSpec] = {}
    fixed: dict[str, int] = {}
    links: dict[str, int] = {}
    for index in range(p.getNumJoints(body, physicsClientId=cid)):
        info = p.getJointInfo(body, index, physicsClientId=cid)
        name = info[1].decode("utf-8")
        joint_type = int(info[2])
        link_name = info[12].decode("utf-8")
        links[link_name] = index
        axis = tuple(float(value) for value in info[13])
        specs[index] = JointSpec(
            name=name,
            index=index,
            joint_type=joint_type,
            lower=float(info[8]),
            upper=float(info[9]),
            max_force=float(info[10]),
            max_velocity=float(info[11]),
            link_name=link_name,
            axis=axis,  # type: ignore[arg-type]
        )
        if joint_type == 4:  # p.URDF_FIXED
            fixed[name] = index
    # Keep a list indexed by PyBullet joint index, including fixed joints, so
    # ``joints[index]`` can never point at the wrong physical joint.
    joints = [specs[index] for index in range(len(specs))]
    by_name = {spec.name: spec for spec in joints if spec.joint_type != 4}
    missing = [name for name in EXPECTED_ARM_JOINTS if name not in by_name]
    missing += [name for name in EXPECTED_FINGER_JOINTS if name not in by_name]
    if missing:
        p.removeBody(body, physicsClientId=cid)
        raise RobotLoadError(
            "Panda URDF is missing required joints: " + ", ".join(missing)
        )
    wrong_type = [
        spec.name
        for spec in by_name.values()
        if spec.name in EXPECTED_ARM_JOINTS and not spec.is_revolute
    ]
    if wrong_type:
        p.removeBody(body, physicsClientId=cid)
        raise RobotLoadError(
            "Panda arm joints must be revolute: " + ", ".join(wrong_type)
        )
    wrong_fingers = [
        name for name in EXPECTED_FINGER_JOINTS if not by_name[name].is_prismatic
    ]
    if wrong_fingers:
        p.removeBody(body, physicsClientId=cid)
        raise RobotLoadError(
            "Panda finger joints must be prismatic: " + ", ".join(wrong_fingers)
        )

    ee_link = links.get(EXPECTED_EE_LINK)
    hand_link = links.get(EXPECTED_HAND_LINK)
    if ee_link is None or hand_link is None:
        p.removeBody(body, physicsClientId=cid)
        raise RobotLoadError(
            "Panda URDF is missing panda_grasptarget or panda_hand link"
        )
    finger_links = [links.get(name) for name in EXPECTED_FINGER_LINKS]
    if any(index is None for index in finger_links):
        p.removeBody(body, physicsClientId=cid)
        raise RobotLoadError("Panda URDF is missing a finger link")

    arm_indices = [by_name[name].index for name in EXPECTED_ARM_JOINTS]
    finger_indices = [by_name[name].index for name in EXPECTED_FINGER_JOINTS]
    # Links attached to the seven arm joints plus hand and fingers. Index 0 is
    # the base, which is bolted to the pedestal and excluded from checks.
    arm_links = [index for index in range(1, max(ee_link, max(finger_links)) + 1)]
    base_pos, base_orn = p.getBasePositionAndOrientation(body, physicsClientId=cid)

    robot = PandaRobotConfig(
        body_id=body,
        base_position=tuple(float(value) for value in base_pos),
        base_orientation=tuple(float(value) for value in base_orn),
        joints=joints,
        fixed_joints=fixed,
        link_indices=links,
        arm_joint_indices=arm_indices,
        finger_joint_indices=finger_indices,
        arm_link_indices=arm_links,
        ee_link_index=int(ee_link),
        hand_link_index=int(hand_link),
        finger_link_indices=[int(index) for index in finger_links],
        home_joints=tuple(config.home_joints),
    )
    _configure_dynamics(manager, robot)
    return robot


def _configure_dynamics(manager, robot: PandaRobotConfig) -> None:
    """Set finger friction and joint damping without changing the URDF contract."""

    p, cid = manager.p, manager.client_id
    for spec in (robot.joint(name) for name in EXPECTED_ARM_JOINTS + EXPECTED_FINGER_JOINTS):
        if spec.name in EXPECTED_FINGER_JOINTS:
            p.changeDynamics(
                robot.body_id,
                spec.index,
                lateralFriction=2.2,
                spinningFriction=0.05,
                restitution=0.0,
                jointDamping=0.5,
                physicsClientId=cid,
            )
        else:
            p.changeDynamics(
                robot.body_id,
                spec.index,
                lateralFriction=1.0,
                restitution=0.0,
                jointDamping=0.04,
                physicsClientId=cid,
            )

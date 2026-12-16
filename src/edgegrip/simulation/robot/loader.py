"""URDF model loader and validator for the six-axis EdgeGrip arm.

The parser is independent of PyBullet so URDF structure, joint axes, limits
and inertial parameters can be validated and tested without a physics engine.
"""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from ..config import ARM_URDF, GRIPPER_URDFS, SimulationConfigError, load_robot_spec


@dataclass(frozen=True)
class Vector3:
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0

    def __iter__(self):
        yield self.x
        yield self.y
        yield self.z

    def to_tuple(self) -> tuple[float, float, float]:
        return self.x, self.y, self.z


@dataclass(frozen=True)
class Inertial:
    mass: float
    origin: Vector3
    ixx: float
    ixy: float
    ixz: float
    iyy: float
    iyz: float
    izz: float

    @property
    def inertia_matrix(self) -> list[list[float]]:
        return [
            [self.ixx, self.ixy, self.ixz],
            [self.ixy, self.iyy, self.iyz],
            [self.ixz, self.iyz, self.izz],
        ]


@dataclass(frozen=True)
class LinkSpec:
    name: str
    inertial: Inertial
    has_visual: bool = False
    has_collision: bool = False


@dataclass(frozen=True)
class JointSpec:
    name: str
    joint_type: str
    parent: str
    child: str
    origin: Vector3
    rpy: tuple[float, float, float]
    axis: Vector3
    lower: float | None = None
    upper: float | None = None
    effort: float | None = None
    velocity: float | None = None
    damping: float = 0.0
    friction: float = 0.0


@dataclass
class RobotModel:
    name: str
    links: dict[str, LinkSpec]
    joints: list[JointSpec]
    chain: list[JointSpec] = field(default_factory=list)
    full_chain: list[JointSpec] = field(default_factory=list)

    @property
    def revolute_joints(self) -> list[JointSpec]:
        return [joint for joint in self.joints if joint.joint_type == "revolute"]

    @property
    def joint_names(self) -> tuple[str, ...]:
        return tuple(joint.name for joint in self.chain if joint.joint_type == "revolute")

    @property
    def lower_limits(self) -> tuple[float, ...]:
        return tuple(j.lower if j.lower is not None else -math.pi for j in self.chain if j.joint_type == "revolute")

    @property
    def upper_limits(self) -> tuple[float, ...]:
        return tuple(j.upper if j.upper is not None else math.pi for j in self.chain if j.joint_type == "revolute")

    @property
    def total_mass_kg(self) -> float:
        return sum(link.inertial.mass for link in self.links.values())


def _vector(element: ET.Element | None, default: str = "0 0 0") -> Vector3:
    raw = element.get("xyz", default) if element is not None else default
    x, y, z = (float(value) for value in raw.split())
    return Vector3(x, y, z)


def _origin_rpy(element: ET.Element | None) -> tuple[float, float, float]:
    if element is None:
        return 0.0, 0.0, 0.0
    raw = element.get("rpy", "0 0 0")
    roll, pitch, yaw = (float(value) for value in raw.split())
    return roll, pitch, yaw


def parse_urdf(path: Path) -> RobotModel:
    """Parse an URDF into plain dataclasses and validate basic structure."""

    path = Path(path)
    if not path.exists():
        raise SimulationConfigError(f"URDF not found: {path}")
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as exc:
        raise SimulationConfigError(f"invalid URDF XML {path.name}: {exc}") from exc

    links: dict[str, LinkSpec] = {}
    for link in root.findall("link"):
        name = link.get("name")
        if not name:
            raise SimulationConfigError("URDF link is missing a name")
        inertial_el = link.find("inertial")
        if inertial_el is None:
            raise SimulationConfigError(f"link {name} is missing an inertial block")
        mass_el = inertial_el.find("mass")
        inertia_el = inertial_el.find("inertia")
        if mass_el is None or inertia_el is None:
            raise SimulationConfigError(f"link {name} is missing mass or inertia")
        mass = float(mass_el.get("value", "0"))
        if mass <= 0:
            raise SimulationConfigError(f"link {name} has non-positive mass")
        inertia = Inertial(
            mass=mass,
            origin=_vector(inertial_el.find("origin")),
            ixx=float(inertia_el.get("ixx", "0")),
            ixy=float(inertia_el.get("ixy", "0")),
            ixz=float(inertia_el.get("ixz", "0")),
            iyy=float(inertia_el.get("iyy", "0")),
            iyz=float(inertia_el.get("iyz", "0")),
            izz=float(inertia_el.get("izz", "0")),
        )
        links[name] = LinkSpec(
            name=name,
            inertial=inertia,
            has_visual=link.find("visual") is not None,
            has_collision=link.find("collision") is not None,
        )

    joints: list[JointSpec] = []
    for joint_el in root.findall("joint"):
        jname = joint_el.get("name")
        jtype = joint_el.get("type")
        if not jname or not jtype:
            raise SimulationConfigError("URDF joint is missing a name or type")
        parent_el = joint_el.find("parent")
        child_el = joint_el.find("child")
        if parent_el is None or child_el is None:
            raise SimulationConfigError(f"joint {jname} is missing parent or child")
        parent = parent_el.get("link", "")
        child = child_el.get("link", "")
        if parent not in links or child not in links:
            raise SimulationConfigError(f"joint {jname} references an unknown link")
        origin_el = joint_el.find("origin")
        axis_el = joint_el.find("axis")
        axis_raw = axis_el.get("xyz", "1 0 0") if axis_el is not None else "1 0 0"
        ax, ay, az = (float(v) for v in axis_raw.split())
        norm = math.sqrt(ax * ax + ay * ay + az * az)
        if jtype == "revolute" and norm < 1e-9:
            raise SimulationConfigError(f"revolute joint {jname} has a zero axis")
        if norm > 1e-9:
            ax, ay, az = ax / norm, ay / norm, az / norm
        limit_el = joint_el.find("limit")
        dynamics_el = joint_el.find("dynamics")
        joint = JointSpec(
            name=jname,
            joint_type=jtype,
            parent=parent,
            child=child,
            origin=_vector(origin_el),
            rpy=_origin_rpy(origin_el),
            axis=Vector3(ax, ay, az),
            lower=float(limit_el.get("lower")) if limit_el is not None and limit_el.get("lower") is not None else None,
            upper=float(limit_el.get("upper")) if limit_el is not None and limit_el.get("upper") is not None else None,
            effort=float(limit_el.get("effort")) if limit_el is not None and limit_el.get("effort") is not None else None,
            velocity=float(limit_el.get("velocity")) if limit_el is not None and limit_el.get("velocity") is not None else None,
            damping=float(dynamics_el.get("damping", "0")) if dynamics_el is not None else 0.0,
            friction=float(dynamics_el.get("friction", "0")) if dynamics_el is not None else 0.0,
        )
        if jtype == "revolute" and (joint.lower is None or joint.upper is None or joint.lower >= joint.upper):
            raise SimulationConfigError(f"revolute joint {jname} has invalid limits")
        joints.append(joint)

    by_parent: dict[str, list[JointSpec]] = {}
    for joint in joints:
        by_parent.setdefault(joint.parent, []).append(joint)
    roots = set(links) - {joint.child for joint in joints}
    if len(roots) != 1:
        raise SimulationConfigError(f"URDF must have one root link, found {sorted(roots)}")
    chain: list[JointSpec] = []
    current = next(iter(roots))
    visited = {current}
    while current in by_parent:
        next_joints = by_parent[current]
        if len(next_joints) != 1:
            break  # branch point (e.g. a multi-finger gripper)
        joint = next_joints[0]
        chain.append(joint)
        current = joint.child
        if current in visited:
            raise SimulationConfigError("URDF contains a kinematic loop")
        visited.add(current)
    return RobotModel(
        name=root.get("name", path.stem),
        links=links,
        joints=joints,
        chain=chain,
        full_chain=chain,
    )


def load_arm_model(path: Path | None = None) -> RobotModel:
    """Load and validate the six-axis V2 arm against ``robot.json``."""

    model = parse_urdf(path or ARM_URDF)
    revolute = model.revolute_joints
    if len(revolute) != 6:
        raise SimulationConfigError(f"the V2 arm must have six revolute joints, found {len(revolute)}")
    spec = load_robot_spec()
    if tuple(j.name for j in revolute) != spec.joint_names:
        raise SimulationConfigError(
            f"URDF joints {[j.name for j in revolute]} do not match config {list(spec.joint_names)}"
        )
    for joint, (low, high) in zip(revolute, spec.joint_limits_rad):
        if joint.effort is None or joint.effort <= 0:
            raise SimulationConfigError(f"joint {joint.name} has no positive effort limit")
        if joint.velocity is None or joint.velocity <= 0:
            raise SimulationConfigError(f"joint {joint.name} has no positive velocity limit")
        if abs(joint.lower - low) > 1e-3 or abs(joint.upper - high) > 1e-3:
            raise SimulationConfigError(
                f"joint {joint.name} limits [{joint.lower}, {joint.upper}] do not match "
                f"robot.json [{low}, {high}]"
            )
    for link in model.links.values():
        if not link.has_visual or not link.has_collision:
            raise SimulationConfigError(f"link {link.name} needs visual and collision geometry")
    return model


def load_gripper_model(tool_name: str) -> RobotModel:
    if tool_name not in GRIPPER_URDFS:
        raise SimulationConfigError(f"unknown gripper {tool_name!r}")
    return parse_urdf(GRIPPER_URDFS[tool_name])

"""Static workcell geometry: ground, workbench, pedestal, guards and markers.

Static bodies are rebuilt on every reset so a reset is deterministic. The
workbench top is the reference plane for every object placement.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..config import PandaSimConfig


@dataclass
class Workcell:
    """IDs of the static bodies that make up the cell."""

    ground_id: int = -1
    table_id: int = -1
    pedestal_id: int = -1
    obstacle_ids: dict[str, int] = field(default_factory=dict)
    rail_id: int = -1

    def static_ids(self) -> list[int]:
        return [self.ground_id, self.table_id, self.pedestal_id, *self.obstacle_ids.values()]

    def to_dict(self) -> dict[str, object]:
        return {
            "table_top_z": None,
            "ground": self.ground_id,
            "table": self.table_id,
            "pedestal": self.pedestal_id,
            "obstacles": dict(self.obstacle_ids),
            "safety_rail": self.rail_id,
        }


def build_workcell(manager, config: PandaSimConfig) -> Workcell:
    """Create the static scene and return the body ids."""

    p = manager.p
    cid = manager.client_id
    assert p is not None
    cell = Workcell()
    cell.ground_id = p.loadURDF("plane.urdf", [0, 0, 0], physicsClientId=cid)

    # Machine pedestal under the robot base (ground to table height).
    px, py, pz = (
        config.pedestal_half_extents[0],
        config.pedestal_half_extents[1],
        config.pedestal_half_extents[2],
    )
    base_x, base_y, _ = config.base_position
    pedestal_collision = p.createCollisionShape(
        p.GEOM_BOX, halfExtents=[px, py, pz], physicsClientId=cid
    )
    pedestal_visual = p.createVisualShape(
        p.GEOM_BOX,
        halfExtents=[px, py, pz],
        rgbaColor=[0.22, 0.23, 0.26, 1.0],
        physicsClientId=cid,
    )
    cell.pedestal_id = p.createMultiBody(
        baseMass=0,
        baseCollisionShapeIndex=pedestal_collision,
        baseVisualShapeIndex=pedestal_visual,
        basePosition=[base_x, base_y, pz],
        physicsClientId=cid,
    )

    # Workbench.
    tx, ty, tz = config.table_half_extents
    table_collision = p.createCollisionShape(
        p.GEOM_BOX, halfExtents=[tx, ty, tz], physicsClientId=cid
    )
    table_visual = p.createVisualShape(
        p.GEOM_BOX,
        halfExtents=[tx, ty, tz],
        rgbaColor=[0.50, 0.36, 0.22, 1.0],
        physicsClientId=cid,
    )
    cell.table_id = p.createMultiBody(
        baseMass=0,
        baseCollisionShapeIndex=table_collision,
        baseVisualShapeIndex=table_visual,
        basePosition=list(config.table_center),
        physicsClientId=cid,
    )

    for name, center, half in config.obstacles:
        collision = p.createCollisionShape(
            p.GEOM_BOX, halfExtents=list(half), physicsClientId=cid
        )
        visual = p.createVisualShape(
            p.GEOM_BOX,
            halfExtents=list(half),
            rgbaColor=[0.25, 0.30, 0.36, 1.0],
            physicsClientId=cid,
        )
        body = p.createMultiBody(
            baseMass=0,
            baseCollisionShapeIndex=collision,
            baseVisualShapeIndex=visual,
            basePosition=list(center),
            physicsClientId=cid,
        )
        cell.obstacle_ids[name] = body

    # A thin red perimeter rail visualises the safety envelope. It is a
    # non-colliding marker so it never interferes with a valid grasp.
    rx, ry, rz = config.safety_rail_half_extents
    rail_visual = p.createVisualShape(
        p.GEOM_BOX,
        halfExtents=[rx, ry, rz],
        rgbaColor=[0.55, 0.60, 0.68, 0.45],
        physicsClientId=cid,
    )
    cell.rail_id = p.createMultiBody(
        baseMass=0,
        baseVisualShapeIndex=rail_visual,
        basePosition=[config.table_center[0], config.table_center[1], config.table_top_z],
        physicsClientId=cid,
    )

    if config.gui:
        p.resetDebugVisualizerCamera(
            cameraDistance=1.35,
            cameraYaw=52,
            cameraPitch=-32,
            cameraTargetPosition=[0.35, 0.0, 0.55],
            physicsClientId=cid,
        )
    return cell

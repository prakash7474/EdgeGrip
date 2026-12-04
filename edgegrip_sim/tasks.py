"""Repeatable screwdriver pick-and-lift demonstration."""
from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass
class PickResult:
    task_id: str
    object_name: str
    contact_left: bool
    contact_right: bool
    object_z_before_lift: float
    object_z_after_lift: float
    lift_delta: float
    success: bool
    note: str

    def to_dict(self) -> dict:
        return asdict(self)


def _finger_object_contact(world, gripper_id: int, object_id: int, link_index: int) -> bool:
    points = world.p.getContactPoints(
        bodyA=gripper_id, bodyB=object_id, linkIndexA=link_index,
        physicsClientId=world.client_id,
    )
    return len(points) > 0


def run_screwdriver_pick(world, gripper_id: int, joints: dict[str, int], object_id: int,
                         task_id: str = "sim-pick-001") -> PickResult:
    """Run open → position → close → contact-check → lift → verify.

    A pick is successful only when both fingers contact the object and its base
    rises by the configured minimum lift amount. No fixed constraint attaches
    the tool to the gripper; the physics solver must maintain the grasp.
    """
    from .controller import GripperController, VirtualXYZStage

    p, cid, cfg = world.p, world.client_id, world.config
    controller = GripperController(world, gripper_id, joints)
    stage = VirtualXYZStage(world, gripper_id)

    # The grasp point is the handle centre at the configured table location.
    grasp_x, grasp_y = cfg.initial_object_xy
    controller.open()
    stage.move_to(grasp_x, grasp_y, cfg.gripper_initial_z, cfg.approach_duration_steps)
    controller.close()
    world.step(60)

    left = _finger_object_contact(world, gripper_id, object_id, joints["left_finger_slide"])
    right = _finger_object_contact(world, gripper_id, object_id, joints["right_finger_slide"])
    before = float(p.getBasePositionAndOrientation(object_id, physicsClientId=cid)[0][2])

    if not (left and right):
        return PickResult(
            task_id, "screwdriver", left, right, before, before, 0.0, False,
            "Both finger contacts were not detected; lift was not attempted.",
        )

    stage.move_to(grasp_x, grasp_y, cfg.gripper_initial_z + cfg.lift_height,
                  cfg.lift_duration_steps)
    world.step(120)
    after = float(p.getBasePositionAndOrientation(object_id, physicsClientId=cid)[0][2])
    delta = after - before
    # Tolerance allows small settling while requiring a meaningful physical lift.
    success = delta >= cfg.lift_height * 0.45
    note = (
        "Object rose under simulated finger friction; inspect GUI and repeat with varied poses."
        if success else
        "Finger contact occurred but the object did not remain held through the lift."
    )
    return PickResult(task_id, "screwdriver", left, right, before, after, delta, success, note)

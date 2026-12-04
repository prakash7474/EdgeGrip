"""Load the prototype end-effector and a screwdriver physics proxy."""
from __future__ import annotations

from .paths import GRIPPER_URDF, SCREWDRIVER_URDF


def load_gripper(world, position=(0.0, 0.0, 0.25)) -> tuple[int, dict[str, int]]:
    p, cid = world.p, world.client_id
    body_id = p.loadURDF(
        str(GRIPPER_URDF), basePosition=list(position), useFixedBase=True,
        flags=p.URDF_USE_INERTIA_FROM_FILE, physicsClientId=cid,
    )
    joints: dict[str, int] = {}
    for joint_index in range(p.getNumJoints(body_id, physicsClientId=cid)):
        info = p.getJointInfo(body_id, joint_index, physicsClientId=cid)
        joint_name = info[1].decode("utf-8")
        joints[joint_name] = joint_index
    required = {"left_finger_slide", "right_finger_slide"}
    missing = required - joints.keys()
    if missing:
        raise RuntimeError(f"Gripper URDF is missing joints: {sorted(missing)}")
    for joint_index in joints.values():
        p.setJointMotorControl2(
            bodyUniqueId=body_id, jointIndex=joint_index,
            controlMode=p.POSITION_CONTROL, targetPosition=0.0,
            force=world.config.gripper_force, physicsClientId=cid,
        )
    p.changeDynamics(body_id, -1, lateralFriction=1.0, physicsClientId=cid)
    for link_index in joints.values():
        p.changeDynamics(
            body_id, link_index,
            lateralFriction=world.config.lateral_friction,
            spinningFriction=world.config.spinning_friction,
            rollingFriction=world.config.rolling_friction,
            restitution=0.0,
            physicsClientId=cid,
        )
    return body_id, joints


def load_screwdriver(world, position=None) -> int:
    p, cid = world.p, world.client_id
    cfg = world.config
    if position is None:
        position = [cfg.initial_object_xy[0], cfg.initial_object_xy[1], cfg.object_start_z]
    body_id = p.loadURDF(
        str(SCREWDRIVER_URDF), basePosition=list(position),
        baseOrientation=p.getQuaternionFromEuler([0, 0, 0]),
        useFixedBase=False, flags=p.URDF_USE_INERTIA_FROM_FILE,
        physicsClientId=cid,
    )
    p.changeDynamics(
        body_id, -1, lateralFriction=cfg.lateral_friction,
        spinningFriction=cfg.spinning_friction,
        rollingFriction=cfg.rolling_friction,
        restitution=0.0, physicsClientId=cid,
    )
    # Shaft is a fixed child link; tune its friction too.
    for link_index in range(p.getNumJoints(body_id, physicsClientId=cid)):
        p.changeDynamics(
            body_id, link_index, lateralFriction=cfg.lateral_friction,
            spinningFriction=cfg.spinning_friction,
            rollingFriction=cfg.rolling_friction,
            restitution=0.0, physicsClientId=cid,
        )
    return body_id

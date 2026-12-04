"""Forward and inverse kinematics for the configurable 4-DOF arm.

Model (all in metres/radians, base frame at ``ArmConfig.base_*``):

* ``base_yaw``          rotation about +Z
* ``shoulder_pitch``    upper arm angle measured from the horizontal plane
* ``elbow_pitch``       forearm angle relative to the upper arm
* ``wrist_pitch``       wrist angle relative to the forearm

The hand is a fixed extension of the wrist along the wrist axis. This is an
approximation of an industrial arm, not a calibrated model of the user's future
physical robot.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from ..config import ArmConfig

IK_OK = "ok"
IK_UNREACHABLE = "unreachable"
IK_JOINT_LIMIT = "joint_limit"


class KinematicsError(ValueError):
    """Raised for malformed joint vectors."""


@dataclass(frozen=True)
class IKResult:
    status: str
    joints: tuple[float, ...] | None
    reason: str = ""
    residual_m: float = 0.0
    solutions_tried: int = 0

    @property
    def ok(self) -> bool:
        return self.status == IK_OK and self.joints is not None


def _wrap(angle: float) -> float:
    return (angle + math.pi) % (2.0 * math.pi) - math.pi


@dataclass(frozen=True)
class ArmKinematics:
    config: ArmConfig

    # ----------------------------------------------------------------- limits
    def within_limits(self, joints: tuple[float, ...]) -> tuple[bool, list[str]]:
        if len(joints) != len(self.config.joint_limits):
            return False, ["joint vector length does not match the arm model"]
        problems: list[str] = []
        for name, value, (low, high) in zip(
            self.config.joint_names, joints, self.config.joint_limits
        ):
            if not low - 1e-9 <= value <= high + 1e-9:
                problems.append(
                    f"{name}={math.degrees(value):.1f} deg outside "
                    f"[{math.degrees(low):.1f}, {math.degrees(high):.1f}]"
                )
        return not problems, problems

    def clamp_to_limits(self, joints: tuple[float, ...]) -> tuple[float, ...]:
        return tuple(
            min(high, max(low, value))
            for value, (low, high) in zip(joints, self.config.joint_limits)
        )

    # -------------------------------------------------------------- forward
    def forward(self, joints: tuple[float, ...]) -> dict:
        if len(joints) != len(self.config.joint_names):
            raise KinematicsError("joint vector length does not match the arm model")
        cfg = self.config
        yaw, shoulder, elbow, wrist = joints
        r = cfg.upper_arm_m * math.cos(shoulder) + cfg.forearm_m * math.cos(shoulder + elbow)
        z_wrist = (
            cfg.base_z + cfg.shoulder_height
            + cfg.upper_arm_m * math.sin(shoulder)
            + cfg.forearm_m * math.sin(shoulder + elbow)
        )
        shoulder_offset = cfg.upper_arm_m * math.cos(shoulder)
        z_shoulder = cfg.base_z + cfg.shoulder_height
        z_elbow = z_shoulder + cfg.upper_arm_m * math.sin(shoulder)
        shoulder_xy = (
            cfg.base_x + cfg.upper_arm_m * math.cos(shoulder) * math.cos(yaw),
            cfg.base_y + cfg.upper_arm_m * math.cos(shoulder) * math.sin(yaw),
        )
        elbow_xy = (cfg.base_x + shoulder_offset * math.cos(yaw),
                    cfg.base_y + shoulder_offset * math.sin(yaw))
        wrist_xy = (cfg.base_x + r * math.cos(yaw), cfg.base_y + r * math.sin(yaw))
        hand_angle = shoulder + elbow + wrist
        radial_offset = cfg.wrist_to_tool_m * math.cos(hand_angle)
        tip_x = wrist_xy[0] + radial_offset * math.cos(yaw)
        tip_y = wrist_xy[1] + radial_offset * math.sin(yaw)
        tip_z = z_wrist + cfg.wrist_to_tool_m * math.sin(hand_angle)
        return {
            "joints": list(joints),
            "shoulder": {
                "x": cfg.base_x, "y": cfg.base_y, "z": z_shoulder,
            },
            "elbow": {"x": elbow_xy[0], "y": elbow_xy[1], "z": z_elbow},
            "wrist": {"x": wrist_xy[0], "y": wrist_xy[1], "z": z_wrist},
            "tool_tip": {"x": tip_x, "y": tip_y, "z": tip_z},
            "hand_pitch_rad": hand_angle,
        }

    def link_segments(self, joints: tuple[float, ...]) -> list[tuple[str, tuple[float, float, float], tuple[float, float, float]]]:
        """Straight link segments for collision sampling."""

        pose = self.forward(joints)
        base = (
            self.config.base_x, self.config.base_y, self.config.base_z + self.config.shoulder_height,
        )
        shoulder = (pose["shoulder"]["x"], pose["shoulder"]["y"], pose["shoulder"]["z"])
        elbow = (pose["elbow"]["x"], pose["elbow"]["y"], pose["elbow"]["z"])
        wrist = (pose["wrist"]["x"], pose["wrist"]["y"], pose["wrist"]["z"])
        tip = (pose["tool_tip"]["x"], pose["tool_tip"]["y"], pose["tool_tip"]["z"])
        return [
            ("upper_arm", shoulder, elbow),
            ("forearm", elbow, wrist),
            ("hand", wrist, tip),
            ("column", base, shoulder),
        ]

    def tip_position(self, joints: tuple[float, ...]) -> tuple[float, float, float]:
        tip = self.forward(joints)["tool_tip"]
        return tip["x"], tip["y"], tip["z"]

    # -------------------------------------------------------------- inverse
    def inverse(
        self,
        x: float,
        y: float,
        z: float,
        *,
        yaw: float | None = None,
    ) -> IKResult:
        """Solve a top-down (vertical hand) pose for the tool tip.

        ``yaw`` optionally constrains the base rotation (hand orientation about
        Z); when omitted the base points at the target.
        """

        cfg = self.config
        dx = x - cfg.base_x
        dy = y - cfg.base_y
        radial = math.hypot(dx, dy)
        resolved_yaw = _wrap(math.atan2(dy, dx) if yaw is None else yaw)
        # The hand points down at the grasp pose, so the wrist sits one tool
        # offset above the requested tool-tip height.
        z_wrist = z + cfg.wrist_to_tool_m
        d_r = radial
        d_z = z_wrist - (cfg.base_z + cfg.shoulder_height)
        distance = math.hypot(d_r, d_z)
        reach = cfg.upper_arm_m + cfg.forearm_m
        if distance > reach - 1e-6:
            return IKResult(
                IK_UNREACHABLE, None,
                f"target is {distance:.3f} m from the shoulder, beyond {reach:.3f} m reach",
            )
        if distance < abs(cfg.upper_arm_m - cfg.forearm_m) + 1e-6:
            return IKResult(
                IK_UNREACHABLE, None,
                "target is inside the arm's minimum folding radius",
            )

        cosine = (
            distance * distance - cfg.upper_arm_m ** 2 - cfg.forearm_m ** 2
        ) / (2.0 * cfg.upper_arm_m * cfg.forearm_m)
        cosine = max(-1.0, min(1.0, cosine))
        elbow_magnitude = math.acos(cosine)
        base_angle = math.atan2(d_z, d_r)

        attempts: list[tuple[float, ...]] = []
        for elbow in (elbow_magnitude, -elbow_magnitude):
            shoulder = base_angle - math.atan2(
                cfg.forearm_m * math.sin(elbow),
                cfg.upper_arm_m + cfg.forearm_m * math.cos(elbow),
            )
            wrist = -math.pi / 2.0 - shoulder - elbow
            attempts.append(
                (_wrap(resolved_yaw), _wrap(shoulder), _wrap(elbow), _wrap(wrist))
            )

        best: tuple[float, ...] | None = None
        reasons: list[str] = []
        for joints in attempts:
            allowed, problems = self.within_limits(joints)
            if allowed and best is None:
                best = joints
            elif not allowed:
                reasons.extend(problems)

        if best is None:
            return IKResult(
                IK_JOINT_LIMIT, None,
                "; ".join(reasons) or "no solution inside the joint limits",
                solutions_tried=len(attempts),
            )

        tip = self.tip_position(best)
        residual = math.dist(tip, (x, y, z))
        return IKResult(IK_OK, best, "", residual, len(attempts))

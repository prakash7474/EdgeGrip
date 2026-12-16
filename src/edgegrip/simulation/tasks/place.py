"""Place task planning helpers."""

from __future__ import annotations

from dataclasses import dataclass

from ..planning.motion_planner import CartesianPlanner, MotionPlan


@dataclass(frozen=True)
class PlacePose:
    x: float
    y: float
    z: float
    yaw: float = 0.0
    approach_height_m: float = 0.10
    retreat_height_m: float = 0.10

    def waypoints(self) -> list[dict]:
        return [
            {"x": self.x, "y": self.y, "z": self.z + self.approach_height_m, "yaw": self.yaw},
            {"x": self.x, "y": self.y, "z": self.z, "yaw": self.yaw},
            {"x": self.x, "y": self.y, "z": self.z + self.retreat_height_m, "yaw": self.yaw},
        ]


def plan_place(
    planner: CartesianPlanner,
    current_joints,
    pose: PlacePose,
    *,
    use_rrt: bool = True,
) -> MotionPlan:
    """Plan approach, place and retreat Cartesian waypoints."""

    return planner.plan_waypoints(
        current_joints, pose.waypoints(), use_rrt=use_rrt
    )

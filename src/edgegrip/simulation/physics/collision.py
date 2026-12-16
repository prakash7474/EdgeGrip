"""Collision helpers shared by physics and planning."""

from __future__ import annotations

import math

from ..planning.collision_checker import CollisionChecker, CollisionReport, ObstacleBox


def point_to_box_distance(point, box: ObstacleBox) -> float:
    return box.distance(point)


def box_bodies_in_contact(world, body_a: int, bodies) -> list[int]:
    """Return the subset of bodies that currently contact ``body_a``."""

    if not world.connected:
        return []
    found: list[int] = []
    for body in bodies:
        if world.contact_points(body_a, int(body)):
            found.append(int(body))
    return found


def check_pybullet_penetrations(world, body_id: int, bodies, *, threshold: float = -0.001) -> list[str]:
    """Report contact points with penetration deeper than ``threshold``."""

    problems: list[str] = []
    if not world.connected:
        return problems
    for body in bodies:
        for point in world.contact_points(body_id, int(body)):
            distance = float(point[8])
            if distance < threshold:
                problems.append(
                    f"penetration {distance:.4f} m between body {body_id} and {body}"
                )
    return problems


__all__ = [
    "CollisionChecker",
    "CollisionReport",
    "ObstacleBox",
    "point_to_box_distance",
    "box_bodies_in_contact",
    "check_pybullet_penetrations",
    "math",
]

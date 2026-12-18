"""Contact detection helpers built on PyBullet contact points."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ContactEvent:
    body_a: int
    body_b: int
    link_a: int | None
    link_b: int | None
    distance: float
    normal_force: float


def contact_events(world, body_a: int, body_b: int | None = None, *, link_a: int | None = None) -> list[ContactEvent]:
    events: list[ContactEvent] = []
    for point in world.contact_points(body_a, body_b, link_a=link_a):
        events.append(
            ContactEvent(
                body_a=int(point[1]),
                body_b=int(point[2]),
                link_a=int(point[3]),
                link_b=int(point[4]),
                distance=float(point[8]),
                normal_force=float(point[9]),
            )
        )
    return events


def finger_contact_count(world, gripper_body: int, target_bodies, *, finger_links=None) -> int:
    if not world.connected or gripper_body < 0:
        return 0
    links = list(finger_links) if finger_links is not None else [None]
    count = 0
    for link in links:
        for target in target_bodies:
            points = world.contact_points(
                gripper_body, int(target), link_a=link
            )
            if points:
                count += len(points)
    return count


def any_contacts(world, body_a: int, body_b: int | None = None) -> bool:
    return bool(world.contact_points(body_a, body_b))

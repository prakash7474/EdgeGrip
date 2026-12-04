"""Simulation backend boundary.

The Robot Lab never talks to physical hardware. Everything below is a
simulation: either the optional PyBullet backend or the deterministic mock
backend used for offline tests and the demo dashboard.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable


class BackendUnavailable(RuntimeError):
    """Raised when the requested simulation backend cannot start."""


@runtime_checkable
class SimulationBackend(Protocol):
    name: str
    physics: bool
    ground_truth: bool

    def connect(self) -> None: ...
    def close(self) -> None: ...
    def reset(self) -> None: ...
    def get_joint_positions(self) -> tuple[float, ...]: ...
    def command_joints(self, joints: tuple[float, ...]) -> None: ...
    def command_fingers(self, opening_m: float) -> None: ...
    def step(self, steps: int = 1) -> None: ...
    def finger_contacts(self) -> int: ...
    def object_height_near(self, x: float, y: float, tolerance_m: float = 0.06) -> float | None: ...
    def render_frame(self): ...
    def scene(self) -> dict: ...
    def status(self) -> dict: ...


def pybullet_available() -> tuple[bool, str]:
    """Return whether PyBullet can be imported, with a human-readable reason."""

    try:
        import pybullet  # noqa: F401
    except Exception as exc:  # DLL policy blocks surface as ImportError/OSError
        return False, f"pybullet is not importable: {exc}"
    return True, ""

"""Simulation backend boundary.

The Robot Lab never talks to physical hardware. Everything below is a
simulation: either the optional PyBullet backend or the deterministic mock
backend used for offline tests and the demo dashboard.
"""

from __future__ import annotations

from edgegrip.core.interfaces import SimulationBackend

__all__ = ["BackendUnavailable", "SimulationBackend", "pybullet_available"]


class BackendUnavailable(RuntimeError):
    """Raised when the requested simulation backend cannot start."""


def pybullet_available() -> tuple[bool, str]:
    """Return whether PyBullet can be imported, with a human-readable reason."""

    try:
        import pybullet  # noqa: F401
    except Exception as exc:  # DLL policy blocks surface as ImportError/OSError
        return False, f"pybullet is not importable: {exc}"
    return True, ""

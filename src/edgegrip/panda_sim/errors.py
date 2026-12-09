"""Exception hierarchy for the Panda simulation subsystem."""

from __future__ import annotations


class PandaSimError(RuntimeError):
    """Base class for every simulation error reported to the API."""


class SimulationUnavailable(PandaSimError):
    """PyBullet is missing, blocked by policy, or could not connect."""


class RobotLoadError(PandaSimError):
    """The Panda URDF does not expose the expected joints or links."""


class SafetyViolation(PandaSimError):
    """A command was rejected by the safety controller."""

    def __init__(self, reason: str, *, code: str = "SAFETY_VIOLATION") -> None:
        super().__init__(reason)
        self.reason = reason
        self.code = code


class IKFailure(PandaSimError):
    """Inverse kinematics produced no usable solution."""


class PerceptionUnavailable(PandaSimError):
    """No perception backend could analyse the captured frame."""


class TaskConflict(PandaSimError):
    """A task operation conflicts with the current task state."""

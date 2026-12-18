"""Structural interfaces shared by EdgeGrip packages.

These protocols describe seams between layers without importing concrete
implementations. Implementations remain where they are during migration and
must satisfy these contracts structurally.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class Repository(Protocol):
    """Minimal key/value repository contract for persistent records."""

    def get(self, key: str) -> Any | None: ...

    def list(self) -> list[Any]: ...

    def save(self, key: str, value: Any) -> None: ...

    def delete(self, key: str) -> bool: ...


@runtime_checkable
class MessagePublisher(Protocol):
    """Publishes serialized or domain messages to a transport."""

    def publish(self, message: Any) -> None: ...


@runtime_checkable
class ObjectStorage(Protocol):
    """Binary object storage contract used for artifacts and frames."""

    def put(self, key: str, data: bytes) -> None: ...

    def get(self, key: str) -> bytes: ...

    def exists(self, key: str) -> bool: ...

    def delete(self, key: str) -> bool: ...


@runtime_checkable
class ProviderAdapter(Protocol):
    """Inference provider contract used by routing and provider managers."""

    name: str
    endpoint: str

    def health(self) -> bool: ...

    def predict(self, jpeg_bytes: bytes, task_context: Any = None) -> Any: ...


@runtime_checkable
class PerceptionDetector(Protocol):
    """Detector contract for perception adapters and vision backends."""

    def detect(self, image: Any, prompts: Any = None, **kwargs: Any) -> Any: ...


@runtime_checkable
class SimulationBackend(Protocol):
    """Simulation backend contract shared by Robot Lab and backends."""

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
    def render_frame(self) -> Any: ...
    def scene(self) -> dict: ...
    def status(self) -> dict: ...


__all__ = [
    "MessagePublisher",
    "ObjectStorage",
    "PerceptionDetector",
    "ProviderAdapter",
    "Repository",
    "SimulationBackend",
]

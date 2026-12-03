"""Phase 8 model registry: pinned manifests and safe artifact loading.

Exports are resolved lazily so ``python -m edgegrip.models.registry`` does not import the
module twice (which would emit a runpy warning).
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "LoadedModel",
    "ModelManifest",
    "ModelNotFoundError",
    "ModelRegistry",
    "ModelRegistryError",
    "ModelStore",
    "ModelVerificationError",
    "PinnedVersionPolicy",
    "UnsafeModelFormat",
    "build_health_app",
    "file_sha256",
    "verify_sha256",
]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from edgegrip.models import registry

        return getattr(registry, name)
    raise AttributeError(f"module 'models' has no attribute {name!r}")

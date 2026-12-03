"""Pinned model manifests, safe artifact loading and rollback.

A server never loads a model from an arbitrary path.  It reads a manifest that
names a **pinned** ``(model_id, version)`` pair, copies that artifact into its
local store, and verifies the SHA-256 before the artifact is used.  Only
``safetensors`` is accepted: pickle-based formats (``.pkl``, ``.joblib``,
``.pt``, ``.bin``, ...) are refused before any byte is copied, because loading
them executes arbitrary code.

Manifest format (JSON)::

    {
      "version": 1,
      "pins": {"gripper-classifier": "2.1.0"},
      "models": [
        {
          "model_id": "gripper-classifier",
          "version": "2.1.0",
          "sha256": "…64 hex characters…",
          "task": "classification",
          "labels": ["part", "bin", "unknown"],
          "input_size": 224,
          "threshold": 0.6,
          "format": "safetensors",
          "file": "gripper-classifier-2.1.0.safetensors"
        }
      ],
      "history": {"gripper-classifier": ["2.0.0"]}
    }

``history`` is optional and drives the ``rollback`` command.  A server reports
``model_id`` and ``version`` on ``/health`` through :func:`build_health_app` or
:meth:`LoadedModel.health`.

Command line::

    python -m edgegrip.models.registry status
    python -m edgegrip.models.registry pin --model-id M --version V
    python -m edgegrip.models.registry rollback --model-id M [--to-version V]
    python -m edgegrip.models.registry verify --model-id M
    python -m edgegrip.models.registry pull --model-id M --dest local_models
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_MANIFEST_PATH = PROJECT_ROOT / "models" / "manifest.json"
MANIFEST_ENV = "MODEL_REGISTRY_PATH"

SAFE_FORMATS = ("safetensors",)
SAFE_SUFFIXES = (".safetensors",)
# Never open these. The check is by suffix *and* by declared format, so a
# mislabeled pickle is still refused.
UNSAFE_SUFFIXES = (
    ".pkl",
    ".pickle",
    ".joblib",
    ".pt",
    ".pth",
    ".bin",
    ".ckpt",
    ".h5",
    ".hdf5",
    ".pb",
    ".onnx",
    ".msgpack",
    ".dill",
)
_SHA256_LENGTH = 64


class ModelRegistryError(ValueError):
    """The manifest is invalid or inconsistent."""


class ModelNotFoundError(ModelRegistryError):
    """No model matches the requested id/version, or the artifact is missing."""


class ModelVerificationError(ModelRegistryError):
    """The artifact bytes do not match the pinned SHA-256."""


class UnsafeModelFormat(ModelRegistryError):
    """The artifact is not a safetensors file."""


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def file_sha256(path: str | Path, *, chunk_size: int = 1024 * 1024) -> str:
    """Return the lowercase hex SHA-256 of a file."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            block = handle.read(chunk_size)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def verify_sha256(path: str | Path, expected: str) -> str:
    """Verify ``path`` against ``expected`` and return the actual digest.

    Raises :class:`ModelVerificationError` on a mismatch. A truncated or
    wrong-looking digest in the manifest is a manifest error, not a match.
    """
    expected = str(expected or "").strip().lower()
    if len(expected) != _SHA256_LENGTH or any(
        char not in "0123456789abcdef" for char in expected
    ):
        raise ModelRegistryError(
            "sha256 must be 64 lowercase hexadecimal characters"
        )
    actual = file_sha256(path)
    if actual != expected:
        raise ModelVerificationError(
            f"sha256 mismatch for {Path(path).name}: "
            f"expected {expected[:12]}…, got {actual[:12]}…"
        )
    return actual


def _checked_text(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ModelRegistryError(f"{path}: must be a non-empty string")
    return value.strip()


def _checked_sha256(value: Any, path: str) -> str:
    text = _checked_text(value, path).lower()
    if len(text) != _SHA256_LENGTH or any(
        char not in "0123456789abcdef" for char in text
    ):
        raise ModelRegistryError(f"{path}: must be 64 hexadecimal characters")
    return text


def _checked_input_size(value: Any, path: str) -> int | tuple[int, ...]:
    if isinstance(value, bool):
        raise ModelRegistryError(f"{path}: must be a positive integer or a list of them")
    if isinstance(value, int):
        if value <= 0:
            raise ModelRegistryError(f"{path}: must be greater than zero")
        return value
    if isinstance(value, (list, tuple)) and value:
        sizes = []
        for index, item in enumerate(value):
            if isinstance(item, bool) or not isinstance(item, int) or item <= 0:
                raise ModelRegistryError(
                    f"{path}[{index}]: must be a positive integer"
                )
            sizes.append(item)
        return tuple(sizes)
    raise ModelRegistryError(f"{path}: must be a positive integer or a list of them")


def _checked_labels(value: Any, path: str) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)) or not value:
        raise ModelRegistryError(f"{path}: must be a non-empty list of label names")
    labels: list[str] = []
    for index, item in enumerate(value):
        label = _checked_text(item, f"{path}[{index}]")
        if label in labels:
            raise ModelRegistryError(f"{path}: duplicate label {label!r}")
        labels.append(label)
    return tuple(labels)


def _checked_threshold(value: Any, path: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ModelRegistryError(f"{path}: must be a number between 0 and 1")
    number = float(value)
    if not 0.0 <= number <= 1.0:
        raise ModelRegistryError(f"{path}: must be between 0 and 1")
    return number


def _checked_filename(value: Any, path: str) -> str:
    text = _checked_text(value, path)
    # A manifest may name a file, never a path. Traversal would let a corrupt
    # manifest escape the artifact directory.
    if Path(text).name != text or text in {".", ".."}:
        raise ModelRegistryError(f"{path}: must be a bare file name")
    return text


def _refuse_unsafe(path_label: str, filename: str, declared_format: str | None) -> None:
    suffix = Path(filename).suffix.lower()
    fmt = str(declared_format or "").strip().lower()
    if suffix in UNSAFE_SUFFIXES or fmt in {item.lstrip(".") for item in UNSAFE_SUFFIXES}:
        raise UnsafeModelFormat(
            f"{path_label}: {filename!r} is a pickle/unsafe format; "
            "only safetensors artifacts are accepted"
        )
    if suffix not in SAFE_SUFFIXES:
        raise UnsafeModelFormat(
            f"{path_label}: only .safetensors artifacts are accepted, "
            f"got {filename!r}"
        )
    if fmt and fmt not in SAFE_FORMATS:
        raise UnsafeModelFormat(
            f"{path_label}: format must be one of {', '.join(SAFE_FORMATS)}; "
            f"got {fmt!r}"
        )


@dataclass(frozen=True)
class ModelManifest:
    """One immutable model version described by the manifest."""

    model_id: str
    version: str
    sha256: str
    task: str
    labels: tuple[str, ...]
    input_size: int | tuple[int, ...]
    threshold: float
    format: str = "safetensors"
    file: str = ""
    created_at: str = ""

    def __post_init__(self) -> None:
        if not str(self.model_id).strip():
            raise ModelRegistryError("model_id: required")
        if not str(self.version).strip():
            raise ModelRegistryError("version: required")
        _checked_sha256(self.sha256, "sha256")
        _checked_text(self.task, "task")
        _checked_labels(self.labels, "labels")
        _checked_input_size(self.input_size, "input_size")
        _checked_threshold(self.threshold, "threshold")
        filename = self.file or f"{self.model_id}-{self.version}.safetensors"
        _refuse_unsafe(f"model {self.model_id}@{self.version}", filename, self.format)

    @property
    def filename(self) -> str:
        return self.file or f"{self.model_id}-{self.version}.safetensors"

    @property
    def input_pixels(self) -> int | None:
        """Flattened input size when the manifest describes a square input."""
        if isinstance(self.input_size, int):
            return self.input_size * self.input_size
        product = 1
        for item in self.input_size:
            product *= int(item)
        return product

    def public(self) -> dict[str, Any]:
        return {
            "model_id": self.model_id,
            "version": self.version,
            "sha256": self.sha256,
            "task": self.task,
            "labels": list(self.labels),
            "input_size": (
                self.input_size
                if isinstance(self.input_size, int)
                else list(self.input_size)
            ),
            "threshold": self.threshold,
            "format": self.format,
            "file": self.filename,
            "created_at": self.created_at,
        }

    @classmethod
    def from_mapping(cls, raw: Any, *, index: int | None = None) -> "ModelManifest":
        where = f"models[{index}]" if index is not None else "model"
        if not isinstance(raw, Mapping):
            raise ModelRegistryError(f"{where}: must be an object")
        allowed = {
            "model_id", "version", "sha256", "task", "labels", "input_size",
            "threshold", "format", "file", "created_at",
        }
        unknown = {str(key) for key in raw} - allowed
        if unknown:
            raise ModelRegistryError(
                f"{where}: unknown field(s): {', '.join(sorted(unknown))}"
            )
        declared_format = str(raw.get("format") or "safetensors").strip().lower()
        filename = str(raw.get("file") or "").strip()
        if filename:
            filename = _checked_filename(filename, f"{where}.file")
        _refuse_unsafe(where, filename or "artifact.safetensors", declared_format)
        return cls(
            model_id=_checked_text(raw.get("model_id"), f"{where}.model_id"),
            version=_checked_text(raw.get("version"), f"{where}.version"),
            sha256=_checked_sha256(raw.get("sha256"), f"{where}.sha256"),
            task=_checked_text(raw.get("task"), f"{where}.task"),
            labels=_checked_labels(raw.get("labels"), f"{where}.labels"),
            input_size=_checked_input_size(raw.get("input_size"), f"{where}.input_size"),
            threshold=_checked_threshold(raw.get("threshold"), f"{where}.threshold"),
            format=declared_format,
            file=filename,
            created_at=str(raw.get("created_at") or "").strip(),
        )


class ModelRegistry:
    """The manifest plus the currently pinned version of each model."""

    def __init__(self, models: Iterable[ModelManifest] | None = None, *,
                 pins: Mapping[str, str] | None = None,
                 history: Mapping[str, Iterable[str]] | None = None,
                 path: str | Path | None = None):
        self.models: list[ModelManifest] = list(models or [])
        self.pins: dict[str, str] = dict(pins or {})
        self.history: dict[str, list[str]] = {
            str(key): [str(item) for item in values]
            for key, values in (history or {}).items()
        }
        self.path = Path(path) if path is not None else None

    # ------------------------------------------------------------------ lookup
    @property
    def model_ids(self) -> list[str]:
        seen: list[str] = []
        for model in self.models:
            if model.model_id not in seen:
                seen.append(model.model_id)
        return seen

    def versions(self, model_id: str) -> list[str]:
        return [model.version for model in self.models if model.model_id == model_id]

    def resolve(self, model_id: str, version: str | None = None) -> ModelManifest:
        """Return exactly one manifest, never a silent "latest".

        With no ``version`` the pinned version is required. This is what makes
        a server pull a pinned artifact rather than whatever is newest.
        """
        if version is None:
            version = self.pins.get(model_id)
            if not version:
                raise ModelNotFoundError(f"model {model_id!r} has no pinned version")
        matches = [
            model for model in self.models
            if model.model_id == model_id and model.version == str(version)
        ]
        if not matches:
            raise ModelNotFoundError(
                f"model {model_id!r} version {version!r} is not in the manifest"
            )
        return matches[0]

    def pinned(self, model_id: str) -> ModelManifest | None:
        version = self.pins.get(model_id)
        if not version:
            return None
        try:
            return self.resolve(model_id, version)
        except ModelNotFoundError:
            return None

    def pinned_pairs(self) -> dict[str, str]:
        return dict(self.pins)

    # ------------------------------------------------------------------ writes
    def _check_model_exists(self, model_id: str, version: str) -> None:
        if not any(
            model.model_id == model_id and model.version == version
            for model in self.models
        ):
            raise ModelNotFoundError(
                f"cannot pin {model_id!r}: version {version!r} is not in the manifest"
            )

    def pin(self, model_id: str, version: str, *, record_history: bool = True) -> str:
        """Pin ``model_id`` to ``version`` and return the previous pin."""
        self._check_model_exists(model_id, version)
        previous = self.pins.get(model_id)
        if previous == version:
            return previous or ""
        if previous and record_history:
            stack = self.history.setdefault(model_id, [])
            if not stack or stack[-1] != previous:
                stack.append(previous)
        self.pins[model_id] = version
        return previous or ""

    def rollback(self, model_id: str, to_version: str | None = None) -> str:
        """Move the pin back to ``to_version`` or the previous recorded pin."""
        if model_id not in self.pins and to_version is None:
            raise ModelNotFoundError(f"model {model_id!r} has no pinned version")
        if to_version is None:
            stack = self.history.get(model_id) or []
            if not stack:
                raise ModelNotFoundError(
                    f"model {model_id!r} has no previous version to roll back to"
                )
            to_version = stack[-1]
        self._check_model_exists(model_id, to_version)
        current = self.pins.get(model_id)
        self.pins[model_id] = to_version
        stack = self.history.setdefault(model_id, [])
        if stack and stack[-1] == to_version:
            stack.pop()
        if current and current != to_version and (not stack or stack[-1] != current):
            stack.append(current)
        return current or ""

    def add(self, model: ModelManifest) -> None:
        if any(
            existing.model_id == model.model_id
            and existing.version == model.version
            for existing in self.models
        ):
            raise ModelRegistryError(
                f"duplicate manifest entry {model.model_id}@{model.version}"
            )
        self.models.append(model)

    def to_mapping(self) -> dict[str, Any]:
        return {
            "version": 1,
            "pins": dict(sorted(self.pins.items())),
            "models": [
                model.public() for model in self.models
            ],
            "history": {
                key: list(values) for key, values in sorted(self.history.items())
                if values
            },
        }

    def save(self, path: str | Path | None = None) -> Path:
        target = Path(path or self.path or DEFAULT_MANIFEST_PATH)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(target.suffix + ".tmp")
        temporary.write_text(
            json.dumps(self.to_mapping(), indent=2, sort_keys=False) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, target)
        self.path = target
        return target

    # ------------------------------------------------------------------- load
    @classmethod
    def from_mapping(cls, data: Any, *, path: str | Path | None = None) -> "ModelRegistry":
        if not isinstance(data, Mapping):
            raise ModelRegistryError("model manifest must contain an object")
        unknown = {str(key) for key in data} - {"version", "pins", "models", "history"}
        if unknown:
            raise ModelRegistryError(
                f"manifest: unknown top-level field(s): {', '.join(sorted(unknown))}"
            )
        if int(data.get("version", 1) or 1) != 1:
            raise ModelRegistryError("manifest: unsupported version")
        raw_models = data.get("models") or []
        if not isinstance(raw_models, list):
            raise ModelRegistryError("manifest: models must be a list")
        models = [
            ModelManifest.from_mapping(raw, index=index)
            for index, raw in enumerate(raw_models)
        ]
        registry = cls(models, path=path)
        for model in models:
            if registry.versions(model.model_id).count(model.version) > 1:
                raise ModelRegistryError(
                    f"duplicate manifest entry {model.model_id}@{model.version}"
                )

        raw_pins = data.get("pins") or {}
        if not isinstance(raw_pins, Mapping):
            raise ModelRegistryError("manifest: pins must be an object")
        for model_id, version in raw_pins.items():
            registry.pin(str(model_id), str(version), record_history=False)

        raw_history = data.get("history") or {}
        if not isinstance(raw_history, Mapping):
            raise ModelRegistryError("manifest: history must be an object")
        for model_id, values in raw_history.items():
            if not isinstance(values, (list, tuple)):
                raise ModelRegistryError(
                    f"manifest.history[{model_id}]: must be a list of versions"
                )
            registry.history[str(model_id)] = [str(item) for item in values]
        return registry

    @classmethod
    def load(cls, path: str | Path | None = None) -> "ModelRegistry":
        """Load the manifest at ``path``, else ``MODEL_REGISTRY_PATH``."""
        resolved = Path(
            path
            or os.getenv(MANIFEST_ENV, "").strip()
            or DEFAULT_MANIFEST_PATH
        )
        if not resolved.is_file():
            raise ModelNotFoundError(f"model manifest not found: {resolved}")
        try:
            data = json.loads(resolved.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ModelRegistryError(
                f"could not read model manifest {resolved}: {exc.__class__.__name__}"
            ) from exc
        return cls.from_mapping(data, path=resolved)

    # -------------------------------------------------------------- verification
    def artifact_path(self, model: ModelManifest, source_dir: str | Path) -> Path:
        return Path(source_dir) / model.filename

    def verify(self, model_id: str, source_dir: str | Path,
               version: str | None = None) -> ModelManifest:
        model = self.resolve(model_id, version)
        artifact = self.artifact_path(model, source_dir)
        if not artifact.is_file():
            raise ModelNotFoundError(f"artifact not found: {artifact}")
        verify_sha256(artifact, model.sha256)
        return model


@dataclass
class LoadedModel:
    """A verified artifact in the local store, ready for a server to use."""

    manifest: ModelManifest
    path: Path
    sha256: str
    verified_at: str = field(default_factory=_now_iso)

    @property
    def model_id(self) -> str:
        return self.manifest.model_id

    @property
    def version(self) -> str:
        return self.manifest.version

    @property
    def task(self) -> str:
        return self.manifest.task

    @property
    def labels(self) -> tuple[str, ...]:
        return self.manifest.labels

    @property
    def threshold(self) -> float:
        return self.manifest.threshold

    def health(self) -> dict[str, Any]:
        """The fields a server exposes on ``/health`` for this artifact."""
        return {
            "model_id": self.manifest.model_id,
            "version": self.manifest.version,
            "task": self.manifest.task,
            "format": self.manifest.format,
            "sha256": self.sha256,
            "hash_verified": True,
            "verified_at": self.verified_at,
        }

    def load_tensors(self) -> dict[str, Any]:
        """Load the safetensors arrays as NumPy arrays.

        ``safetensors`` is imported lazily so the registry itself stays light.
        """
        try:
            from safetensors.numpy import load_file
        except ImportError as exc:  # pragma: no cover - requirements.txt pins it
            raise ModelRegistryError(
                "safetensors is required to load a pinned artifact"
            ) from exc
        _refuse_unsafe(f"model {self.model_id}@{self.version}",
                       self.path.name, self.manifest.format)
        return dict(load_file(str(self.path)))


class ModelStore:
    """Pull a pinned artifact into a local directory, verifying the hash.

    ``pull`` is deliberately copy-then-verify-then-rename: a partially copied
    or corrupt file never appears under the final name. A remote fetcher can be
    supplied (for example an HTTP download function) but the hash check is the
    same and always runs before the artifact is exposed.
    """

    def __init__(self, source: str | Path | None = None, *,
                 fetcher: Callable[[ModelManifest, Path], None] | None = None):
        self.source = Path(source) if source is not None else None
        self.fetcher = fetcher

    def pull(self, registry: ModelRegistry, model_id: str, dest: str | Path,
             *, version: str | None = None) -> LoadedModel:
        model = registry.resolve(model_id, version)
        # Refuse unsafe formats before touching the filesystem.
        _refuse_unsafe(f"model {model.model_id}@{model.version}",
                       model.filename, model.format)
        destination = Path(dest)
        destination.mkdir(parents=True, exist_ok=True)
        final_path = destination / model.filename
        if final_path.is_file() and file_sha256(final_path) == model.sha256:
            return LoadedModel(model, final_path, model.sha256)

        fd, temporary_name = tempfile.mkstemp(
            prefix=f".{model.filename}.", suffix=".tmp", dir=str(destination)
        )
        os.close(fd)
        temporary = Path(temporary_name)
        try:
            if self.fetcher is not None:
                self.fetcher(model, temporary)
            else:
                if self.source is None:
                    raise ModelNotFoundError(
                        "no artifact source configured for ModelStore.pull"
                    )
                source_path = registry.artifact_path(model, self.source)
                if not source_path.is_file():
                    raise ModelNotFoundError(f"artifact not found: {source_path}")
                shutil.copyfile(source_path, temporary)
            actual = verify_sha256(temporary, model.sha256)
            os.replace(temporary, final_path)
        finally:
            if temporary.exists():
                temporary.unlink(missing_ok=True)
        return LoadedModel(model, final_path, actual)


class PinnedVersionPolicy:
    """Provider filter: only the pinned model version may receive traffic.

    The router is given :meth:`allows` as an optional filter. It is a no-op
    until a pin exists for ``model_id`` (which keeps Phases 1-7 unchanged);
    once pinned, a provider must declare the same ``model_id`` and version.
    ``version`` may come from ``model_version``, ``version`` or a ``model``
    mapping. A provider that reports no version is not trusted.
    """

    def __init__(self, registry: ModelRegistry, model_id: str | None = None):
        self.registry = registry
        self.model_id = model_id

    @staticmethod
    def _provider_identity(provider: Any) -> tuple[str | None, str | None]:
        model = getattr(provider, "model", None)
        if isinstance(model, Mapping):
            return (
                str(model.get("model_id") or "").strip() or None,
                str(model.get("version") or "").strip() or None,
            )
        model_id = (
            getattr(provider, "model_id", None)
            or (model if isinstance(model, str) else None)
        )
        version = (
            getattr(provider, "model_version", None)
            or getattr(provider, "version", None)
        )
        return (
            str(model_id).strip() if model_id else None,
            str(version).strip() if version else None,
        )

    def allows(self, provider: Any) -> bool:
        model_id = self.model_id
        if model_id is None:
            declared_id, _ = self._provider_identity(provider)
            model_id = declared_id
            pinned_version = self.registry.pins.get(declared_id or "")
        else:
            pinned_version = self.registry.pins.get(model_id)
        if not pinned_version:
            # Nothing pinned: this policy must not filter anything.
            return True
        declared_id, version = self._provider_identity(provider)
        if declared_id is not None and declared_id != model_id:
            return False
        return version == pinned_version


def build_health_app(loaded: LoadedModel):
    """Build a tiny FastAPI app whose ``/health`` reports the pinned model.

    Servers embedding this registry can copy :meth:`LoadedModel.health` into
    their own health handler; this factory exists for tests and for a
    model-only server.
    """
    try:
        from fastapi import FastAPI
    except ImportError as exc:  # pragma: no cover - requirements.txt pins FastAPI
        raise ModelRegistryError("FastAPI is required to build the health app") from exc

    app = FastAPI(title="Phase 8 model server", version="1.0.0")
    app.state.loaded_model = loaded

    @app.get("/health")
    def health() -> dict[str, Any]:
        return loaded.health()

    return app


# --------------------------------------------------------------------------- CLI
def _cli_registry(path: str | None) -> ModelRegistry:
    try:
        return ModelRegistry.load(path)
    except ModelNotFoundError:
        if path:
            raise
        # A status call on a workspace without a manifest is useful and must
        # not create files.
        return ModelRegistry([])


def _add_registry_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--registry", default=None,
                        help="path to the model manifest JSON")


def _cmd_status(args: argparse.Namespace) -> dict[str, Any]:
    registry = _cli_registry(args.registry)
    return {
        "manifest": str(registry.path) if registry.path else None,
        "pins": registry.pinned_pairs(),
        "models": [model.public() for model in registry.models],
    }


def _cmd_pin(args: argparse.Namespace) -> dict[str, Any]:
    registry = ModelRegistry.load(args.registry)
    previous = registry.pin(args.model_id, args.version)
    registry.save()
    return {"ok": True, "model_id": args.model_id, "version": args.version,
            "previous": previous}


def _cmd_rollback(args: argparse.Namespace) -> dict[str, Any]:
    registry = ModelRegistry.load(args.registry)
    previous = registry.rollback(args.model_id, args.to_version)
    registry.save()
    return {"ok": True, "model_id": args.model_id,
            "version": registry.pins.get(args.model_id), "previous": previous}


def _cmd_verify(args: argparse.Namespace) -> dict[str, Any]:
    registry = ModelRegistry.load(args.registry)
    source = args.source or (str(registry.path.parent) if registry.path else ".")
    model = registry.verify(args.model_id, source, args.version)
    return {"ok": True, **model.public()}


def _cmd_pull(args: argparse.Namespace) -> dict[str, Any]:
    registry = ModelRegistry.load(args.registry)
    source = args.source or (str(registry.path.parent) if registry.path else None)
    loaded = ModelStore(source).pull(registry, args.model_id, args.dest,
                                     version=args.version)
    return {"ok": True, "path": str(loaded.path), **loaded.health()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m edgegrip.models.registry")
    sub = parser.add_subparsers(dest="command", required=True)

    status = sub.add_parser("status", help="show pins and manifest entries")
    _add_registry_arg(status)
    status.set_defaults(func=_cmd_status)

    pin = sub.add_parser("pin", help="pin a model version")
    _add_registry_arg(pin)
    pin.add_argument("--model-id", required=True)
    pin.add_argument("--version", required=True)
    pin.set_defaults(func=_cmd_pin)

    rollback = sub.add_parser("rollback", help="move the pin back one version")
    _add_registry_arg(rollback)
    rollback.add_argument("--model-id", required=True)
    rollback.add_argument("--to-version", default=None,
                          help="explicit target; defaults to the recorded previous pin")
    rollback.set_defaults(func=_cmd_rollback)

    verify = sub.add_parser("verify", help="verify a pinned artifact hash")
    _add_registry_arg(verify)
    verify.add_argument("--model-id", required=True)
    verify.add_argument("--version", default=None)
    verify.add_argument("--source", default=None)
    verify.set_defaults(func=_cmd_verify)

    pull = sub.add_parser("pull", help="copy a pinned artifact into a local store")
    _add_registry_arg(pull)
    pull.add_argument("--model-id", required=True)
    pull.add_argument("--version", default=None)
    pull.add_argument("--source", default=None)
    pull.add_argument("--dest", required=True)
    pull.set_defaults(func=_cmd_pull)

    args = parser.parse_args(argv)
    try:
        result = args.func(args)
    except (ModelRegistryError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

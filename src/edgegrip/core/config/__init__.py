"""Typed environment configuration helpers.

These helpers centralize parsing rules while preserving each package's existing
environment variable names and defaults. They do not load ``.env`` files or
mutate ``os.environ``; callers pass a mapping or rely on ``os.environ``.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

from ..exceptions import ConfigurationError

_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off"})


def env_text(
    name: str,
    default: str = "",
    *,
    environ: Mapping[str, str] | None = None,
) -> str:
    """Return a stripped string value; missing or blank returns ``default``."""

    source = os.environ if environ is None else environ
    raw = source.get(name)
    if raw is None:
        return default.strip()
    text = str(raw).strip()
    return text if text else default.strip()


def require_env_text(
    name: str,
    *,
    environ: Mapping[str, str] | None = None,
) -> str:
    """Return a non-empty string value or raise :class:`ConfigurationError`."""

    text = env_text(name, "", environ=environ)
    if not text:
        raise ConfigurationError(f"{name} is required but is not set")
    return text


def env_int(
    name: str,
    default: int,
    *,
    environ: Mapping[str, str] | None = None,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    """Parse an integer environment value with optional inclusive bounds."""

    raw = env_text(name, "", environ=environ)
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be an integer, got {raw!r}") from exc
    if minimum is not None and value < minimum:
        raise ConfigurationError(f"{name} must be at least {minimum}, got {value}")
    if maximum is not None and value > maximum:
        raise ConfigurationError(f"{name} must be at most {maximum}, got {value}")
    return value


def env_float(
    name: str,
    default: float,
    *,
    environ: Mapping[str, str] | None = None,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float:
    """Parse a float environment value with optional inclusive bounds."""

    raw = env_text(name, "", environ=environ)
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be a number, got {raw!r}") from exc
    if minimum is not None and value < minimum:
        raise ConfigurationError(f"{name} must be at least {minimum}, got {value}")
    if maximum is not None and value > maximum:
        raise ConfigurationError(f"{name} must be at most {maximum}, got {value}")
    return value


def env_bool(
    name: str,
    default: bool,
    *,
    environ: Mapping[str, str] | None = None,
) -> bool:
    """Parse common textual boolean values."""

    raw = env_text(name, "", environ=environ).lower()
    if not raw:
        return default
    if raw in _TRUE_VALUES:
        return True
    if raw in _FALSE_VALUES:
        return False
    raise ConfigurationError(f"{name} must be a boolean, got {raw!r}")


def env_path(
    name: str,
    default: Path | str,
    *,
    environ: Mapping[str, str] | None = None,
    base_dir: Path | str | None = None,
) -> Path:
    """Parse a path, expanding ``~`` and resolving relative paths against ``base_dir``."""

    raw = env_text(name, "", environ=environ)
    if not raw:
        path = Path(default).expanduser()
    else:
        path = Path(raw).expanduser()
    if path.is_absolute():
        return path
    root = Path(base_dir).expanduser() if base_dir is not None else Path.cwd()
    return root / path


def env_csv(
    name: str,
    default: tuple[str, ...],
    *,
    environ: Mapping[str, str] | None = None,
) -> tuple[str, ...]:
    """Parse a comma-separated environment value into a lowercase tuple."""

    raw = env_text(name, "", environ=environ)
    if not raw:
        return default
    items = tuple(item.strip().lower() for item in raw.split(",") if item.strip())
    return items if items else default


__all__ = [
    "ConfigurationError",
    "env_bool",
    "env_csv",
    "env_float",
    "env_int",
    "env_path",
    "env_text",
    "require_env_text",
]

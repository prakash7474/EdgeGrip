"""Logging factory and redaction helpers for EdgeGrip packages.

Loggers live under the ``edgegrip`` namespace. Redaction helpers remove known
secret strings and hide values whose keys look sensitive before logging.
"""

from __future__ import annotations

import logging as _logging
from collections.abc import Iterable, Mapping
from typing import Any

_ROOT_LOGGER = "edgegrip"
_DEFAULT_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"
_SENSITIVE_KEY_PARTS = (
    "secret",
    "token",
    "password",
    "passwd",
    "api_key",
    "apikey",
    "authorization",
    "credential",
    "private_key",
)


def get_logger(name: str | None = None) -> _logging.Logger:
    """Return a logger under the ``edgegrip`` namespace.

    A ``NullHandler`` is attached when no handler exists so importing or using a
    library logger does not emit warnings before an application configures
    logging.
    """

    if not name or name == _ROOT_LOGGER:
        logger = _logging.getLogger(_ROOT_LOGGER)
    elif name.startswith(f"{_ROOT_LOGGER}."):
        logger = _logging.getLogger(name)
    else:
        logger = _logging.getLogger(f"{_ROOT_LOGGER}.{name}")
    if not logger.handlers and not _logging.getLogger().handlers:
        logger.addHandler(_logging.NullHandler())
    return logger


def configure_logging(
    level: int | str = "INFO",
    *,
    stream: Any = None,
    force: bool = False,
) -> _logging.Logger:
    """Configure the ``edgegrip`` logger with one stream handler.

    Returns the configured logger. The root logger and third-party loggers are
    not modified.
    """

    logger = _logging.getLogger(_ROOT_LOGGER)
    logger.setLevel(level)
    logger.propagate = False
    has_real_handler = any(
        not isinstance(handler, _logging.NullHandler) for handler in logger.handlers
    )
    if force or not has_real_handler:
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
        handler = _logging.StreamHandler(stream)
        handler.setFormatter(_logging.Formatter(_DEFAULT_FORMAT))
        logger.addHandler(handler)
    return logger


def is_sensitive_key(key: Any) -> bool:
    """Return True when a mapping key name looks like it holds a secret."""

    normalized = str(key).strip().lower().replace("-", "_")
    return any(part in normalized for part in _SENSITIVE_KEY_PARTS)


def redact_text(text: Any, secrets: Iterable[str] = ()) -> str:
    """Replace every known secret string in ``text`` with ``***``."""

    result = str(text)
    unique = {str(secret) for secret in secrets if secret}
    for secret in sorted(unique, key=len, reverse=True):
        result = result.replace(secret, "***")
    return result


def redact_value(value: Any, *, secrets: Iterable[str] = ()) -> Any:
    """Recursively redact secrets and sensitive mapping values."""

    if isinstance(value, Mapping):
        return {
            key: "***"
            if is_sensitive_key(key)
            else redact_value(item, secrets=secrets)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        redacted = [redact_value(item, secrets=secrets) for item in value]
        return tuple(redacted) if isinstance(value, tuple) else redacted
    if isinstance(value, str):
        return redact_text(value, secrets)
    return value


class RedactingFilter(_logging.Filter):
    """Logging filter that sanitizes the formatted message and arguments."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        super().__init__()
        self.secrets = tuple(str(secret) for secret in secrets if secret)

    def filter(self, record: _logging.LogRecord) -> bool:
        record.msg = redact_text(record.getMessage(), self.secrets)
        record.args = ()
        return True


__all__ = [
    "RedactingFilter",
    "configure_logging",
    "get_logger",
    "is_sensitive_key",
    "redact_text",
    "redact_value",
]

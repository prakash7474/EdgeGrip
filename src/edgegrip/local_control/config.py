"""Configuration for EdgeGrip's fully local perception and LLM controller.

All settings use the ``LOCAL_`` prefix and default to safe, offline, loopback-only
values so the rest of EdgeGrip runs unchanged when no local model server is up.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import urlparse

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class LocalControlConfigError(ValueError):
    """Raised when a local control setting is invalid or violates policy."""


def is_loopback_url(url: str) -> bool:
    """Return True only when *url* targets a local loopback HTTP(S) host."""
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"}:
        return False
    host = (parsed.hostname or "").lower()
    return host in LOOPBACK_HOSTS


@dataclass(frozen=True)
class LocalControlConfig:
    """Resolved settings for the 3-tier local perception + LLM control stack."""

    llm_enabled: bool = False
    llm_base_url: str = "http://127.0.0.1:11434/v1"
    llm_model: str = "qwen2.5:3b"
    llm_timeout_s: float = 8.0
    llm_max_tokens: int = 150
    llm_temperature: float = 0.0
    llm_allow_remote: bool = False
    perception_diff_threshold: float = 0.015
    perception_max_age_s: float = 2.0
    perception_min_confidence: float = 0.55
    history_limit: int = 25

    def __post_init__(self) -> None:
        base = self.llm_base_url.strip().rstrip("/")
        if not base:
            raise LocalControlConfigError("LOCAL_LLM_URL cannot be empty")
        if not self.llm_allow_remote and not is_loopback_url(base):
            raise LocalControlConfigError(
                f"refusing non-loopback LOCAL_LLM_URL {base!r}; "
                "set LOCAL_LLM_ALLOW_REMOTE=true to override"
            )
        if not 0.1 <= float(self.llm_timeout_s) <= 120.0:
            raise LocalControlConfigError("LOCAL_LLM_TIMEOUT_S must be in [0.1, 120]")
        if not 16 <= int(self.llm_max_tokens) <= 1024:
            raise LocalControlConfigError("LOCAL_LLM_MAX_TOKENS must be in [16, 1024]")
        if not 0.0 <= float(self.llm_temperature) <= 2.0:
            raise LocalControlConfigError("LOCAL_LLM_TEMPERATURE must be in [0, 2]")
        if not 0.0 <= float(self.perception_diff_threshold) <= 1.0:
            raise LocalControlConfigError(
                "LOCAL_PERCEPTION_DIFF_THRESHOLD must be in [0, 1]"
            )
        if not 0.0 <= float(self.perception_max_age_s) <= 300.0:
            raise LocalControlConfigError(
                "LOCAL_PERCEPTION_MAX_AGE_S must be in [0, 300]"
            )
        if not 0.0 <= float(self.perception_min_confidence) <= 1.0:
            raise LocalControlConfigError(
                "LOCAL_PERCEPTION_MIN_CONFIDENCE must be in [0, 1]"
            )
        if int(self.history_limit) < 1:
            raise LocalControlConfigError("history_limit must be >= 1")
        object.__setattr__(self, "llm_base_url", base)

    def to_dict(self) -> dict[str, object]:
        """Return a redacted dictionary safe for API and dashboard display."""
        return {
            "llm_enabled": self.llm_enabled,
            "llm_base_url": self.llm_base_url,
            "llm_model": self.llm_model,
            "llm_timeout_s": self.llm_timeout_s,
            "llm_max_tokens": self.llm_max_tokens,
            "llm_temperature": self.llm_temperature,
            "llm_allow_remote": self.llm_allow_remote,
            "perception_diff_threshold": self.perception_diff_threshold,
            "perception_max_age_s": self.perception_max_age_s,
            "perception_min_confidence": self.perception_min_confidence,
        }


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise LocalControlConfigError(f"{name} must be a boolean, got {raw!r}")


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise LocalControlConfigError(f"{name} must be a number, got {raw!r}") from exc


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise LocalControlConfigError(f"{name} must be an integer, got {raw!r}") from exc


def load_local_control_config() -> LocalControlConfig:
    """Build :class:`LocalControlConfig` from environment variables."""
    return LocalControlConfig(
        llm_enabled=_env_bool("LOCAL_LLM_ENABLED", False),
        llm_base_url=os.getenv("LOCAL_LLM_URL", "http://127.0.0.1:11434/v1").strip(),
        llm_model=os.getenv("LOCAL_LLM_MODEL", "qwen2.5:3b").strip() or "qwen2.5:3b",
        llm_timeout_s=_env_float("LOCAL_LLM_TIMEOUT_S", 8.0),
        llm_max_tokens=_env_int("LOCAL_LLM_MAX_TOKENS", 150),
        llm_temperature=_env_float("LOCAL_LLM_TEMPERATURE", 0.0),
        llm_allow_remote=_env_bool("LOCAL_LLM_ALLOW_REMOTE", False),
        perception_diff_threshold=_env_float("LOCAL_PERCEPTION_DIFF_THRESHOLD", 0.015),
        perception_max_age_s=_env_float("LOCAL_PERCEPTION_MAX_AGE_S", 2.0),
        perception_min_confidence=_env_float("LOCAL_PERCEPTION_MIN_CONFIDENCE", 0.55),
    )

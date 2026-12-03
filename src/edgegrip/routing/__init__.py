"""Routing: EWMA router, failover and contextual bandit."""

from .router import Router, RouterResult
from .bandit import (
    ABChoice,
    BanditConfig,
    BanditRouter,
    LiveABRouter,
    LiveABSwitch,
    ReplayArm,
    ReplayStep,
    offline_replay,
    reward_for,
)

try:
    from ..providers.http_provider import HTTPProvider
except Exception:  # pragma: no cover
    HTTPProvider = None

__all__ = [
    "Router",
    "RouterResult",
    "HTTPProvider",
    "ABChoice",
    "BanditConfig",
    "BanditRouter",
    "LiveABRouter",
    "LiveABSwitch",
    "ReplayArm",
    "ReplayStep",
    "offline_replay",
    "reward_for",
]
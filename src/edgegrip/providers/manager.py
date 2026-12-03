"""Provider management used by the API and the dashboard Providers screen.

The manager owns the ``providers.yaml`` file. Updates are validated by the same
rules as startup, written atomically, and returned only in sanitized form.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Mapping

from edgegrip.providers.adapters import ProviderAdapter, build_adapter
from edgegrip.providers.registry import (
    ProviderConfig,
    ProviderRegistry,
    RegistryError,
    dump_registry,
    load_registry,
    validate_provider,
)


class ProviderManager:
    def __init__(self, config_path: str | Path | None = None,
                 registry: ProviderRegistry | None = None,
                 environ: Mapping[str, str] | None = None,
                 *, health_check: bool = True):
        self.path = Path(
            config_path
            or os.getenv("PROVIDERS_CONFIG", "").strip()
            or Path(__file__).resolve().parent.parent / "providers.yaml"
        )
        self.environ = environ
        self.health_check = health_check
        if registry is not None:
            self.registry = registry
        elif self.path.is_file():
            self.registry = load_registry(self.path)
        else:
            # A manager may create a fresh registry file in a new workspace.
            self.registry = ProviderRegistry([], version=1, path=self.path)
        self._health: dict[str, dict[str, Any]] = {}
        self._adapters: dict[str, ProviderAdapter] = {}

    # --------------------------------------------------------------- listing
    def list(self) -> dict[str, Any]:
        providers = []
        for config in self.registry.providers:
            item = config.public(self.environ)
            item["auth_status"] = self.auth_status(config.id)
            item["health"] = dict(self._health.get(config.id) or {})
            providers.append(item)
        return {"version": self.registry.version, "providers": providers}

    def get(self, provider_id: str) -> ProviderConfig:
        return self.registry.get(provider_id)

    def public(self, provider_id: str) -> dict[str, Any]:
        config = self.get(provider_id)
        item = config.public(self.environ)
        item["auth_status"] = self.auth_status(provider_id)
        item["health"] = dict(self._health.get(provider_id) or {})
        return item

    def _adapter(self, config: ProviderConfig) -> ProviderAdapter:
        adapter = self._adapters.get(config.id)
        if adapter is None:
            adapter = build_adapter(config)
            self._adapters[config.id] = adapter
        return adapter

    def auth_status(self, provider_id: str) -> dict[str, Any]:
        config = self.get(provider_id)
        adapter = self._adapter(config)
        status = adapter.auth_status()
        status["configured"] = bool(status.get("configured"))
        return status

    def health(self, provider_id: str) -> dict[str, Any]:
        config = self.get(provider_id)
        adapter = self._adapter(config)
        started = time.perf_counter()
        healthy = False
        try:
            healthy = bool(adapter.health())
        finally:
            result = {
                "healthy": healthy,
                "checked_at": time.time(),
                "latency_ms": round((time.perf_counter() - started) * 1000.0, 3),
            }
            self._health[config.id] = result
        return {**result, "provider": config.id, "auth": adapter.auth_status()}

    def test(self, provider_id: str) -> dict[str, Any]:
        config = self.get(provider_id)
        adapter = self._adapter(config)
        result = adapter.test_connection()
        result.setdefault("provider", config.id)
        self._health[config.id] = {
            "healthy": bool(result.get("ok")),
            "checked_at": time.time(),
            "latency_ms": result.get("latency_ms"),
        }
        return result

    def refresh(self, provider_id: str) -> dict[str, Any]:
        config = self.get(provider_id)
        adapter = self._adapter(config)
        ok = bool(adapter.refresh_credentials())
        return {"ok": ok, "provider": config.id, "auth": adapter.auth_status()}

    # ----------------------------------------------------------------- writes
    def add(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        config = validate_provider(payload)
        if config.id in self.registry.ids:
            raise RegistryError(f"provider id {config.id!r} already exists")
        self.registry.add(config)
        self._save()
        return self.public(config.id)

    def update(self, provider_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        existing = self.get(provider_id).to_mapping()
        merged = {**existing, **dict(payload)}
        if payload.get("id") not in (None, "", provider_id):
            raise RegistryError("provider id cannot be changed")
        merged["id"] = provider_id
        config = validate_provider(merged)
        self.registry.replace(provider_id, config)
        self._adapters.pop(provider_id, None)
        self._health.pop(provider_id, None)
        self._save()
        return self.public(config.id)

    def remove(self, provider_id: str) -> dict[str, Any]:
        removed = self.registry.remove(provider_id)
        self._adapters.pop(provider_id, None)
        self._health.pop(provider_id, None)
        self._save()
        return {"ok": True, "removed": removed.id}

    def _save(self) -> None:
        dump_registry(self.registry, self.path)

    # ----------------------------------------------------------------- router
    def build_adapters(self) -> list[ProviderAdapter]:
        return [self._adapter(config) for config in self.registry.providers]

    def build_router(self, *, conflict_store: Any = None):
        from edgegrip.routing.router import Router

        return Router(
            self.build_adapters(),
            health_check=self.health_check,
            conflict_store=conflict_store,
        )

    def close(self) -> None:
        for adapter in self._adapters.values():
            try:
                adapter.close()
            except Exception:
                pass
        self._adapters.clear()

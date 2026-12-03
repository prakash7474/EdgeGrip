"""Phase 7 provider registry, auth strategies and adapters.

Importing this package must not import any cloud SDK. Provider adapters import
``botocore``, ``azure.identity`` or ``google-auth`` lazily, only when an auth
strategy that needs them is used.
"""

from edgegrip.providers.registry import (
    AuthConfig,
    ProviderConfig,
    ProviderRegistry,
    RegistryError,
    load_registry,
)
from edgegrip.providers.auth import AuthError, AuthStrategy, make_auth_strategy
from edgegrip.providers.adapters import (
    EdgeGripHTTPAdapter,
    ProviderAdapter,
    build_adapter,
)

__all__ = [
    "AuthConfig",
    "AuthError",
    "AuthStrategy",
    "EdgeGripHTTPAdapter",
    "ProviderAdapter",
    "ProviderConfig",
    "ProviderRegistry",
    "RegistryError",
    "build_adapter",
    "load_registry",
    "make_auth_strategy",
]

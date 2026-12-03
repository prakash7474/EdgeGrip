"""``providers.yaml`` schema, validation and loading for Phase 7.

Secrets are *references*: every credential field names an environment variable
(``auth.secret_env``). A config containing an inline secret is rejected. The
registry's public views only expose the environment variable *name* and whether
it is currently set; secret values never leave the process.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping
from urllib.parse import parse_qsl, urlparse

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "providers.yaml"

PROVIDER_TYPES = ("edgegrip_http", "sagemaker", "azureml", "vertex")
AUTH_TYPES = (
    "static_token",
    "bearer",
    "sigv4",
    "azure_key",
    "azure_entra",
    "google_service_account",
)
AUTH_BY_PROVIDER = {
    "edgegrip_http": ("static_token", "bearer"),
    "sagemaker": ("sigv4",),
    "azureml": ("azure_key", "azure_entra"),
    "vertex": ("google_service_account",),
}
TAGS = ("cloud", "local")
# These keys are rejected anywhere under a provider. An env-reference key such
# as ``client_secret_env`` is allowed; the bare secret key is not.
INLINE_SECRET_KEYS = {
    "token",
    "access_token",
    "api_key",
    "apikey",
    "key",
    "secret",
    "client_secret",
    "password",
    "passphrase",
    "private_key",
    "secret_key",
    "access_key",
    "aws_access_key_id",
    "aws_secret_access_key",
    "aws_session_token",
    "credentials",
    "credential",
    "bearer",
    "authorization",
}
PROVIDER_KEYS = {
    "id", "type", "url", "auth", "tags", "priority", "region",
    "local_only_ok", "cost_weight", "health_url", "timeout",
}
AUTH_KEYS = {
    "type", "secret_env", "header", "scheme", "region", "service", "scope",
    "token_url", "client_id_env", "client_secret_env",
}
PRIORITY_DEFAULT = 100
TIMEOUT_DEFAULT = 10.0
COST_WEIGHT_DEFAULT = 1.0


class RegistryError(ValueError):
    """The provider configuration is invalid or unsafe."""


@dataclass
class AuthConfig:
    type: str
    secret_env: str = ""
    header: str = ""
    scheme: str = ""
    region: str = ""
    service: str = ""
    scope: str = ""
    token_url: str = ""
    client_id_env: str = ""
    client_secret_env: str = ""

    def public(self, environ: Mapping[str, str] | None = None) -> dict[str, Any]:
        env = environ if environ is not None else os.environ
        ambient = self.type in {"sigv4", "azure_entra", "google_service_account"} and not self.secret_env
        configured = bool(
            ambient or (self.secret_env and str(env.get(self.secret_env, "") or "").strip())
        )
        return {
            "type": self.type,
            "secret_env": self.secret_env,
            "configured": configured,
            "header": self.header,
            "scheme": self.scheme,
            "region": self.region,
            "service": self.service,
            "scope": self.scope,
            "token_url": self.token_url,
            "client_id_env": self.client_id_env,
            "client_secret_env": self.client_secret_env,
        }

    def to_mapping(self) -> dict[str, Any]:
        data: dict[str, Any] = {"type": self.type}
        for name in ("secret_env", "header", "scheme", "region", "service", "scope",
                     "token_url", "client_id_env", "client_secret_env"):
            value = getattr(self, name)
            if value:
                data[name] = value
        return data


@dataclass
class ProviderConfig:
    id: str
    type: str
    url: str
    auth: AuthConfig
    tags: list[str] = field(default_factory=list)
    priority: int = PRIORITY_DEFAULT
    region: str = ""
    local_only_ok: bool = True
    cost_weight: float = COST_WEIGHT_DEFAULT
    health_url: str = ""
    timeout: float = TIMEOUT_DEFAULT

    @property
    def is_cloud(self) -> bool:
        return "cloud" in self.tags

    @property
    def is_local(self) -> bool:
        return "local" in self.tags

    def public(self, environ: Mapping[str, str] | None = None) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "url": self.url,
            "tags": list(self.tags),
            "priority": self.priority,
            "region": self.region,
            "local_only_ok": self.local_only_ok,
            "cost_weight": self.cost_weight,
            "health_url": self.health_url,
            "timeout": self.timeout,
            "auth": self.auth.public(environ),
        }

    def to_mapping(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "url": self.url,
            "auth": self.auth.to_mapping(),
            "tags": list(self.tags),
            "priority": self.priority,
            "region": self.region,
            "local_only_ok": self.local_only_ok,
            "cost_weight": self.cost_weight,
            "health_url": self.health_url,
            "timeout": self.timeout,
        }

    def __repr__(self) -> str:  # pragma: no cover - defensive
        return (
            f"ProviderConfig(id={self.id!r}, type={self.type!r}, "
            f"tags={self.tags!r}, secret_env={self.auth.secret_env!r})"
        )


def _validate_env_ref(field_path: str, value: Any) -> str:
    from edgegrip.providers.auth import is_env_name

    if not isinstance(value, str) or not is_env_name(value):
        raise RegistryError(
            f"{field_path}: must be an environment variable NAME "
            "(letters, digits, underscore), never the secret value"
        )
    return value


def _scan_inline_secrets(node: Any, path: str) -> None:
    if isinstance(node, Mapping):
        for raw_key, value in node.items():
            key = str(raw_key)
            normal = key.strip().lower().replace("-", "_")
            if normal in INLINE_SECRET_KEYS:
                raise RegistryError(
                    f"{path}.{key}: inline secrets are not allowed; "
                    "store the value in the environment and reference its name "
                    "with auth.secret_env"
                )
            if normal.endswith("_env"):
                # Optional credential references may be empty (for example an
                # implicit managed identity). A non-empty value must be a name.
                if value not in (None, ""):
                    _validate_env_ref(f"{path}.{key}", value)
                continue
            _scan_inline_secrets(value, f"{path}.{key}")
    elif isinstance(node, list):
        for index, item in enumerate(node):
            _scan_inline_secrets(item, f"{path}[{index}]")


def _validate_url(path: str, value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RegistryError(f"{path}: url is required")
    url = value.strip()
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise RegistryError(f"{path}: url must be an absolute http(s) URL")
    if parsed.username or parsed.password:
        raise RegistryError(
            f"{path}: credentials in the URL are inline secrets; use auth.secret_env"
        )
    for key, _val in parse_qsl(parsed.query, keep_blank_values=True):
        if key.lower().replace("-", "_") in INLINE_SECRET_KEYS:
            raise RegistryError(
                f"{path}: query parameter {key!r} looks like an inline secret; "
                "use auth.secret_env"
            )
    return url


def _parse_auth(raw: Any, provider_type: str, path: str) -> AuthConfig:
    if not isinstance(raw, Mapping):
        raise RegistryError(f"{path}: auth must be a mapping with type and secret_env")
    _scan_inline_secrets(raw, path)
    unknown = {str(key) for key in raw} - AUTH_KEYS
    if unknown:
        raise RegistryError(f"{path}: unknown auth field(s): {', '.join(sorted(unknown))}")

    auth_type = str(raw.get("type") or "").strip().lower()
    if auth_type not in AUTH_TYPES:
        raise RegistryError(
            f"{path}.type: must be one of {', '.join(AUTH_TYPES)}"
        )
    if auth_type not in AUTH_BY_PROVIDER.get(provider_type, ()):
        raise RegistryError(
            f"{path}.type: {auth_type!r} is not valid for provider type "
            f"{provider_type!r}; use one of {', '.join(AUTH_BY_PROVIDER[provider_type])}"
        )

    secret_env = str(raw.get("secret_env") or "").strip()
    if secret_env:
        secret_env = _validate_env_ref(f"{path}.secret_env", secret_env)
    elif auth_type in {"static_token", "bearer", "azure_key"}:
        raise RegistryError(
            f"{path}.secret_env: required for {auth_type}; "
            "reference an environment variable name"
        )

    def text(name: str) -> str:
        return str(raw.get(name) or "").strip()

    client_id_env = text("client_id_env")
    if client_id_env:
        client_id_env = _validate_env_ref(f"{path}.client_id_env", client_id_env)
    client_secret_env = text("client_secret_env")
    if client_secret_env:
        client_secret_env = _validate_env_ref(f"{path}.client_secret_env", client_secret_env)

    token_url = text("token_url")
    if token_url:
        token_url = _validate_url(f"{path}.token_url", token_url)

    return AuthConfig(
        type=auth_type,
        secret_env=secret_env,
        header=text("header"),
        scheme=text("scheme"),
        region=text("region"),
        service=text("service"),
        scope=text("scope"),
        token_url=token_url,
        client_id_env=client_id_env,
        client_secret_env=client_secret_env,
    )


def validate_provider(raw: Any, *, index: int | None = None) -> ProviderConfig:
    """Validate one provider mapping and return a typed config."""
    path = f"providers[{index}]" if index is not None else "provider"
    if not isinstance(raw, Mapping):
        raise RegistryError(f"{path}: must be a mapping")

    # Reject inline secrets before unknown-field errors, so ``api_key: ...``
    # always gets the security-specific message.
    _scan_inline_secrets(raw, path)
    unknown = {str(key) for key in raw} - PROVIDER_KEYS
    if unknown:
        raise RegistryError(f"{path}: unknown field(s): {', '.join(sorted(unknown))}")

    provider_id = str(raw.get("id") or "").strip()
    if not provider_id:
        raise RegistryError(f"{path}.id: required")
    if not all(char.isalnum() or char in {"_", "-", "."} for char in provider_id):
        raise RegistryError(f"{path}.id: use letters, digits, dot, dash or underscore")

    provider_type = str(raw.get("type") or "").strip().lower()
    if provider_type not in PROVIDER_TYPES:
        raise RegistryError(
            f"{path}.type: must be one of {', '.join(PROVIDER_TYPES)}"
        )

    url = _validate_url(f"{path}.url", raw.get("url"))
    auth = _parse_auth(raw.get("auth"), provider_type, f"{path}.auth")

    raw_tags = raw.get("tags") or []
    if isinstance(raw_tags, str):
        raw_tags = [part.strip() for part in raw_tags.split(",") if part.strip()]
    if not isinstance(raw_tags, (list, tuple)):
        raise RegistryError(f"{path}.tags: must be a list")
    tags: list[str] = []
    for tag in raw_tags:
        value = str(tag).strip().lower()
        if value not in TAGS:
            raise RegistryError(f"{path}.tags: {value!r} is not one of {', '.join(TAGS)}")
        if value not in tags:
            tags.append(value)
    if "local" in tags and "cloud" in tags:
        raise RegistryError(f"{path}.tags: a provider cannot be both local and cloud")

    priority_raw = raw.get("priority", PRIORITY_DEFAULT)
    try:
        priority = int(priority_raw)
    except (TypeError, ValueError) as exc:
        raise RegistryError(f"{path}.priority: must be an integer") from exc
    if priority < 0:
        raise RegistryError(f"{path}.priority: must be zero or greater")

    local_only_ok = raw.get("local_only_ok", True)
    if not isinstance(local_only_ok, bool):
        raise RegistryError(f"{path}.local_only_ok: must be true or false")
    if local_only_ok and "cloud" in tags:
        raise RegistryError(
            f"{path}.local_only_ok: a cloud-tagged provider cannot accept local_only tasks"
        )

    cost_raw = raw.get("cost_weight", COST_WEIGHT_DEFAULT)
    try:
        cost_weight = float(cost_raw)
    except (TypeError, ValueError) as exc:
        raise RegistryError(f"{path}.cost_weight: must be a number") from exc
    if cost_weight <= 0:
        raise RegistryError(f"{path}.cost_weight: must be greater than zero")

    timeout_raw = raw.get("timeout", TIMEOUT_DEFAULT)
    try:
        timeout = float(timeout_raw)
    except (TypeError, ValueError) as exc:
        raise RegistryError(f"{path}.timeout: must be a number of seconds") from exc
    if timeout <= 0:
        raise RegistryError(f"{path}.timeout: must be greater than zero")

    health_url = str(raw.get("health_url") or "").strip()
    if health_url:
        health_url = _validate_url(f"{path}.health_url", health_url)

    return ProviderConfig(
        id=provider_id,
        type=provider_type,
        url=url,
        auth=auth,
        tags=tags,
        priority=priority,
        region=str(raw.get("region") or "").strip(),
        local_only_ok=local_only_ok,
        cost_weight=cost_weight,
        health_url=health_url,
        timeout=timeout,
    )


class ProviderRegistry:
    """An ordered, validated list of provider configurations."""

    def __init__(self, providers: Iterable[ProviderConfig] | None = None,
                 *, version: int = 1, path: Path | None = None):
        self.providers: list[ProviderConfig] = list(providers or [])
        self.version = int(version)
        self.path = Path(path) if path is not None else None

    @property
    def ids(self) -> list[str]:
        return [provider.id for provider in self.providers]

    def get(self, provider_id: str) -> ProviderConfig:
        for provider in self.providers:
            if provider.id == provider_id:
                return provider
        raise KeyError(provider_id)

    def public(self, environ: Mapping[str, str] | None = None) -> dict[str, Any]:
        return {
            "version": self.version,
            "providers": [provider.public(environ) for provider in self.providers],
        }

    def add(self, provider: ProviderConfig) -> None:
        if provider.id in self.ids:
            raise RegistryError(f"provider id {provider.id!r} already exists")
        self.providers.append(provider)

    def replace(self, provider_id: str, provider: ProviderConfig) -> None:
        for index, current in enumerate(self.providers):
            if current.id == provider_id:
                self.providers[index] = provider
                return
        raise KeyError(provider_id)

    def remove(self, provider_id: str) -> ProviderConfig:
        for index, current in enumerate(self.providers):
            if current.id == provider_id:
                return self.providers.pop(index)
        raise KeyError(provider_id)

    def to_mapping(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "providers": [provider.to_mapping() for provider in self.providers],
        }


def _read_yaml(path: Path) -> Any:
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - requirements.txt pins PyYAML
        raise RegistryError(
            "PyYAML is required to read providers.yaml; install requirements.txt"
        ) from exc
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RegistryError(f"could not read provider config {path}: {exc.__class__.__name__}") from exc
    try:
        return yaml.safe_load(text)
    except Exception as exc:
        raise RegistryError(f"invalid YAML in {path}: {exc.__class__.__name__}") from exc


def registry_from_mapping(data: Any, *, path: Path | None = None) -> ProviderRegistry:
    if data is None:
        data = {}
    if not isinstance(data, Mapping):
        raise RegistryError("providers.yaml must contain a mapping")
    unknown = {str(key) for key in data} - {"version", "providers"}
    if unknown:
        raise RegistryError(
            f"providers.yaml: unknown top-level field(s): {', '.join(sorted(unknown))}"
        )
    version_raw = data.get("version", 1)
    try:
        version = int(version_raw)
    except (TypeError, ValueError) as exc:
        raise RegistryError("providers.yaml: version must be 1") from exc
    if version != 1:
        raise RegistryError(f"providers.yaml: unsupported version {version}")

    raw_providers = data.get("providers") or []
    if not isinstance(raw_providers, list):
        raise RegistryError("providers.yaml: providers must be a list")
    providers = [validate_provider(item, index=index)
                 for index, item in enumerate(raw_providers)]
    seen: set[str] = set()
    for provider in providers:
        if provider.id in seen:
            raise RegistryError(f"duplicate provider id: {provider.id!r}")
        seen.add(provider.id)
    return ProviderRegistry(providers, version=version, path=path)


def load_registry(path: str | Path | None = None) -> ProviderRegistry:
    """Load and validate the provider registry.

    ``path`` falls back to ``PROVIDERS_CONFIG`` and then the repository
    ``providers.yaml``. A missing default file yields an empty, valid registry so
    Phase 1-6 runs are unaffected; an explicitly requested missing file raises.
    """
    explicit = path is not None or bool(os.getenv("PROVIDERS_CONFIG", "").strip())
    resolved = Path(
        path
        or os.getenv("PROVIDERS_CONFIG", "").strip()
        or DEFAULT_CONFIG_PATH
    )
    if not resolved.is_file():
        if explicit:
            raise RegistryError(f"provider config not found: {resolved}")
        return ProviderRegistry([], version=1, path=resolved)
    return registry_from_mapping(_read_yaml(resolved), path=resolved)


def dump_registry(registry: ProviderRegistry, path: str | Path) -> None:
    """Atomically write a registry with secret references only."""
    import yaml

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".tmp")
    text = (
        "# Phase 7 provider registry. Secrets are environment variable NAMES.\n"
        "# Never put a token, key or password in this file.\n"
        + yaml.safe_dump(registry.to_mapping(), sort_keys=False, allow_unicode=True)
    )
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, target)

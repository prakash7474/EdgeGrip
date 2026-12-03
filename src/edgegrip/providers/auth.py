"""Authentication strategies for Phase 7 provider adapters.

Rules that apply to every strategy:

* Secrets are read from environment variables, never from ``providers.yaml``.
* A secret value is never included in a log line, an exception message, a
  ``repr`` or the result of :meth:`status`.
* Cloud SDKs are imported lazily. A missing optional package raises
  :class:`AuthError` with an install hint instead of leaking an ImportError.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Mapping


class AuthError(RuntimeError):
    """Authentication could not be configured or produced no credentials."""


_ENV_NAME_CHARS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_")


def is_env_name(value: Any) -> bool:
    """Return True when ``value`` looks like an environment variable name."""
    if not isinstance(value, str) or not value:
        return False
    if value[0].isdigit():
        return False
    return all(char in _ENV_NAME_CHARS for char in value)


def _missing_package(package: str, auth_type: str) -> AuthError:
    return AuthError(
        f"{auth_type} requires the optional '{package}' package. "
        "Install the provider extras with: pip install -r requirements-providers.txt"
    )


class AuthStrategy:
    """Base class for request signing and credential refresh."""

    type = "base"

    def __init__(self, secret_env: str = "", *, environ: Mapping[str, str] | None = None):
        self.secret_env = secret_env.strip()
        self._environ = environ if environ is not None else os.environ
        self._configured_at: float | None = None
        self._last_error: str | None = None

    # ---------------------------------------------------------------- helpers
    def _env(self, name: str) -> str:
        if not name:
            return ""
        return str(self._environ.get(name, "") or "").strip()

    def _secret(self) -> str:
        if not self.secret_env:
            raise AuthError(f"{self.type} requires auth.secret_env")
        value = self._env(self.secret_env)
        if not value:
            # Name only: never echo the value or surrounding environment.
            raise AuthError(
                f"environment variable {self.secret_env} is not set for {self.type}"
            )
        return value

    # ------------------------------------------------------------------- API
    def headers(self, method: str, url: str, *, body: bytes = b"",
                region: str = "", service: str = "") -> dict[str, str]:
        """Return the auth headers for one request.

        Implementations must compute headers per call; a signature or token is
        never reused as a cached header string.
        """
        raise NotImplementedError

    def refresh_credentials(self) -> bool:
        """Re-read or renew credentials. Returns False instead of raising."""
        try:
            self._secret()
            self._configured_at = time.time()
            self._last_error = None
            return True
        except AuthError as exc:
            self._last_error = str(exc)
            return False

    def status(self) -> dict[str, Any]:
        """Return non-secret status for the management API and UI."""
        configured = bool(self.secret_env and self._env(self.secret_env))
        return {
            "type": self.type,
            "secret_env": self.secret_env,
            "configured": configured,
            "last_error": self._last_error,
        }

    def __repr__(self) -> str:  # pragma: no cover - defensive
        return f"{self.__class__.__name__}(secret_env={self.secret_env!r})"


class StaticToken(AuthStrategy):
    """A fixed API token sent in a named header."""

    type = "static_token"

    def __init__(self, secret_env: str, *, header: str = "X-API-Token",
                 scheme: str = "", environ: Mapping[str, str] | None = None):
        super().__init__(secret_env, environ=environ)
        self.header = header or "X-API-Token"
        self.scheme = scheme.strip()

    def headers(self, method: str, url: str, *, body: bytes = b"",
                region: str = "", service: str = "") -> dict[str, str]:
        token = self._secret()
        value = f"{self.scheme} {token}".strip() if self.scheme else token
        if self._configured_at is None:
            self._configured_at = time.time()
        return {self.header: value}


class Bearer(AuthStrategy):
    """Bearer token with an explicit refresh path.

    With ``token_url`` + env var names for a client id and secret, refresh uses
    the OAuth2 client-credentials grant. Without it, refresh simply re-reads the
    token environment variable, which supports rotation by restarting or
    calling ``refresh_credentials``.
    """

    type = "bearer"

    def __init__(self, secret_env: str, *, scheme: str = "Bearer",
                 token_url: str = "", client_id_env: str = "",
                 client_secret_env: str = "", scope: str = "",
                 environ: Mapping[str, str] | None = None,
                 session: Any = None):
        super().__init__(secret_env, environ=environ)
        self.scheme = scheme or "Bearer"
        self.token_url = token_url
        self.client_id_env = client_id_env
        self.client_secret_env = client_secret_env
        self.scope = scope
        self._session = session
        self._cached_token = ""
        self._expires_at: float | None = None

    def _http(self):
        if self._session is not None:
            return self._session
        import requests

        self._session = requests.Session()
        return self._session

    def headers(self, method: str, url: str, *, body: bytes = b"",
                region: str = "", service: str = "") -> dict[str, str]:
        token = self._cached_token or self._secret()
        if self._cached_token and self._expires_at and time.time() >= self._expires_at:
            self.refresh_credentials()
            token = self._cached_token or self._secret()
        if self._configured_at is None:
            self._configured_at = time.time()
        return {"Authorization": f"{self.scheme} {token}"}

    def refresh_credentials(self) -> bool:
        if not self.token_url:
            return super().refresh_credentials()
        client_id = self._env(self.client_id_env)
        client_secret = self._env(self.client_secret_env)
        if not client_id or not client_secret:
            self._last_error = (
                f"bearer refresh requires environment variables "
                f"{self.client_id_env or '<client id>'} and "
                f"{self.client_secret_env or '<client secret>'}"
            )
            return False
        data = {"grant_type": "client_credentials"}
        if self.scope:
            data["scope"] = self.scope
        try:
            response = self._http().post(
                self.token_url,
                data=data,
                auth=(client_id, client_secret),
                timeout=(3.0, 5.0),
            )
            if response.status_code >= 400:
                self._last_error = f"token endpoint returned HTTP {response.status_code}"
                return False
            payload = response.json()
            token = str(payload.get("access_token") or "").strip()
            if not token:
                self._last_error = "token endpoint returned no access_token"
                return False
            self._cached_token = token
            try:
                expires_in = float(payload.get("expires_in") or 0)
            except (TypeError, ValueError):
                expires_in = 0.0
            self._expires_at = time.time() + expires_in if expires_in > 0 else None
            self._configured_at = time.time()
            self._last_error = None
            return True
        except Exception as exc:  # requests errors, bad JSON
            self._last_error = f"token refresh failed: {exc.__class__.__name__}"
            return False

    def status(self) -> dict[str, Any]:
        status = super().status()
        status["has_cached_token"] = bool(self._cached_token)
        status["expires_at"] = self._expires_at
        status["refresh_configured"] = bool(
            self.token_url and self.client_id_env and self.client_secret_env
        )
        return status


class SigV4(AuthStrategy):
    """AWS SigV4 signing through botocore, signed fresh for each request."""

    type = "sigv4"

    def __init__(self, secret_env: str = "", *, region: str = "",
                 service: str = "sagemaker", credentials: Any = None,
                 environ: Mapping[str, str] | None = None):
        super().__init__(secret_env, environ=environ)
        self.region = region or self._env("AWS_REGION") or self._env("AWS_DEFAULT_REGION")
        self.service = service or "sagemaker"
        self._credentials = credentials
        self._expires_at: float | None = None

    def _get_credentials(self):
        if self._credentials is not None:
            return self._credentials
        try:
            import botocore.session
        except ImportError as exc:
            raise _missing_package("botocore", self.type) from exc
        session = botocore.session.get_session()
        credentials = session.get_credentials()
        if credentials is None:
            raise AuthError(
                "no AWS credentials found; configure the standard AWS credential "
                "environment or instance/task role (auth.secret_env is optional for sigv4)"
            )
        self._credentials = credentials
        expiry = getattr(credentials, "_expiry", None)
        if expiry is not None:
            try:
                self._expires_at = expiry.timestamp()
            except Exception:
                self._expires_at = None
        return credentials

    def refresh_credentials(self) -> bool:
        self._credentials = None
        self._expires_at = None
        try:
            self._get_credentials()
            self._configured_at = time.time()
            self._last_error = None
            return True
        except AuthError as exc:
            self._last_error = str(exc)
            return False

    def headers(self, method: str, url: str, *, body: bytes = b"",
                region: str = "", service: str = "") -> dict[str, str]:
        try:
            from botocore.auth import SigV4Auth
            from botocore.awsrequest import AWSRequest
        except ImportError as exc:
            raise _missing_package("botocore", self.type) from exc
        sign_region = region or self.region
        if not sign_region:
            raise AuthError("sigv4 requires a region (provider.region or AWS_REGION)")
        request = AWSRequest(method=method.upper(), url=url, data=body, headers={})
        # A new SigV4Auth object per call guarantees a fresh signature and
        # a fresh X-Amz-Date, even for two identical payloads.
        SigV4Auth(self._get_credentials(), service or self.service, sign_region).add_auth(request)
        return {str(key): str(value) for key, value in request.headers.items()}

    def status(self) -> dict[str, Any]:
        configured = self._credentials is not None or bool(
            self._env("AWS_ACCESS_KEY_ID") or self._env("AWS_PROFILE")
            or self._env("AWS_WEB_IDENTITY_TOKEN_FILE")
        )
        return {
            "type": self.type,
            "secret_env": self.secret_env,
            "configured": configured,
            "region": self.region,
            "service": self.service,
            "expires_at": self._expires_at,
            "last_error": self._last_error,
        }


class AzureKey(AuthStrategy):
    """Azure ML endpoint key sent as ``Authorization: Bearer <key>``."""

    type = "azure_key"

    def __init__(self, secret_env: str, *, header: str = "Authorization",
                 scheme: str = "Bearer",
                 environ: Mapping[str, str] | None = None):
        super().__init__(secret_env, environ=environ)
        self.header = header or "Authorization"
        self.scheme = scheme if scheme is not None else "Bearer"

    def headers(self, method: str, url: str, *, body: bytes = b"",
                region: str = "", service: str = "") -> dict[str, str]:
        key = self._secret()
        value = f"{self.scheme} {key}".strip() if self.scheme else key
        if self._configured_at is None:
            self._configured_at = time.time()
        return {self.header: value}


class AzureEntra(AuthStrategy):
    """Microsoft Entra ID token from ``azure-identity`` (managed identity etc.)."""

    type = "azure_entra"

    def __init__(self, secret_env: str = "", *,
                 scope: str = "https://ml.azure.com/.default",
                 credential: Any = None,
                 environ: Mapping[str, str] | None = None):
        super().__init__(secret_env, environ=environ)
        self.scope = scope or "https://ml.azure.com/.default"
        self._credential = credential
        self._expires_on: float | None = None

    def _get_credential(self):
        if self._credential is not None:
            return self._credential
        try:
            from azure.identity import DefaultAzureCredential
        except ImportError as exc:
            raise _missing_package("azure-identity", self.type) from exc
        self._credential = DefaultAzureCredential()
        return self._credential

    def headers(self, method: str, url: str, *, body: bytes = b"",
                region: str = "", service: str = "") -> dict[str, str]:
        try:
            token = self._get_credential().get_token(self.scope)
        except AuthError:
            raise
        except Exception as exc:
            raise AuthError(
                f"azure-identity could not acquire a token: {exc.__class__.__name__}"
            ) from exc
        value = str(getattr(token, "token", "") or "").strip()
        if not value:
            raise AuthError("azure-identity returned an empty token")
        expires_on = getattr(token, "expires_on", None)
        try:
            self._expires_on = float(expires_on) if expires_on is not None else None
        except (TypeError, ValueError):
            self._expires_on = None
        self._configured_at = time.time()
        return {"Authorization": f"Bearer {value}"}

    def refresh_credentials(self) -> bool:
        try:
            self.headers("POST", "")
            self._last_error = None
            return True
        except AuthError as exc:
            self._last_error = str(exc)
            return False

    def status(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "secret_env": self.secret_env,
            "configured": self._credential is not None or not self.secret_env,
            "scope": self.scope,
            "expires_at": self._expires_on,
            "last_error": self._last_error,
        }


class GoogleServiceAccount(AuthStrategy):
    """Google service-account credentials via ``google-auth``.

    ``secret_env`` may name an environment variable that contains either the
    service-account JSON or a path to the JSON file. When it is empty, Google
    Application Default Credentials are used (for example from a GCE/GKE
    metadata server or workload identity).
    """

    type = "google_service_account"

    def __init__(self, secret_env: str = "", *,
                 scopes: tuple[str, ...] = ("https://www.googleapis.com/auth/cloud-platform",),
                 credentials: Any = None,
                 environ: Mapping[str, str] | None = None):
        super().__init__(secret_env, environ=environ)
        self.scopes = tuple(scopes)
        self._credentials = credentials
        self._expires_at: float | None = None

    def _get_credentials(self):
        if self._credentials is not None:
            return self._credentials
        try:
            from google.oauth2 import service_account
        except ImportError as exc:
            raise _missing_package("google-auth", self.type) from exc
        raw = self._env(self.secret_env) if self.secret_env else ""
        if raw:
            path = Path(raw)
            try:
                is_file = path.is_file()
            except OSError:
                is_file = False
            if is_file:
                self._credentials = service_account.Credentials.from_service_account_file(
                    str(path), scopes=self.scopes
                )
                return self._credentials
            try:
                info = json.loads(raw)
            except ValueError as exc:
                raise AuthError(
                    f"environment variable {self.secret_env} must contain service-account "
                    "JSON or a path to it"
                ) from exc
            self._credentials = service_account.Credentials.from_service_account_info(
                info, scopes=self.scopes
            )
            return self._credentials
        try:
            import google.auth
        except ImportError as exc:
            raise _missing_package("google-auth", self.type) from exc
        credentials, _project = google.auth.default(scopes=list(self.scopes))
        self._credentials = credentials
        return self._credentials

    def headers(self, method: str, url: str, *, body: bytes = b"",
                region: str = "", service: str = "") -> dict[str, str]:
        credentials = self._get_credentials()
        if not getattr(credentials, "valid", True) or not getattr(credentials, "token", None):
            try:
                from google.auth.transport.requests import Request
            except ImportError as exc:
                raise _missing_package("google-auth", self.type) from exc
            try:
                credentials.refresh(Request())
            except Exception as exc:
                raise AuthError(
                    f"google-auth refresh failed: {exc.__class__.__name__}"
                ) from exc
        token = str(getattr(credentials, "token", "") or "").strip()
        if not token:
            raise AuthError("google-auth returned an empty token")
        expiry = getattr(credentials, "expiry", None)
        if expiry is not None:
            try:
                self._expires_at = expiry.timestamp()
            except Exception:
                self._expires_at = None
        self._configured_at = time.time()
        return {"Authorization": f"Bearer {token}"}

    def refresh_credentials(self) -> bool:
        if self._credentials is not None and hasattr(self._credentials, "refresh"):
            try:
                from google.auth.transport.requests import Request
            except ImportError as exc:
                self._last_error = _missing_package("google-auth", self.type).args[0]
                return False
            try:
                self._credentials.refresh(Request())
            except Exception as exc:
                self._last_error = f"google-auth refresh failed: {exc.__class__.__name__}"
                return False
        try:
            self.headers("POST", "")
            self._last_error = None
            return True
        except AuthError as exc:
            self._last_error = str(exc)
            return False

    def status(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "secret_env": self.secret_env,
            "configured": self._credentials is not None or not self.secret_env,
            "scopes": list(self.scopes),
            "expires_at": self._expires_at,
            "last_error": self._last_error,
        }


def make_auth_strategy(auth: Any, *, provider_region: str = "",
                       environ: Mapping[str, str] | None = None,
                       credential: Any = None, session: Any = None) -> AuthStrategy:
    """Build an auth strategy from a registry ``AuthConfig`` (or mapping)."""
    auth_type = str(getattr(auth, "type", None) or (auth or {}).get("type") or "").strip()
    secret_env = str(getattr(auth, "secret_env", None) or (auth or {}).get("secret_env") or "").strip()
    if hasattr(auth, "header"):
        header = auth.header
        scheme = auth.scheme
        token_url = auth.token_url
        client_id_env = auth.client_id_env
        client_secret_env = auth.client_secret_env
        scope = auth.scope
        service = getattr(auth, "service", "")
    else:
        data = auth if isinstance(auth, Mapping) else {}
        header = str(data.get("header") or "")
        scheme = str(data.get("scheme") or "")
        token_url = str(data.get("token_url") or "")
        client_id_env = str(data.get("client_id_env") or "")
        client_secret_env = str(data.get("client_secret_env") or "")
        scope = str(data.get("scope") or "")
        service = str(data.get("service") or "")

    if auth_type == StaticToken.type:
        return StaticToken(secret_env, header=header or "X-API-Token",
                           scheme=scheme, environ=environ)
    if auth_type == Bearer.type:
        return Bearer(secret_env, scheme=scheme or "Bearer", token_url=token_url,
                      client_id_env=client_id_env, client_secret_env=client_secret_env,
                      scope=scope, environ=environ, session=session)
    if auth_type == SigV4.type:
        return SigV4(secret_env, region=provider_region or scope,
                     service=service or "sagemaker", credentials=credential,
                     environ=environ)
    if auth_type == AzureKey.type:
        return AzureKey(secret_env, header=header or "Authorization",
                        scheme=scheme if scheme else "Bearer", environ=environ)
    if auth_type == AzureEntra.type:
        return AzureEntra(secret_env, scope=scope or "https://ml.azure.com/.default",
                          credential=credential, environ=environ)
    if auth_type == GoogleServiceAccount.type:
        scopes = tuple(scope.split()) if scope else (
            "https://www.googleapis.com/auth/cloud-platform",
        )
        return GoogleServiceAccount(secret_env, scopes=scopes,
                                    credentials=credential, environ=environ)
    raise AuthError(f"unsupported auth type: {auth_type!r}")

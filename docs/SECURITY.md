# Security notes

This file covers the Phase 7 provider registry and the deployment choices that
surround it. It does not turn the project into a certified security product.
Every claim below is about the code in this repository, not about a real cloud
tenant or a physical installation.

## Credential references, not credentials

- `providers.yaml` may contain only `auth.secret_env` (and optional `*_env`
  fields). These are **environment variable names**.
- The loader rejects inline secrets anywhere in a provider block, including
  `token`, `api_key`, `password`, `client_secret`, `secret_key`,
  `private_key`, `authorization`, and credentials embedded in a URL
  (`https://user:password@host/...`).
- The public registry view (`GET /api/providers`, the dashboard screen) returns
  the environment variable **name** and a `configured` boolean. It never returns
  the value, and it never returns a token, signature, private key or password.
- The dashboard and API are not secret stores. Adding a provider writes only the
  name to `providers.yaml`; set the value out of band in the process or
  orchestrator environment.
- `.env` is gitignored. `providers.yaml` is safe to commit because it cannot
  contain a value.

## Logging and errors

- Auth strategies do not include a secret in an exception, `repr` or `status()`.
  Errors name the environment variable, not its value.
- The router logs only the provider id and HTTP status for an auth failure. It
  does not log request headers, signatures, response bodies or tokens.
- Adapter failures report a status code and a short kind (`auth_failure`,
  `rate_limited`, `task_id_mismatch`, `timeout`, ...), not the response body,
  which could echo a credential from a misconfigured upstream.
- The dashboard's token gate compares `X-API-Token` in constant time and never
  echoes it in a response or page.

## Rotation

| Auth type | Rotation |
|---|---|
| `static_token` / `azure_key` | Set the environment variable to the new value and restart the process. Delete the old token at the provider after a successful test connection. |
| `bearer` with `token_url` | Use the dashboard **Refresh credentials** (or call `POST /api/providers/{id}/refresh`) to run the OAuth2 client-credentials grant. The new token stays in memory. |
| `bearer` without `token_url` | Replace the environment variable and restart/refresh so the next request re-reads it. |
| `sigv4` | Prefer short-lived role credentials. If static keys are unavoidable, rotate them at AWS and update the process environment; never keep a key in `providers.yaml`. |
| `azure_entra` | Rotate the identity or federated credential in Entra. The adapter obtains a fresh token from `azure-identity`; restart after changing the identity. |
| `google_service_account` | Prefer Workload Identity / ADC. Rotate the service-account key or binding and restart; if a JSON file is used, replace the file and restart. |

After rotation, run **Test connection**. A `401`/`403` means the old value is
still in the environment or the role/identity lost its permission.

## Auth failures

`401` and `403` are classified as `AUTH_FAILURE`, not a transient provider
error. The router emits a critical `auth_failure` telemetry event and opens that
provider's circuit immediately, so subsequent tasks do not hammer the endpoint
with the same bad credential. This is intentional: a bad credential will not
heal by retrying. Fix the credential reference or rotate it, then let the
circuit half-open or restart.

`429` is rate limiting, not an auth failure. The router applies a bounded
backoff before failover. `5xx` and timeouts keep the existing circuit-breaker
behavior.

## Least privilege

Use the smallest role that can invoke the one endpoint:

- **AWS**: `sagemaker:InvokeEndpoint` on the specific endpoint ARN. No
  `sagemaker:*`, no resource wildcard.
- **Azure ML**: the endpoint `score` action for the specific endpoint, assigned
  to a managed identity. Prefer `azure_entra` over a shared endpoint key.
- **Vertex AI**: `aiplatform.endpoints.predict` on the specific endpoint or a
  narrow custom role, not project-wide `roles/aiplatform.user`.
- **edgegrip_http**: one token per edge/server pair, stored in the environment,
  rotated on a schedule and after any suspected leak.

Provider-side credentials should not be reusable for model deployment,
endpoint deletion, data access or IAM changes.

## TLS and mTLS

- Use `https://` for every remote provider. `requests` verifies the system trust
  store by default; do not disable verification in a production deployment.
- Tailscale (recommended for the office server) provides WireGuard encryption
  and identity-based ACLs without exposing a port to the public internet.
  `tailscale serve --bg 8001` gives the office server an HTTPS tailnet name.
- **Plain port forwarding is discouraged**: no edge-to-server ACL, public
  scanner traffic, easy to end up with a token in a URL or a disabled
  certificate check. If it is unavoidable, allowlist the edge address and
  terminate TLS at a reverse proxy.
- mTLS is not implemented in the edgegrip adapter. If you need it, terminate
  mTLS at a reverse proxy in front of the inference server and keep the client
  certificate and key outside this repository. The provider adapters do not
  store or log certificates.
- Do not expose the dashboard beyond loopback without `--allow-remote` and a
  strong `API_TOKEN`; the dashboard has no user accounts or per-user roles.

## File and process handling

- The registry file is written atomically (temporary file then rename). It
  contains no secrets, so a backup is low risk.
- The file has no multi-writer lock. Two dashboards editing the same file will
  produce last-write-wins; run one management UI per registry.
- Secrets in environment variables are visible to other processes with the
  same OS account and to crash dumps. Prefer a managed identity or a secrets
  manager that injects the value at process start.
- The dashboard's provider API is protected by the same `API_TOKEN` gate as the
  rest of `/api/` when a token is configured. On loopback with no token it is
  unauthenticated by design; do not bind it to a shared host that way.

## Known gaps

- No secrets-manager integration is included. Values come from environment
  variables or the provider's identity chain.
- No mTLS client-certificate support is built in.
- The SigV4, Azure and Google paths were tested with fake credentials and local
  fake servers, not against live accounts. IAM policies and managed-identity
  assignments in this document are guidance, not verified tenant state.
- No audit trail of who changed `providers.yaml`; only the file's own
  permissions and your deployment tooling provide that.

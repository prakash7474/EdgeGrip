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

## Phase 10 — fleet SSH and deploys

### SSH keys and host identity

- Authentication is key-based only. A machine record stores a **key path** or
  uses the ambient `ssh-agent`; the console never opens, copies, stores or logs
  key contents and has no passphrase field. Unlock a protected key in the agent
  before using it.
- `ssh` runs with `BatchMode=yes`, `StrictHostKeyChecking=yes`, a dedicated
  `logs/fleet/known_hosts`, and `GlobalKnownHostsFile=/dev/null`.
- First contact is not trusted. The API returns `fingerprint_required` and the
  UI shows the SHA256 fingerprint; nothing is written to known-hosts until the
  operator confirms. A mismatch or a changed key is refused with
  `fingerprint_mismatch` / `host_key_changed`, and the saved entry is kept.
- The known-hosts file and local token files are created with mode 0600 under
  `logs/fleet/`, which is not committed.

### Remote commands

- There is no free-form command endpoint. Every remote action is a named step
  from `edgegrip/fleet/steps.py` with a fixed template; unknown step IDs and
  unknown parameter keys are rejected.
- Parameters are validated by type/pattern (digest-pinned image, container
  name, port 1024–65535, absolute env path, boolean GPU) and shell-quoted.
  Notes, region and other free text never reach a command.
- The API token is generated with `secrets.token_urlsafe(32)`, written over SSH
  **stdin** to `umask 077; cat > <env>` (0600), and passed to the container with
  `--env-file`; it is never an argument in `ps`, a response, an error message or
  an audit entry.

### Execution controls

- One non-blocking lock per machine covers monitoring, connection tests,
  deploy, rollback and stop. A second action gets `409 machine_busy`.
- Every step has a timeout; cancellation is checked between steps and the job
  reports `cancelled`. Read-only monitoring retries are bounded; deploy steps do
  not retry blindly.
- Every write is already covered by the Phase 9 middleware (Host, Origin, CSRF,
  read-only, `ui_audit.jsonl`). In addition, each deploy step appends
  `fleet.deploy.step` with the machine and step ID, never output.
- Deploy, rollback, stop and remove require `confirm=true`; the API refuses
  without it even for non-browser clients.

### Network exposure

- The deploy publishes `-p <port>:8001` so the console can reach the container.
  Phase 5a has no TLS, so the API token and test image cross this hop in clear
  text. Restrict ports 22 and 8001 to your own address (the Prepare VM script
  includes commented `ufw` examples) and use non-sensitive test images.
- HTTP checks set `trust_env = False` so ambient proxy settings cannot redirect
  a fleet check.
- The browser only talks to the console origin; there are no CDN or external
  asset requests.

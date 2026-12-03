# Provider registry and adapters

Phase 7 replaces a bare comma-separated endpoint list with a validated
`providers.yaml` registry. It is opt-in:

- `PROVIDERS_CONFIG=providers.yaml python edgegrip.runtime.live_run.py ...` uses the registry.
- An embedded `Worker` uses it when `PROVIDERS_CONFIG` is set.
- Without `PROVIDERS_CONFIG`, Phase 1–6 behavior (including `ROUTER_ENDPOINTS`)
  is unchanged.

The provider management API and the dashboard **Provider registry** screen use
the same validator and never display a secret value.

## Schema

```yaml
version: 1
providers:
  - id: office-edge              # unique, letters/digits/._-
    type: edgegrip_http          # edgegrip_http | sagemaker | azureml | vertex
    url: https://edge.example.ts.net/predict
    auth:
      type: static_token         # see the auth matrix below
      secret_env: EDGEGRIP_TOKEN # an environment variable NAME, never a value
    tags: [local]                # local | cloud
    priority: 10                 # lower is a tie-breaker, not a hard preference
    region: office               # AWS region, Azure region or a label
    local_only_ok: true          # false for cloud-tagged providers
    cost_weight: 1.0             # multiplies EWMA for ordering (optional)
    health_url: https://edge.example.ts.net/health   # optional
    timeout: 10.0                # seconds (optional)
```

Validation rules enforced at startup and on every API write:

| Rule | Result |
|---|---|
| Unknown provider/auth field | rejected |
| Duplicate `id` | rejected |
| `url` not absolute `http(s)` | rejected |
| URL contains `user:password@` or a secret-like query parameter | rejected |
| Any inline secret key such as `token`, `api_key`, `password`, `client_secret`, `secret_key` | rejected |
| `*_env` field not shaped like an environment variable name | rejected |
| Tags outside `local`/`cloud`, or both tags at once | rejected |
| Cloud tag with `local_only_ok: true` | rejected |
| Auth type not valid for the provider type | rejected |

Secrets are read from the environment at request time. `auth.secret_env` is the
only credential field in the file; the public view returns the name and a
`configured` boolean, never the value.

### Auth matrix

| Provider `type` | Allowed `auth.type` | What is sent |
|---|---|---|
| `edgegrip_http` | `static_token`, `bearer` | `X-API-Token` or `Authorization: Bearer` |
| `sagemaker` | `sigv4` | Fresh AWS SigV4 headers per request (botocore) |
| `azureml` | `azure_key`, `azure_entra` | `Authorization: Bearer <key or Entra token>` |
| `vertex` | `google_service_account` | `Authorization: Bearer <Google token>` |

Optional auth fields: `header`, `scheme`, `region`, `service`, `scope`,
`token_url`, `client_id_env`, `client_secret_env`. OAuth2 client-credentials
refresh uses `token_url` plus the two env names. `sigv4`,
`azure_entra` and `google_service_account` may omit `secret_env` and use the
ambient credential chain (instance role, managed identity, ADC).

## Task id in the body

Managed services may strip custom headers. The adapters therefore send the task
id in the JSON body and require it in the response body:

- `edgegrip_http`: raw JPEG body plus `X-Task-Id`; the response JSON must echo
  `task_id` (the legacy server does).
- `sagemaker` / `azureml`: `{"image": "<base64>", "content_type": "image/jpeg",
  "task_id": "..."}`.
- `vertex`: `{"instances": [{"image_b64": "...", "content_type": "image/jpeg",
  "task_id": "..."}], "parameters": {}}`.

A response with a missing or different `task_id` is rejected
(`task_id_missing` / `task_id_mismatch`) and the router fails over.

## edgegrip_http (an office inference server)

```yaml
- id: office-edge
  type: edgegrip_http
  url: https://office-edge.tailnet-name.ts.net/predict
  auth:
    type: static_token
    secret_env: EDGEGRIP_OFFICE_TOKEN
  tags: [local]
  priority: 10
  region: office
  health_url: https://office-edge.tailnet-name.ts.net/health
```

On the office server:

1. Run the inference server on loopback only, with a long random token:
   `API_TOKEN=<random> python -m real_server --port 8001`.
2. Install Tailscale on the office server and the edge machine.
3. Join both to the tailnet and tag the server:
   `tailscale up --advertise-tags=tag:edge-server --ssh`.
4. Expose only the inference port to the tailnet:
   `tailscale serve --bg 8001` (prints the `https://<host>.<tailnet>.ts.net`
   URL). Check it with `tailscale serve status`.
5. Put the same token in the edge environment as `EDGEGRIP_OFFICE_TOKEN` and
   reference that name in `providers.yaml`.
6. Restrict the tailnet ACL so only the edge host may reach
   `tag:edge-server:8001`.

**Plain port forwarding is discouraged.** It exposes the service to the public
internet, gives no ACL between the edge and the server, makes credential
guessing and scanner traffic your problem, and usually ends with a token in a
URL or a disabled TLS check. If forwarding is unavoidable, allow only the edge's
fixed address, terminate TLS at a reverse proxy, and keep the token in the
environment.

## AWS SageMaker

```yaml
- id: aws-sagemaker
  type: sagemaker
  url: https://runtime.sagemaker.us-east-1.amazonaws.com/endpoints/prod-endpoint/invocations
  auth: {type: sigv4}
  tags: [cloud]
  local_only_ok: false
  region: us-east-1
  cost_weight: 2.0
```

`url` is the full `InvokeEndpoint` URL. `config.region` is the signing region.
Credentials come from the standard AWS chain (preferred: an instance role or
task role; otherwise `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` in the
process environment). SigV4 is recomputed for every request.

Least-privilege IAM policy:

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Action": "sagemaker:InvokeEndpoint",
    "Resource": "arn:aws:sagemaker:us-east-1:123456789012:endpoint/prod-endpoint"
  }]
}
```

Do not grant `sagemaker:*` or use `"Resource": "*"`. The endpoint container must
return the body contract above (base64 image in, `label`, optional `confidence`,
and the echoed `task_id` out).

## Azure ML

```yaml
- id: azure-ml
  type: azureml
  url: https://prod-endpoint.eastus.inference.ml.azure.com/score
  auth: {type: azure_entra, scope: "https://ml.azure.com/.default"}
  tags: [cloud]
  local_only_ok: false
  region: eastus
```

Use `azure_entra` with a managed identity (or an `az login` developer identity)
where possible. `azure_key` exists for online-endpoint key auth and reads the
key from its `secret_env`, but keys are long-lived and shared; prefer Entra.

Least privilege: assign the identity only the `score` action on the endpoint
scope. The built-in `AzureML Data Scientist` role is broad; a custom role with
`Microsoft.MachineLearningServices/workspaces/onlineEndpoints/score/action` is
narrower. Example:

```bash
az role definition create --role-definition '{
  "Name": "EdgeGrip Endpoint Scorer",
  "Actions": ["Microsoft.MachineLearningServices/workspaces/onlineEndpoints/score/action"],
  "AssignableScopes": ["/subscriptions/<sub>/resourceGroups/<rg>"]
}'
az role assignment create --assignee <identity-principal-id> \
  --role "EdgeGrip Endpoint Scorer" \
  --scope <endpoint-resource-id>
```

The deployed scoring script must accept the JSON body and echo `task_id`.

## Google Vertex AI

```yaml
- id: gcp-vertex
  type: vertex
  url: https://us-central1-aiplatform.googleapis.com/v1/projects/PROJECT/locations/us-central1/endpoints/ENDPOINT_ID:predict
  auth:
    type: google_service_account
    secret_env: GOOGLE_APPLICATION_CREDENTIALS
  tags: [cloud]
  local_only_ok: false
  region: us-central1
```

Prefer Workload Identity / ADC with no `secret_env`. If a key file is
unavoidable, point `secret_env` at an environment variable whose value is the
JSON or a path to it, and keep that file out of the repository.

Least privilege: grant the service account a custom role containing only
`aiplatform.endpoints.predict` on the endpoint, rather than project-wide
`roles/aiplatform.user`. The endpoint container receives the `instances` body
above and must return the task id.

## Router policy

- Healthy **local** providers are tried before cloud edgegrip.providers.
- Within a group, ordering is `EWMA latency × cost_weight`, then `priority`,
  then declaration order.
- Tasks marked `local_only` (for example
  `{"task_id": "...", "local_only": true}`) exclude every `cloud`-tagged
  provider before any request is made. If no local provider is healthy, the
  router returns a failed result with `decision="safe_default"`; it does not
  fall back to cloud.
- `401`/`403` are classified as `AUTH_FAILURE`, logged as an alert, and open
  the provider circuit immediately. Do not loop on a bad credential; rotate it
  and refresh or restart.
- `429` backs off before failover (bounded by the task deadline). `5xx` and
  timeouts use the existing circuit-breaker/failover path.

## Credential handling and rotation

1. Store values only in the process/orchestrator environment or a managed
   identity. `providers.yaml` contains environment variable names.
2. Rotate by writing the new value to the same environment variable and
   restarting the process (or using the dashboard's **Refresh credentials** for
   `bearer` with a token endpoint). For AWS, prefer role credentials; for
   Azure/GCP, prefer managed/workload identity over static keys.
3. Remove the old credential at the provider after the new one is confirmed.
4. `401`/`403` after rotation is your signal that the old value is still
   deployed. Check the `auth` block in the API/UI (names and statuses only) and
   the provider-side audit log.

See [SECURITY.md](SECURITY.md) for TLS/mTLS and broader deployment rules.

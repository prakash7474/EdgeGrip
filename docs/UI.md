# EdgeGrip web console

The console is one FastAPI page with plain HTML, CSS and JavaScript, served
from `python -m ui`. It needs no CDN, build step, Docker, cloud account or
hardware in demo mode. Charts are drawn with canvas.

**Status: milestones 1–2 are built** — app shell, Home, Providers, Models and
Decisions. Decision tree, Savings, Routing, Runs and faults, and Evidence are
visible in the navigation but marked `soon`; they are placeholders, not working
features. Milestones 3–4 will fill them in.

## Start

```bash
# Demo: synthetic data, no camera/broker/Docker/cloud
python -m ui --demo --port 8080

# Read existing logs/live artifacts, SQLite files and providers.yaml
python -m ui --port 8080

# View-only: every POST/PUT/DELETE is refused
python -m ui --read-only --port 8080

# Non-loopback bind: flag + token + accepted Host name
export API_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
python -m ui --host 0.0.0.0 --allow-remote \
  --allowed-host edge-console.local --port 8080
```

The default bind is `127.0.0.1:8080`. A non-loopback bind is refused without
`--allow-remote` **and** `API_TOKEN`. `--allowed-host` is required when the bind
is a wildcard, because the console validates the Host header (DNS rebinding).
The token is checked against `X-API-Token` on `/api/*` and `/stream/*` and is
never rendered or logged. Static assets and `/` are public but reveal no run
data.

## Layout

- One left navigation: Home, Providers, Models, Decisions, Decision tree,
  Savings, Routing, Runs and faults, Evidence.
- One task per screen. Every screen shows `environment: …` and, in demo,
  a `SYNTHETIC` badge plus the fixed banner
  `SIMULATED DATA - NOT A MEASUREMENT`.
- Status is always icon + text + colour (● healthy, ▲ degraded, ■ failed,
  ? unknown), never colour alone.
- Keyboard: skip link, native `<dialog>` for confirmations and the detail
  drawer, focus-visible outlines, table rows focusable with Enter/Space, and
  `1`/`2`/`3` label the selected decision.
- Terms such as EWMA, circuit, pinned version, hash verification and outbox
  depth have plain-language tooltips.

Every number names its source:

| Value | Source |
|---|---|
| broker | TCP connect to `MQTT_BROKER_HOST:MQTT_BROKER_PORT` |
| providers / counts | run artifacts under `logs/live/<run>/` |
| latency p50/p95/p99 | that run's `latency.csv` |
| model pins/hashes | `models/manifest.json` (or `MODEL_REGISTRY_PATH`) and its artifact files |
| decisions | the `decision_log` SQLite file, opened read-only |
| checklist | the same live values above; it reuses the API responses |

If a source is missing, the response is `insufficient_data: true` with a
`reason` and a `next_step`. The UI prints “insufficient data” and the next step,
never `0` or a guessed value. An empty but valid decision log says “No decisions
recorded yet” rather than inventing a progress percentage.

## Screens (milestones 1–2)

**Home.** A five-item checklist driven by real checks: broker reachable, at
least one healthy provider, model version pinned, test run done, results
recorded. Each item has a link or a one-click action (in demo, a 10-second
smoke run). Below it: broker state, outbox depth, counts, latency
p50/p95/p99 and a canvas chart, the provider cards, the latest frame and the
temporary live controls.

**Providers.** Table of health, EWMA latency, circuit state, auth status
(configured/missing environment variable), local/cloud tag and model version.
Add/edit uses a two-step wizard (basics, then auth/behaviour) and only accepts
an environment variable **name** as the secret. Test connection calls the
existing adapter. Remove asks for confirmation. The API requires
`?confirm=true` too.

**Models.** Registry grouped by model, with the pinned version, available
versions, SHA-256 verification of the artifact (`verified`, `mismatch`,
`artifact missing`, `not checked`) and provider version matches. Rollback opens
a confirmation dialog listing target versions and moves the pin through
`ModelRegistry.rollback()` + `save()`.

**Decisions.** Search by task id/action/explanation, filter by decider, outcome,
action and time range. The table shows time, task, decider, action, confidence,
outcome, tokens and cost. The provider column says `not recorded` because the
Phase 8 `decision_log` has no provider column; that filter is deliberately
absent rather than faked. Selecting a row opens a drawer with features,
explanation, gate result, tree/leaf, tokens, cost and audit flags. The progress
bar counts labelled (`success`/`fail`) against total, and `1`/`2`/`3` or the
drawer buttons label the task through `DecisionLog.set_outcome()`.

## Demo mode

`--demo` builds deterministic state in memory: three providers (healthy,
degraded, failed), synthetic latency/events/actuation, a painted frame, two
models with pins and version matches, and 36 synthetic decisions. Demo provider
writes stay in memory and never touch the real `providers.yaml`.

Every demo response carries:

```json
{
  "demo": true,
  "synthetic": true,
  "banner": "SIMULATED DATA - NOT A MEASUREMENT"
}
```

The server inserts the banner into the HTML as well, so it is visible before the
first JavaScript request completes. The banner is not an image annotation, and
demo numbers are not measurements.

## Security

State-changing endpoints are protected even on localhost:

- **Host validation** on every request. Only loopback names, `testserver` (for
  the in-process tests) and `--allowed-host` values are accepted; anything else
  gets HTTP 400.
- **Origin validation** for unsafe methods: a present `Origin` must be http(s)
  and resolve to an allowed host.
- **CSRF token** from `GET /api/session`, sent as `X-CSRF-Token`. The CLI runs
  with `csrf_mode="always"`; `create_app()` defaults to enforcing it for
  requests that carry a browser `Origin`/`Sec-Fetch-*` header, which keeps
  non-browser local scripts (and the older Phase 7 tests) working. A request
  with no browser headers cannot be CSRF-ed, so this is the effective browser
  boundary.
- **Read-only mode** (`--read-only`) refuses every unsafe method before the
  handler runs.
- **Confirmation** is required in the UI for switching the tree to live
  (milestone 3), rolling back a model, deleting a provider and enabling a mock
  fault. Rollback and mock faults require `confirm` on every client. A browser
  (a request carrying `Origin`/`Sec-Fetch-*`) must also send `confirm=true` to
  delete a provider; older scripts that send no browser headers keep working
  and are audited.
- **Audit log**: every write attempt, including refused ones, is appended to
  `logs/ui/ui_audit.jsonl` as `{ts, action, target, result}`. No request body is
  written, so a secret cannot leak into it.
- **Validation errors** return only `loc`, `msg` and `type`; Pydantic's default
  echoed input is removed so a pasted secret is not reflected.
- **Secrets** are never returned: provider payloads contain `secret_env` (a
  name) and `configured` (a boolean). A pasted value is rejected. No secret is
  written to a response, error, log line or audit entry.
- **No shell commands.** Run parameters are typed and range-checked; the child
  is started with a fixed argument vector and `shell=False`.

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/session` | demo/environment/read-only flags, CSRF token |
| GET | `/api/home` | checklist + live status with sources |
| GET | `/api/models` | pins, versions, hash status, provider matches |
| POST | `/api/models/{id}/rollback` | confirmed pin rollback |
| GET | `/api/decisions` | filters, rows, labelled progress |
| POST | `/api/decisions/{task_id}/outcome` | label `success`/`fail`/`unknown` |
| GET | `/api/providers` | sanitized registry + auth status |
| POST/PUT/DELETE | `/api/providers[/{id}]` | add/edit/remove (a browser must confirm deletion) |
| POST | `/api/providers/{id}/test` | test connection and auth |
| GET | `/api/providers/{id}/health` | run and cache a health check |
| POST | `/api/providers/{id}/refresh` | refresh managed credentials |
| GET | `/api/state`, `/api/latency`, `/api/events`, `/api/actuation` | Phase 7/8 read-only data |
| GET | `/stream/frame` | one JPEG at low fps, with overlay |
| POST | `/api/run/start`, `/api/run/stop` | validated live-run control |
| POST | `/api/mock/{provider}/{fail\|slow\|reset}` | local mock control, confirmation required |
| POST | `/api/stop` | software actuator stop, **not an emergency stop** |

## Tests

```bash
python -m pytest tests/phase9 -q
# 13 passed, 1 skipped
```

The phase 9 tests start Uvicorn in-process on a loopback port and use
`urllib`, so they need no browser. They cover the API contracts, the checklist,
provider CRUD and audit, CSRF/Origin/Host rejection, read-only mode, model
rollback, decision filters and labelling, missing-data states, demo banners and
secret hygiene.

## What was not verified

- A real browser session: Playwright is not installed, so both screenshot tests
  skip. The HTML/JS was exercised only through its APIs and the demo page.
- A live camera feed, real providers, a Docker broker or a real run from this
  console. The tests use demo data and temporary fixtures.
- Milestones 3–4: tree mode, audit rate/drift/retrain, savings, routing/replay,
  run history/fault drills and the evidence page. The navigation marks them
  `soon`; they are not implemented yet.
- Per-provider model versions on live data: `providers.yaml` does not carry a
  model version, so the live screen reports `version not recorded`.
- That the software stop cuts servo power. It is a software stop and remains
  explicitly **not an emergency stop**.

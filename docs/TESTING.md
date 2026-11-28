# Testing

Tests are split into nine tiers. Only the offline tiers run without Docker,
credentials, hardware, a webcam or a model download.

## 1. Offline tier

This is the default suite. `tests/conftest.py` starts the deterministic mock
inference server in a background Uvicorn thread on a free loopback port, so no
external service is needed.

Windows PowerShell (executed in this workspace):

```powershell
python -m venv .venv
python -m pip install -r requirements.txt
Copy-Item .env.example .env
$env:SKIP_PHASE2_DOCKER_TESTS = "1"
python -m pytest -q
```

Bash/macOS/Linux:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
SKIP_PHASE2_DOCKER_TESTS=1 python -m pytest -q
```

`SKIP_PHASE2_DOCKER_TESTS=1` skips the six Phase 2 broker tests and the Phase 3
broker integration test cleanly. The real-model, hardware-gated and optional
PyBullet tests also skip.

To exclude the large-download and optional simulation markers explicitly:

```bash
python -m pytest -q -m "not real_model and not pybullet"
```

Check the README test table against collected tests:

```bash
python -m scripts.check_docs
```

Current offline result in this workspace (Windows 11, Python 3.14.5):

```text
173 passed, 21 skipped
```

Skipped: 4 real-model tests, 6 Phase 2 broker tests, 1 Phase 3 broker test,
2 Phase 5b hardware-gated tests, 1 optional PyBullet test, 1 Phase 6 webcam
test, 1 Phase 7 real-account smoke test, 3 Phase 8 real-VLM/token/outcome
tests and 2 optional Playwright screenshot tests (dashboard and console).

## 2. Broker tier (Docker)

This tier needs Docker with the Compose plugin. It starts Mosquitto from
`docker-compose.yml` and runs the Phase 2 broker tests and the Phase 3
worker/router/outbox integration test. Phase 2 tests need the mock inference
server on port 8000.

```bash
docker compose up -d

python -m mock_server --port 8000 &
MOCK_PID=$!
for i in $(seq 1 30); do
  curl -sf http://127.0.0.1:8000/health && break
  sleep 1
done

python -m pytest tests/phase2 tests/phase3 -q -m "not real_model and not pybullet"

kill "$MOCK_PID"
docker compose down
```

Use the broker tier without `SKIP_PHASE2_DOCKER_TESTS`; leave the variable
unset. These commands were not run in this workspace because the Docker daemon
was unavailable. The GitHub Actions workflow runs them on every push and pull
request.

## 3. Real-model tier

This tier downloads and runs `PekingU/rtdetr_r18vd` through `real_server`. It is
large and slow, so it is opt-in and marked `real_model`.

```bash
pip install -r requirements-real.txt
python -m real_server --port 8001

# in another shell
export REAL_ENDPOINT=http://127.0.0.1:8001/predict
export RUN_REAL_MODEL=1
python -m pytest tests/test_real_model.py -q
```

PowerShell:

```powershell
$env:REAL_ENDPOINT = "http://127.0.0.1:8001/predict"
$env:RUN_REAL_MODEL = "1"
python -m pytest tests/test_real_model.py -q
```

Without `RUN_REAL_MODEL=1`, all four tests skip. The real-model benchmark in
[measurements.md](measurements.md) records 0 completed requests: the server did
not start in this environment, so no real inference latency is claimed.

## 4. Phase 6 dataset and training tier

This tier is manual because it needs a webcam, physical parts and (for a real
run) a GPU. The offline suite covers the split logic and the classification
serving contract with a fake classifier; it does not collect photos or train a
model.

Capture one class at a time. The tool writes `data/<class>/<session>_<n>.jpg`
and prints live per-class counts. `data/` is gitignored.

```bash
python tools/capture_dataset.py bolt session01
python tools/capture_dataset.py nut session02
```

Split by session, not by random file. This fails on duplicate paths, a session
in two splits, a class below the minimum, or fewer than three sessions/class.

```bash
python tools/split_dataset.py --data-dir data --manifest data/manifest.csv
```

Train on a free Colab/Kaggle GPU, or use `--smoke` for a CPU-only plumbing
check. Training writes `metrics.csv` and `best/`; it never reads the test split.

```bash
pip install -r requirements-training.txt
python -m training.train --config config/train.classification.json --smoke
python -m training.train --config config/train.classification.json
```

Evaluate the locked test set once and write the model card:

```bash
python -m training.evaluate \
  --checkpoint training/runs/classifier/best \
  --manifest data/manifest.csv --data-dir data
```

`docs/model_card.md` is a template until this command runs. The repository
contains no captured dataset, no checkpoint and no accuracy number.

To exercise classification serving manually:

```bash
TASK=classification MODEL_ID=microsoft/resnet-18 \
  API_TOKEN=replace-with-a-real-token python -m real_server --port 8001

curl -s -X POST --data-binary @images/cat.jpg \
  -H 'Content-Type: image/jpeg' \
  -H 'X-API-Token: replace-with-a-real-token' \
  -H 'X-Task-Id: manual-1' \
  http://127.0.0.1:8001/predict
```

A top score below `CLASSIFICATION_THRESHOLD` (default `0.5`) returns
`"prediction": "unknown"`. Load `config/policy.classification.example.json`
through `ACTUATION_POLICY_PATH` to map the example labels; its default is
`hold`.

## 5. Dashboard tier (offline)

The dashboard tests start the FastAPI app with the deterministic demo source.
They need no browser, camera, broker or network. They cover the API shapes for
state, latency, events, actuation and frames; the exact demo banner; token
gating and token absence from bodies/logs; loopback default and remote-bind
refusal; validated run parameters and unknown-field rejection; mock-fault
confirmation and non-mock refusal; and the software-stop label.

```bash
python -m pytest tests/test_ui_dashboard.py tests/test_ui_live_source.py -q
# 13 passed, 1 skipped
python -m ui --demo --port 8080
```

`tests/test_ui_live_source.py` writes a temporary SQLite/CSV/JSONL run snapshot
and checks the read-only parser. It does not start a real live run.

The optional Playwright screenshot test skips when the package is absent:

```bash
pip install playwright
python -m playwright install chromium
python -m pytest tests/test_ui_dashboard.py -q
```

A real demo screenshot was captured in this workspace with headless Chrome at
`docs/screenshots/dashboard-demo.png`; it is demo data, not a measurement.

## 6. Provider registry and adapters tier (offline)

These tests need no cloud account, Docker or network beyond loopback. They
start local fake providers with `http.server` and check the request headers,
the JSON/body contract and the task-id echo.

```bash
python -m pytest tests/phase7 -q
# 38 passed, 1 skipped
```

The covered cases: schema validation and inline-secret rejection; static token,
bearer, Azure key, Entra (fake credential), Google service account (fake
credential) and SigV4 headers; SigV4 signature regeneration per request;
task-id mismatch/missing rejection; `local_only` never reaching cloud; 401/403
as AUTH_FAILURE with an open circuit; 429 backoff then failover; local-first
routing and cloud fallback; cost weighting; provider management API and screen;
and no secret in logs, API responses or `providers.yaml`.

The skipped case is the real-account smoke test: it needs deployed AWS,
Azure or GCP endpoints and live credentials. SigV4 needs the optional
`botocore` package from `requirements-providers.txt`; if it is absent, TC7.3
skips rather than substituting a homemade signer.

## 7. Hardware-gated tier

No test moves real hardware by default. The hardware cases only handshake,
send `stop`, or check duplicate-stop idempotence.

```bash
export ACTUATION_SERIAL_PORT=COM5      # or /dev/ttyUSB0
export ACTUATION_HARDWARE_TEST=1       # TC5b.4
export ACTUATION_FIRMWARE_TEST=1       # TC5b.5 as well
python -m pytest tests/phase5b/test_tc5b_actuator.py -q
```

PowerShell:

```powershell
$env:ACTUATION_SERIAL_PORT = "COM5"
$env:ACTUATION_HARDWARE_TEST = "1"
python -m pytest tests/phase5b/test_tc5b_actuator.py -q
```

Read [hardware.md](hardware.md) before connecting a servo rail. The firmware in
`firmware/` has never been compiled, flashed or run; these tests are skipped in
this workspace.

## 8. Phase 8 decision-routing tier (offline)

This tier is entirely offline and deterministic. It needs no VLM, no billed
agent, no physical hand and no real provider. The agent is
`decisions.agent.DeterministicFakeAgent`; the log rows are synthetic; the
bandit replay uses synthetic per-provider outcomes.

```bash
python -m pytest tests/phase8 -q
# 29 passed, 3 skipped
```

It covers:

- SHA-256 mismatch rejection and no partially copied final artifact;
- pickle/joblib/torch and mislabeled formats refused; safetensors only;
- `/health` reporting `model_id` and `version`;
- the `rollback` command and the pinned-version router filter;
- decision-log columns, hash-only frames by default and retention;
- tree training on structured features with a time-ordered split, text-rule
export and safetensors reload giving identical predictions;
- validation-split leaf confidence: a 3-of-3 pure leaf escalates on its Wilson
lower bound while a pure leaf with hundreds of validation rows passes;
- every novelty guard: a feature outside the training range, an unseen label
and a top score below the training minimum each escalate to the agent;
- no pickle in the tree load path; `.pkl` artifacts are refused even when
`pickle.load` is patched to fail;
- impure/low-support leaves escalating to the agent;
- tree and agent paths both passing through the Phase 4 gate and the actuation
claim;
- shadow mode never acting on the tree prediction;
- random, seeded audit sampling with its own `audit_sampled` column next to
`audited`;
- drift auto-disable escalating later tasks;
- retraining on the previous dataset plus new rows, with accuracy reported on
the audited rows;
- a hand-computed savings example and the no-audit `insufficient_data` case;
- bandit exclusion of unhealthy, circuit-open and (for `local_only`) cloud
providers;
- exploration and exploitation skipping a provider whose expected latency
exceeds the remaining deadline;
- reward weights read from config with documented units and used by
`reward_for`/`observe`;
- offline replay against EWMA with hand-checked rewards and the bias caveat;
- deterministic live A/B assignment.

TC8.20–TC8.22 are **skipped, not passed**: they need a real VLM endpoint, real
agent billing and a physical run with operator-labelled outcomes. The savings
report is arithmetic over measured audit rows, not a real invoice. Offline
replay is biased (only the chosen provider's outcome is logged), so its win
rate is a sanity check, not proof of improvement.

## 9. Phase 9 console tier (offline)

Milestones 1–2 are covered: the app shell, Home checklist, Providers, Models
and Decisions. The server is started in-process on a loopback port; the data is
demo state or temporary SQLite/JSON fixtures. No browser, camera, Docker broker
or cloud endpoint is needed.

```bash
python -m pytest tests/phase9 -q
# 13 passed, 1 skipped
```

It covers:

- every new endpoint's JSON contract (session, home, models, decisions);
- the getting-started checklist reflecting broker/provider/model/run/result
  state, including the demo smoke-run action;
- provider CRUD through `ProviderManager`, confirmation before deletion and a
  sanitized response that names only `secret_env`;
- Host header rejection, Origin rejection and CSRF enforcement (`csrf_mode="always"`
  in the CLI, browser-context enforcement by default in `create_app`);
- read-only mode refusing every unsafe method and auditing the refusal;
- model pins, SHA-256 verification, per-version state and confirmation-gated
  rollback through `ModelRegistry.rollback` + `save`;
- decision filters (text, decider, outcome, action, time range) and the detail
  fields used by the drawer;
- outcome labelling through `DecisionLog.set_outcome`, including 404/400/422
  cases;
- `insufficient_data` + `next_step` for a missing manifest and decision log;
- the demo banner and `synthetic: true` marker on demo responses;
- no secret value in any response, 422 validation body, captured log or audit
  line (the validation handler drops Pydantic's echoed input).

TC9.13 is skipped because Playwright is not installed. Milestones 3–4 are not
built, so tree mode, savings, routing, run history and the evidence page have no
tests yet; the navigation marks them `soon`.

The tree trainer needs `scikit-learn` and `safetensors` from
`requirements.txt`. A managed Windows host may block a freshly installed
extension DLL on first use; `decisions.tree` retries that specific transient
import error a few times, then fails with a clear message rather than hiding a
missing package.

## Optional simulation tier

`SimActuator` uses PyBullet. Install the optional dependency and run the marked
test:

```bash
pip install -r requirements-hardware.txt
python -m pytest tests/phase5b/test_tc5b_actuator.py -q -m pybullet
```

If `pybullet` is not installed, the test skips. The CI workflow deselects it.

## Test ID map

The README test table is the authoritative ID-to-file map, checked by
`python -m scripts.check_docs`. Test IDs in code map as follows:

| Range | Area |
|---|---|
| TC1.1–TC1.4 | baseline capture, HTTP, known labels, failures |
| TC2.1–TC2.6 | reliable delivery (broker tier) |
| TC3.1–TC3.9 | routing, failover, latency preference, concurrency |
| TC3-integration | worker + router + outbox + broker |
| TC3-unit | circuit breaker and health-thread unit tests |
| TC4.1–TC4.12 | task context, claims, discards, gate, deadline, crash/restart |
| TC5a | token enforcement and client/provider token handling |
| TC5b.1–TC5b.8 | actuator, policy, protocol, dedup, limits, safe state |
| TC5b-live | capture-to-ACK CSV join |
| TC6.1 | session-based split, manifest, duplicate and minimum-count failures |
| TC6.2 | webcam capture (manual; skipped without a camera and physical parts) |
| TC6.3 | classification HTTP contract with a tiny fake classifier |
| TC6.4 | low top score → `unknown`; policy `hold` |
| TC7.1 | provider schema, duplicate IDs, inline-secret rejection, safe public view |
| TC7.2 | auth headers, bearer refresh, missing-SDK message; real-account smoke skipped |
| TC7.3 | SigV4 signature regenerated per request (fake credentials) |
| TC7.4 | task_id in body and response; mismatch/missing rejected; four adapter types |
| TC7.5 | `local_only` never reaches cloud; safe default |
| TC7.6 | 401/403 AUTH_FAILURE alert and circuit open; 429 backoff |
| TC7.7 | local-first ordering, cloud fallback, cost weight |
| TC7.8 | provider manager/API/screen and secret hygiene |
| TC8.1 | hash mismatch rejected; no final artifact |
| TC8.2 | pickle and unsafe formats rejected; safetensors only |
| TC8.3 | `/health` model_id/version |
| TC8.4 | rollback command |
| TC8.5 | pinned-version provider filter |
| TC8.6 | decision log schema and training-row filter |
| TC8.7 | hash-only frames; opt-in thumbnails; full images refused |
| TC8.8 | row retention and shorter thumbnail retention |
| TC8.9 | tree train, rule export, safetensors reload |
| TC8.10 | low-confidence escalation; stricter grip thresholds |
| TC8.11 | both paths through gate and claim-before-send |
| TC8.12 | shadow mode never acts |
| TC8.13 | audit sampling |
| TC8.14 | drift auto-disable |
| TC8.15 | hand-computed savings report |
| TC8.16 | bandit excludes unhealthy/open-circuit providers |
| TC8.17 | `local_only` excludes cloud providers |
| TC8.18 | offline replay vs EWMA |
| TC8.19 | deterministic live A/B switch |
| TC8.20 | skipped: real VLM agent |
| TC8.21 | skipped: real token costs |
| TC8.22 | skipped: real factory outcomes |
| TC8.23 | 3 validation samples: Wilson bound escalates |
| TC8.24 | hundreds of validation samples: pure leaf passes |
| TC8.25 | feature outside the training range escalates |
| TC8.26 | unseen label escalates |
| TC8.27 | top score below the training minimum escalates |
| TC8.28 | reloaded tree gives identical predictions; no pickle load |
| TC8.29 | bandit deadline constraint in exploration |
| TC8.30 | reward weights in config with documented units |
| TC8.31 | random audit sampling and the `audit_sampled` flag |
| TC8.32 | retraining combines rows and evaluates audit rows |
| TC9.1 | console shell, navigation, environment label and demo banner |
| TC9.2 | Home checklist driven by real state |
| TC9.3 | Providers contract, test connection and confirmed removal |
| TC9.4 | provider writes through `ProviderManager` and the UI audit log |
| TC9.5 | CSRF, Origin and Host checks; plain local client compatibility |
| TC9.6 | read-only mode blocks and audits writes |
| TC9.7 | model pins/hashes and confirmation-gated rollback |
| TC9.8 | decision filters, detail fields and progress counts |
| TC9.9 | outcome labeling through `DecisionLog` |
| TC9.10 | missing artifacts return `insufficient_data` |
| TC9.11 | demo banner and synthetic marker |
| TC9.12 | secret hygiene in responses, errors, logs and audit |
| TC9.13 | optional Playwright console screenshot (skipped) |
| UI | dashboard APIs, token gate, bind rules, run/mock/stop controls, live artifact parsing |
| REAL-MODEL | optional RT-DETR endpoint |

## What the suite does not verify

- Real cloud latency or availability.
- Real hardware motion, calibration or firmware compilation.
- Multi-machine SQLite consistency.
- TLS or token rotation for `real_server`.
- Losslessness outside the failure modes listed in
  [ARCHITECTURE.md](ARCHITECTURE.md).
- Real classifier accuracy: no dataset was captured, no training ran, and the
  model card contains no accuracy number. The offline tests use a fake model.
- Webcam capture: TC6.2 is skipped because it needs a camera and a person
  placing parts.
- A real live run started from the dashboard, or a real camera feed in the live
  view. The UI tests use demo data and a temporary artifact snapshot.
- Browser automation: the Playwright screenshot test is skipped because the
  package is not installed. The committed screenshot is a manual headless-Chrome
  run of the demo page.
- That `POST /api/stop` cuts servo power. It is a software stop, not an
  emergency stop.
- Real cloud credentials, IAM roles, managed identities, quotas or endpoint
  behaviour. Phase 7 uses fake credentials and local fake servers.
- mTLS or certificate rotation. TLS is delegated to the deployment (Tailscale,
  reverse proxy or the provider's managed endpoint).
- Provider-side least privilege. The IAM/role examples in
  [PROVIDERS.md](PROVIDERS.md) are guidance, not verified tenant state.
- A real VLM decision, a real token bill or a real factory success/fail label.
  Phase 8 uses a deterministic fake agent and synthetic outcomes; TC8.20–TC8.22
  skip with those reasons.
- That the tree or bandit improves a real deployment. The tests prove the
  arithmetic, gating and constraints on synthetic data, not production
  accuracy or exploration quality.
- That offline replay proves the bandit wins. Only the chosen provider's
  outcome is logged in production, so the comparison is biased; the synthetic
  fixture sidesteps the bias by inventing every arm's outcome, which is the
  thing a real deployment cannot do. TC8.18 checks the arithmetic and caveat.
- That the novelty guard catches every out-of-distribution frame. It only
  checks the feature ranges, label set and training score floor it was given;
  a novel failure inside the training range is not detected.
- That the Phase 9 console was used in a real browser against live data. The
  offline tests start Uvicorn in-process and use `urllib`; the Playwright tests
  skip because the package is not installed. No camera feed, real provider,
  Docker broker or physical run was used.
- That milestones 3–4 of the console exist. Decision tree, Savings, Routing,
  Runs and faults, Evidence and `docs/UI.md`'s later sections remain planned;
  the screens are labelled placeholders, not working features.
- That the console's per-provider model version is real. `providers.yaml` has
  no model version field, so the live Models screen reports `version not
  recorded` until a provider (or telemetry) supplies one; the demo fixture does
  show matches and mismatches.
- That CSRF protects a non-browser client. `create_app()` enforces CSRF when a
  request carries a browser `Origin`/`Sec-Fetch-*` header; the CLI runs with
  `csrf_mode="always"`. A plain local script that sends neither is not
  CSRF-able, which is why the older Phase 7 tests still pass.
- That the savings report equals a real invoice. It extrapolates measured audit
  means; with no audit it reports `insufficient_data` instead of a number.

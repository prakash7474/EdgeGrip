# Phase 10 audit — SSH fleet, monitoring and one-click deploy

Audited before any Phase 10 code was written. Findings are from the repository
at commit `7a63a2d` plus the uncommitted Robot Lab work.

## What exists

| Area | Finding | Reuse decision |
|---|---|---|
| Console app | `ui/server.py` (`create_app`) builds one FastAPI app; all screens call same-origin JSON APIs | Mount a `/api/fleet` router in the same app |
| Security gate | `ui/security.py` middleware enforces Host, Origin, CSRF, `read_only`, and appends every unsafe request to `ui_audit.jsonl` | No second gate; all fleet writes are POST/PUT/DELETE and therefore covered. Audit entry is endpoint-level |
| UI | One `index.html` shell with 14 `data-screen` sections and hash routing in `app.js`; shared `postJson`, CSRF header, `toast`, `confirm` dialogs, `data-env`/`data-synthetic` badges | Add a 15th screen, keep the shell and helpers |
| Providers | `ProviderManager` (Phase 7) adds/updates `providers.yaml`; `edgegrip_http` + `static_token` with `secret_env` is a supported provider type | Register a deployed container through `ProviderManager.add`, secret env name only |
| Evidence | `/api/evidence` is read-only console data; Phase 9 tests assert its shape | Do not change it; deploy verification is shown on the Fleet screen and exposed by `/api/fleet/evidence` |
| Deploy docs | `docs/deploy.md` is a manual Phase 5a guide (gcloud/az/firewall), no automation | Keep it; link it from `docs/FLEET.md`. Do not rewrite |
| Docker | No `Dockerfile`; `docker-compose.yml` runs Mosquitto/worker. Docker CLI 29.8.2 is present on this workspace | Deploy pulls a digest-pinned image; no image build is invented. `docker-compose.yml` untouched |
| SSH | No Python SSH dependency (`paramiko` absent); OpenSSH client/keygen/keyscan are installed | Use the system OpenSSH client through an injectable transport. No new runtime dependency, no key material in Python |
| Tests | `tests/phase9/test_tc9_console.py` starts the real app on a free port; uses temp SQLite/YAML, demo data, CSRF/Host/read-only/audit checks | Same harness style for `tests/phase10/` plus an in-process fake transport |
| Robot Lab | Uncommitted package/router/screen from the previous task | Leave untouched; only the shell screen count assertion changes from 14 to 15 |

## Gaps Phase 10 must fill

1. No machine inventory, no SSH connection test, no host-key memory.
2. No remote monitoring or local GPU detection.
3. No deploy/rollback runbook, no container lifecycle, no fleet provider registration.
4. No fleet alerts or fleet evidence view.
5. No confirmation/read-only coverage specific to deploy actions (the shared
   gate covers them, but tests must prove it).

## Security design adopted

* **Transport**: `ssh` subprocess with `BatchMode=yes`,
  `StrictHostKeyChecking=yes`, a dedicated `logs/fleet/known_hosts`, and either
  `-i <key path>` or the ambient `ssh-agent`. The app never reads, stores,
  logs or returns key contents. A passphrase-protected key must be unlocked in
  the agent; no passphrase field exists.
* **Host keys**: `ssh-keyscan` fetches candidates; the SHA256 fingerprint is
  computed locally from the key blob. A first connection returns
  `fingerprint_required` and does not connect. A confirmed fingerprint is
  written to known-hosts, then `ssh` connects with strict checking. A changed
  key is refused with `host_key_changed`.
* **Commands**: a step registry maps step IDs to fixed templates. Parameters are
  validated by type/pattern (image digest, container name, port, path) and
  shell-quoted; user text (notes, region) never reaches a command. Unknown step
  IDs are rejected.
* **Token**: generated with `secrets.token_urlsafe(32)`, sent over SSH stdin to
  an `umask 077` writer (never argv), written locally to an owner-only file,
  never returned by an endpoint or written to logs/audit. The container reads
  it with `--env-file`.
* **Execution**: one non-blocking lock per machine for every action and
  monitoring pass, bounded timeouts, cancellation between steps, and bounded
  retries for read-only monitoring only.

## Deliberate limits

* Root installs are never executed. "Prepare VM" returns a reviewed script for
  the operator to run.
* HTTP health/auth/inference checks from the dashboard process use plain HTTP
  because Phase 5a containers expose plain HTTP; tokens therefore travel
  unencrypted to `:8001`. Documented, same as `docs/deploy.md`.
* Cloud VMs, real GPUs and real network latency cannot be verified here. Tests
  for them skip with a reason.
* The Docker sshd fixture is started only when Docker and an sshd image are
  available; otherwise its test skips with the exact reason.

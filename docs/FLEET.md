# Fleet — SSH machines, monitoring and one-click deploy

Phase 10 adds a **Fleet** screen to the EdgeGrip console. It keeps a small
inventory of machines (cloud VMs, a workstation, or the local machine), monitors
them through read-only allowlisted commands, and runs a one-click deploy
runbook against a digest-pinned inference container. Everything is
operations/simulation tooling: no physical actuator is involved.

The console never executes free-form commands. It references a key path or uses
`ssh-agent`, verifies host keys explicitly, and never returns or logs a key,
passphrase or API token.

## Requirements

* The system OpenSSH client (`ssh`, `ssh-keyscan`) on the machine running the
  console. Python does not need `paramiko`.
* A key without a passphrase, **or** a key unlocked in `ssh-agent`. The console
  has no passphrase field and never reads key contents.
* Docker on the target host for deploys (the "Prepare VM" helper shows the
  reviewed install commands; the dashboard does not run root installs).
* The target container must expose `GET /health` and `POST /predict` with an
  `X-API-Token` header, matching the Phase 5a `real_server`.

## Add a machine

1. Open **Fleet** → fill the form → **Add machine**.
2. Fields: host, port, user, key path (blank uses the agent), tag
   (`aws|azure|gcp|other|local`), region, notes. Notes/region are never used in
   a command.
3. **Scan fingerprint** shows `key_type` and `SHA256:…`. Confirm with
   **Confirm and trust**: the key line is appended to
   `logs/fleet/known_hosts` (mode 0600) and only then does `ssh` connect.
4. **Test connection** runs the fixed `test.echo` step.

A host whose key changed is refused with `host_key_changed`; the stored entry is
not overwritten. Verify the VM out-of-band, then remove its line from
`logs/fleet/known_hosts` yourself.

The local entry (`local`) always exists. It runs the same runbook against
localhost without SSH and is tagged `local`.

## Monitoring

The monitor runs a read-only sample on the configured interval (default 30 s)
and on **Refresh**:

| Step | Source |
|---|---|
| `host.cpu` | `vmstat 1 2` |
| `host.memory` | `free -b` |
| `host.disk` | `df -P -B1 /` |
| `host.uptime` | `/proc/uptime` |
| `host.gpu` | `nvidia-smi` (absent → "no NVIDIA GPU detected") |
| `docker.ps` | `docker ps` |
| `docker.logs` | 40-line tail, redacted |

Samples carry a timestamp; older than `FLEET_STALE_AFTER_S` is **stale**, and a
failed sample is **unreachable**. The local GPU card uses `nvidia-smi` on the
console machine and says "no NVIDIA GPU detected" when it is absent. The banner
shows the local uptime as "running for X hours"; it does **not** guess a price.

Alerts: unreachable/stale, failed deploy/health, disk ≥ 85 %, GPU memory ≥ 90 %,
and a running container image that differs from the last deployed digest.

## Deploy

1. Scan and confirm the host key, then test the connection.
2. Paste a **digest-pinned** image, e.g.
   `registry.example/edgegrip@sha256:<64 hex>`, choose container/port/model,
   optionally request a GPU, and confirm.
3. Follow the live steps on the Deploy runbook panel:

```text
preflight → pull by digest (fallback: docker save over SSH) →
write owner-only env file (stdin, 0600) → keep previous container →
start → /health → 401 auth check → test inference → register provider
```

The token is generated in the console, sent over SSH **stdin** to
`umask 077; cat > <env path>`, and stored locally at
`logs/fleet/tokens/<machine>.env` (0600). With a non-root deploy user the env
path defaults to `/home/<user>/.edgegrip/api.env` so the runbook needs no sudo;
root can use `/etc/edgegrip/api.env`. It is passed to the container with
`--env-file`, never on a command line and never to the browser. Test inference is
sent from the dashboard process to `http://host:port/predict` with the token
and a bundled sample image; latency is measured end-to-end and labelled as
simulation/container latency.

`--gpus all` is added when `nvidia-smi` is detected (or when GPU is explicitly
requested). Requesting a GPU on a host without one fails preflight.

A successful deploy registers `fleet-<machine id>` in `providers.yaml` with
`edgegrip_http`, a `static_token` reference (`secret_env`, never the value) and
`cloud`/`local` tags. The local token file contains the value; set the named
environment variable in the process that serves inference if you want the
provider health checks to authenticate.

### Rollback

The previous container is renamed to `<name>-prev` before the new one starts and
its image remains on disk. **Rollback** removes the new container, restores the
previous one, and re-runs `/health`. A failed deploy health check triggers the
same rollback automatically; the job reports `rolled_back`.

### Prepare VM

**Prepare VM script** returns a reviewed one-time shell script (Docker install,
`usermod -aG docker`, commented firewall rules). It is displayed, never run by
the dashboard.

## Failure reasons

The job detail and step cards show the failing step and a short reason:
`unknown_step`, `invalid_parameter`, `host_key_changed`, `fingerprint_required`,
`ssh_failure`, `timeout`, `machine_busy`, `read_only`,
`confirmation is required`. There is no raw traceback or secret in an API
response.

## Configuration

| Variable | Default |
|---|---|
| `FLEET_ROOT` | `logs/fleet` |
| `FLEET_MONITOR_INTERVAL_S` | `30` |
| `FLEET_STALE_AFTER_S` | `90` |
| `FLEET_MONITOR_ENABLED` | `true` |
| `FLEET_IMAGE_DIGEST` | empty (required for deploy) |
| `FLEET_CONTAINER_PORT` | `8001` |
| `FLEET_MODEL_ID` | `PekingU/rtdetr_r18vd` |
| `FLEET_REMOTE_ENV_PATH` | `/etc/edgegrip/api.env` |
| `FLEET_SSH_BIN` / `FLEET_KEYSCAN_BIN` | `ssh` / `ssh-keyscan` |

Machine inventory: `logs/fleet/machines.json`. Known keys:
`logs/fleet/known_hosts`. Tokens: `logs/fleet/tokens/`. None are committed.

## Current limitations

* Health, auth and inference checks use plain HTTP to `:8001`; Phase 5a has no
  TLS. Restrict port 8001 to your IP and use non-sensitive images, as
  `docs/deploy.md` says.
* Only the fixed runbook steps exist. Adding a step requires code review and
  tests; there is no shell box.
* Monitoring parsers expect Linux `vmstat`/`free`/`df`/`/proc`. A host without
  them reports unavailable values rather than fabricated zeros.
* Cloud VMs, real provider accounts and real network latency were not
  available in this workspace. The Docker sshd fixture skipped because the
  Docker daemon was not running. The local GPU check did return the machine's
  NVIDIA GPU, but no cloud GPU was measured.
* Offline unit tests replace the SSH transport with an injectable fake; no
  in-process SSH protocol server is included. The real OpenSSH path is exercised
  only by the optional Docker sshd test, which skips when Docker is unavailable.

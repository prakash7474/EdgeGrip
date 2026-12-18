"""Fleet orchestration: inventory, monitoring, locks and deploy jobs."""

from __future__ import annotations

import secrets
import threading
import time
from typing import Any

from .checks import HttpChecks
from .config import (
    FleetConfig,
    FleetValidationError,
    Machine,
    MachineStore,
)
from .deploy import DeployJob, DeployParams, DeployRunner, sample_image_path
from .monitor import (
    build_alerts,
    collect_metrics,
    local_gpu_payload,
    redact,
    uptime_hours,
)
from .ssh import (
    FleetError,
    LocalTransport,
    OpenSSHTransport,
    SshFailure,
)
from .steps import StepError, build_command, get_step
from .tokens import TokenStore


class FleetBusy(FleetError):
    code = "machine_busy"
    status_code = 409


class FleetManager:
    def __init__(
        self,
        config: FleetConfig | None = None,
        *,
        store: MachineStore | None = None,
        transport: Any = None,
        local_transport: Any = None,
        checks: HttpChecks | None = None,
        provider_manager: Any = None,
        audit: Any = None,
        monitor: bool | None = None,
    ) -> None:
        self.config = config or FleetConfig.from_env()
        self.store = store or MachineStore(self.config.machines_path)
        self._transport_override = transport
        self.local_transport = local_transport or LocalTransport()
        self.checks = checks or HttpChecks(self.config, sample_path=sample_image_path())
        self.providers = provider_manager
        self.audit = audit
        self._locks: dict[str, threading.Lock] = {
            machine.id: threading.Lock() for machine in self.store.all()
        }
        self._locks_guard = threading.Lock()
        self._snapshots: dict[str, dict[str, Any]] = {}
        self._jobs: dict[str, DeployJob] = {}
        self._cancel: dict[str, threading.Event] = {}
        self._jobs_lock = threading.Lock()
        self._gpu_cache: dict[str, Any] = {}
        self._monitor_thread: threading.Thread | None = None
        self._monitor_stop = threading.Event()
        self._monitor_enabled = self.config.monitor_enabled if monitor is None else monitor
        self._runner = DeployRunner(
            self.config,
            transport=self._transport_for,
            local_transport=self.local_transport,
            checks=self.checks,
            token_store=TokenStore(self.config.tokens_dir),
            provider_manager=provider_manager,
            audit=audit,
            redact=redact,
        )

    # ------------------------------------------------------------- transport
    def _transport_for(self, machine: Machine | None) -> Any:
        if self._transport_override is not None:
            return self._transport_override
        if machine is not None and machine.local:
            return self.local_transport
        return OpenSSHTransport(self.config)

    def _lock_for(self, machine_id: str) -> threading.Lock:
        with self._locks_guard:
            return self._locks.setdefault(machine_id, threading.Lock())

    # ---------------------------------------------------------------- machines
    def machines(self) -> list[dict[str, Any]]:
        return [self._machine_view(machine) for machine in self.store.all()]

    def _machine_view(self, machine: Machine) -> dict[str, Any]:
        snapshot = self._snapshots.get(machine.id) or {}
        sampled = snapshot.get("sampled_at")
        age = max(0.0, time.time() - sampled) if sampled else None
        stale = age is None or age > self.config.stale_after_s
        payload = machine.public()
        payload["monitor"] = {
            "sampled_at": sampled,
            "age_s": round(age, 1) if age is not None else None,
            "stale": stale,
            "available": bool(snapshot.get("available")),
            "reason": snapshot.get("reason", ""),
            "cpu_percent": snapshot.get("cpu_percent"),
            "memory": snapshot.get("memory", {}),
            "disk": snapshot.get("disk", {}),
            "gpu": snapshot.get("gpu", {"available": False, "reason": "not sampled yet"}),
            "uptime_s": snapshot.get("uptime_s"),
            "uptime_hours": uptime_hours(snapshot.get("uptime_s")),
            "containers": snapshot.get("containers", []),
            "log_tail": snapshot.get("log_tail", ""),
        }
        payload["alerts"] = self._alerts_for(
            machine, snapshot, stale and bool(sampled),
        )
        return payload

    def add_machine(self, payload: dict[str, Any]) -> dict[str, Any]:
        machine = self.store.upsert(payload)
        with self._locks_guard:
            self._locks.setdefault(machine.id, threading.Lock())
        return self._machine_view(machine)

    def update_machine(self, machine_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        machine = self.store.upsert(payload, machine_id=machine_id)
        return self._machine_view(machine)

    def remove_machine(self, machine_id: str) -> dict[str, Any]:
        lock = self._lock_for(machine_id)
        if not lock.acquire(blocking=False):
            raise FleetBusy("an action is running on this machine")
        try:
            machine = self.store.remove(machine_id)
            self._snapshots.pop(machine_id, None)
            TokenStore(self.config.tokens_dir).clear(machine_id)
            return {"removed": machine.id}
        finally:
            lock.release()

    # ------------------------------------------------------------- connection
    def scan(self, machine_id: str) -> dict[str, Any]:
        machine = self.store.get(machine_id)
        if machine.local:
            return {"machine_id": machine.id, "local": True, "keys": []}
        transport = self._transport_for(machine)
        keys = transport.scan(machine)
        return {
            "machine_id": machine.id,
            "local": False,
            "keys": [key.public() for key in keys],
            "fingerprint": keys[0].fingerprint if keys else "",
            "key_type": keys[0].key_type if keys else "",
            "requires_confirmation": not any(key.known for key in keys),
        }

    def test_connection(
        self, machine_id: str, *, fingerprint: str = "", trust: bool = False,
    ) -> dict[str, Any]:
        machine = self.store.get(machine_id)
        lock = self._lock_for(machine_id)
        if not lock.acquire(blocking=False):
            raise FleetBusy("another action is already running on this machine")
        try:
            if machine.local:
                result = self.local_transport.run(
                    machine, build_command("test.echo"), timeout_s=10.0,
                )
                if not result.ok():
                    raise SshFailure("the local connection check failed")
                return {"ok": True, "local": True, "fingerprint": "local",
                        "key_type": "local", "output": redact(result.stdout, limit=200)}
            transport = self._transport_for(machine)
            if fingerprint:
                transport.confirm(machine, fingerprint, trust=trust)
            else:
                transport.assert_known(machine)
            result = transport.run(machine, build_command("test.echo"), timeout_s=15.0)
            if not result.ok():
                raise SshFailure(
                    "connected but the allowlisted check failed",
                    detail={"stderr": redact(result.stderr, limit=300)},
                )
            keys = transport.scan(machine)
            return {
                "ok": True,
                "local": False,
                "fingerprint": keys[0].fingerprint if keys else fingerprint,
                "key_type": keys[0].key_type if keys else "",
                "output": redact(result.stdout, limit=200),
            }
        finally:
            lock.release()

    # ------------------------------------------------------------- monitoring
    def monitor_once(self, machine_id: str) -> dict[str, Any]:
        machine = self.store.get(machine_id)
        lock = self._lock_for(machine_id)
        if not lock.acquire(blocking=False):
            return self._machine_view(machine)
        try:
            self._sample(machine)
            return self._machine_view(machine)
        finally:
            lock.release()

    def _step_runner(self, machine: Machine):
        transport = self._transport_for(machine)

        def run(step_id: str, params: dict[str, Any] | None = None):
            step = get_step(step_id)
            attempts = 1 + (self.config.retries if step.read_only else 0)
            last = None
            for attempt in range(attempts):
                try:
                    result = transport.run(
                        machine, build_command(step_id, params),
                        timeout_s=step.timeout_s,
                    )
                except (StepError, FleetError):
                    raise
                except Exception as exc:
                    last = None
                    if attempt + 1 >= attempts:
                        raise SshFailure(f"{step.title} failed: {exc}") from exc
                    continue
                last = result
                if result.ok() or step_id == "host.gpu":
                    return result
                if attempt + 1 < attempts:
                    time.sleep(0.2)
            return last

        return run

    def _sample(self, machine: Machine) -> None:
        snapshot: dict[str, Any]
        try:
            snapshot = collect_metrics(
                machine, self._step_runner(machine),
                container=self.config.deploy_container,
            )
        except Exception as exc:
            snapshot = {
                "machine_id": machine.id,
                "sampled_at": time.time(),
                "available": False,
                "reason": redact(str(exc), limit=300),
            }
        if snapshot.get("available"):
            try:
                checked = self._step_runner(machine)(
                    "deploy.inspect", {"container": self.config.deploy_container},
                )
                parts = (checked.stdout or "").strip().split("|")
                if len(parts) >= 2 and parts[1]:
                    snapshot["running_image"] = parts[1]
            except Exception:
                pass
        snapshot["last_seen"] = (
            time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) if snapshot.get("available") else None
        )
        self._snapshots[machine.id] = snapshot
        if snapshot.get("available") and self.audit is not None:
            try:
                self.audit.append(action="fleet.monitor", target=machine.id, result="ok")
            except Exception:
                pass

    def _start_monitor_thread(self) -> None:
        if not self._monitor_enabled or self._monitor_thread is not None:
            return
        self._monitor_thread = threading.Thread(
            target=self._monitor_loop, name="edgegrip-fleet-monitor", daemon=True,
        )
        self._monitor_thread.start()

    def _monitor_loop(self) -> None:
        while not self._monitor_stop.is_set():
            for machine in self.store.all():
                if self._monitor_stop.is_set():
                    break
                lock = self._lock_for(machine.id)
                if lock.acquire(blocking=False):
                    try:
                        self._sample(machine)
                    finally:
                        lock.release()
            self._monitor_stop.wait(self.config.monitor_interval_s)

    def stop_monitor(self) -> None:
        self._monitor_stop.set()

    def close(self) -> None:
        """Stop the background monitor thread during application shutdown."""

        self.stop_monitor()
        thread = self._monitor_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=5.0)
        self._monitor_thread = None

    # ------------------------------------------------------------------- gpu
    def local_gpu(self) -> dict[str, Any]:
        cached = self._gpu_cache.get("value")
        if cached and time.time() - cached[0] < 60:
            return cached[1]
        machine = self.store.get("local")
        try:
            result = self.local_transport.run(
                machine, build_command("host.gpu"), timeout_s=10.0,
            )
            payload = local_gpu_payload(result)
        except Exception as exc:
            payload = {"available": False, "reason": f"local GPU check failed: {exc}"}
        self._gpu_cache["value"] = (time.time(), payload)
        return payload

    # ----------------------------------------------------------------- deploy
    def start_deploy(
        self, machine_id: str, payload: dict[str, Any], *,
        kind: str = "deploy", background: bool = True,
    ) -> DeployJob:
        machine = self.store.get(machine_id)
        try:
            params = DeployParams.from_payload(payload, self.config)
        except ValueError as exc:
            raise FleetValidationError(str(exc)) from exc
        if (params.env_path == self.config.remote_env_path
                and not machine.local and machine.user != "root"):
            # The default /etc path needs root; keep the owner-only file in the
            # deploy user's home instead so the runbook does not require sudo.
            params.env_path = f"/home/{machine.user}/.edgegrip/api.env"
        lock = self._lock_for(machine_id)
        if not lock.acquire(blocking=False):
            raise FleetBusy("another deploy or monitoring action is running on this machine")
        job = DeployJob(
            id=f"job-{int(time.time())}-{secrets.token_hex(3)}",
            machine_id=machine.id,
            kind=kind,
            image=params.image,
            container=params.container,
        )
        cancel = threading.Event()
        with self._jobs_lock:
            self._jobs[job.id] = job
            self._cancel[job.id] = cancel
        def work() -> None:
            try:
                if kind == "rollback":
                    self._runner.execute_rollback(job, machine, params)
                else:
                    self._runner.execute_deploy(job, machine, params, cancel)
            finally:
                lock.release()
                job.updated_at = time.time()

        if background:
            threading.Thread(
                target=work, name=f"edgegrip-deploy-{job.id}", daemon=True,
            ).start()
        else:
            work()
        return job

    def rollback(self, machine_id: str, *, background: bool = True) -> DeployJob:
        machine = self.store.get(machine_id)
        previous = next(
            (job for job in self.jobs(limit=100)
             if job["machine_id"] == machine_id and job["kind"] == "deploy"
             and job["container"] and job["image"]),
            None,
        )
        if previous is None:
            raise FleetBusy("no previous deployment is recorded for this machine")
        return self.start_deploy(
            machine.id,
            {
                "image": previous["image"],
                "container": previous["container"],
                "port": previous["port"] or self.config.container_port,
                "gpu": bool(previous["gpu"]),
                "model_id": self.config.model_id,
            },
            kind="rollback",
            background=background,
        )

    def prepare_vm(self, machine_id: str) -> dict[str, Any]:
        machine = self.store.get(machine_id)
        user = machine.user if not machine.local else "$USER"
        script = (
            "#!/bin/sh\n"
            "# Reviewed one-time setup. The dashboard never runs these root commands.\n"
            "set -eu\n"
            "sudo apt-get update\n"
            "sudo apt-get install -y docker.io\n"
            f"sudo usermod -aG docker {user}\n"
            "sudo systemctl enable --now docker\n"
            f"sudo -u {user} mkdir -p /home/{user}/.edgegrip\n"
            "# Restrict SSH and the inference port to your own address.\n"
            "# sudo ufw allow from YOUR_IP to any port 22 proto tcp\n"
            "# sudo ufw allow from YOUR_IP to any port 8001 proto tcp\n"
        )
        return {
            "machine_id": machine.id,
            "runs_automatically": False,
            "script": script,
            "note": "Review, then run once as a sudo-capable user. Replace YOUR_IP first.",
        }

    def job(self, job_id: str) -> DeployJob:
        with self._jobs_lock:
            try:
                return self._jobs[job_id]
            except KeyError as exc:
                raise KeyError(f"job {job_id!r} not found") from exc

    def jobs(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._jobs_lock:
            rows = sorted(self._jobs.values(), key=lambda job: job.created_at, reverse=True)
        return [job.to_dict() for job in rows[:max(1, limit)]]

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        job = self.job(job_id)
        if job.status != "running":
            raise FleetBusy("this job is no longer running")
        self._cancel[job_id].set()
        return {"job_id": job.id, "status": "cancelling"}

    def stop_container(self, machine_id: str) -> dict[str, Any]:
        machine = self.store.get(machine_id)
        lock = self._lock_for(machine_id)
        if not lock.acquire(blocking=False):
            raise FleetBusy("another action is running on this machine")
        container = self.config.deploy_container
        previous = next(
            (job for job in self.jobs(limit=50)
             if job["machine_id"] == machine_id and job["container"]),
            None,
        )
        if previous:
            container = previous["container"]
        try:
            result = self._transport_for(machine).run(
                machine,
                build_command("deploy.stop", {"container": container}),
                timeout_s=60.0,
            )
            if self.audit is not None:
                try:
                    self.audit.append(action="fleet.container.stop", target=machine.id,
                                      result="ok" if result.ok() else "failed")
                except Exception:
                    pass
            if not result.ok():
                raise SshFailure(
                    "the container stop step failed",
                    detail={"stderr": redact(result.stderr, limit=300)},
                )
            return {"machine_id": machine.id, "stopped": True}
        finally:
            lock.release()

    # ----------------------------------------------------------------- status
    def _alerts_for(self, machine: Machine, snapshot: dict[str, Any], stale: bool) -> list[dict[str, Any]]:
        if snapshot and not snapshot.get("available"):
            stale = True
        last = next(
            (job for job in self.jobs(limit=50) if job["machine_id"] == machine.id and job["kind"] == "deploy"),
            None,
        )
        expected = last["image"] if last else ""
        running = snapshot.get("running_image", "")
        return build_alerts(
            machine, snapshot, stale=stale, expected_image=expected,
            running_image=running,
            last_deploy_verified=(last["verified"] if last else None),
        )

    def status(self) -> dict[str, Any]:
        self._start_monitor_thread()
        machines = self.machines()
        alerts = [alert for machine in machines for alert in machine["alerts"]]
        local = next((machine for machine in machines if machine["local"]), None)
        return {
            "machines": machines,
            "alerts": alerts,
            "local_gpu": self.local_gpu(),
            "jobs": self.jobs(limit=10),
            "cost_reminder": (
                f"running for {local['monitor']['uptime_hours']} hours"
                if local and local["monitor"].get("uptime_hours") is not None
                else "uptime not sampled yet"
            ),
            "price_note": "No price is estimated; check your provider's billing page.",
            "monitor_interval_s": self.config.monitor_interval_s,
        }

    def evidence(self) -> dict[str, Any]:
        rows = [
            {
                "job_id": job["job_id"],
                "machine_id": job["machine_id"],
                "kind": job["kind"],
                "verified": job["verified"] is True,
                "status": job["status"],
                "image": job["image"],
                "finished_at": job["updated_at"],
            }
            for job in self.jobs(limit=50)
        ]
        return {"deploys": rows, "source": "fleet deploy jobs (simulation of the runbook)"}

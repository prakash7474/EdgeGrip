"""One-click deploy and rollback runbook.

The runbook only invokes named steps from :mod:`edgegrip.fleet.steps`. The API
token is generated here, written through SSH stdin to an owner-only env file,
kept in memory for the checks and stored locally with mode 0600. It is never
placed in a command line, API response or log.
"""

from __future__ import annotations

import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .checks import HttpChecks
from .config import (
    FleetConfig,
    FleetValidationError,
    Machine,
    validate_container,
    validate_image,
    validate_port,
    validate_remote_path,
)

STOP_AFTER = ("safety",)


class DeployFailure(RuntimeError):
    def __init__(self, step_id: str, message: str, *, detail: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.step_id = step_id
        self.detail = detail or {}


class DeployCancelled(RuntimeError):
    pass


@dataclass
class DeployParams:
    image: str
    container: str
    port: int
    gpu: bool
    model_id: str
    env_path: str

    @classmethod
    def from_payload(cls, payload: dict[str, Any], config: FleetConfig) -> "DeployParams":
        try:
            image = validate_image(str(payload.get("image") or config.image_digest))
            container = validate_container(
                str(payload.get("container") or config.deploy_container)
            )
            port = validate_port(payload.get("port", config.container_port), minimum=1024)
            env_path = validate_remote_path(
                str(payload.get("env_path") or config.remote_env_path)
            )
            model_id = str(payload.get("model_id") or config.model_id).strip()
            if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,119}$", model_id):
                raise FleetValidationError("model_id contains unsupported characters")
            gpu = payload.get("gpu", False)
            if not isinstance(gpu, bool):
                raise FleetValidationError("gpu must be a boolean")
        except FleetValidationError as exc:
            raise ValueError(str(exc)) from exc
        return cls(image, container, port, gpu, model_id, env_path)


@dataclass
class StepResult:
    id: str
    title: str
    status: str = "pending"
    detail: str = ""
    output: str = ""
    duration_ms: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "status": self.status,
            "detail": self.detail,
            "output": self.output,
            "duration_ms": self.duration_ms,
        }


@dataclass
class DeployJob:
    id: str
    machine_id: str
    kind: str
    status: str = "running"
    steps: list[StepResult] = field(default_factory=list)
    error: str = ""
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    verified: bool | None = None
    rolled_back: bool = False
    image: str = ""
    container: str = ""
    port: int = 0
    gpu: bool = False
    provider_id: str = ""
    token_written: bool = False
    _token: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.id,
            "machine_id": self.machine_id,
            "kind": self.kind,
            "status": self.status,
            "steps": [step.to_dict() for step in self.steps],
            "error": self.error,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "verified": self.verified,
            "rolled_back": self.rolled_back,
            "image": self.image,
            "container": self.container,
            "port": self.port,
            "gpu": self.gpu,
            "provider_id": self.provider_id,
            "token_written": self.token_written,
        }

    def step(self, step_id: str, title: str) -> StepResult:
        result = StepResult(step_id, title)
        self.steps.append(result)
        return result


class DeployRunner:
    def __init__(
        self,
        config: FleetConfig,
        *,
        transport: Any,
        local_transport: Any,
        checks: HttpChecks,
        token_store: Any,
        provider_manager: Any = None,
        audit: Any = None,
        redact: Any = None,
        sleep: Any = time.sleep,
    ) -> None:
        self.config = config
        self.transport = transport
        self.local_transport = local_transport
        self.checks = checks
        self.tokens = token_store
        self.providers = provider_manager
        self.audit = audit
        self.redact = redact or (lambda text, **_: str(text)[:2000])
        self.sleep = sleep
        self._machine: Machine | None = None

    # ------------------------------------------------------------------ audit
    def _record(self, job: DeployJob, step_id: str, status: str) -> None:
        if self.audit is None:
            return
        try:
            self.audit.append(
                action="fleet.deploy.step",
                target=f"{job.machine_id}:{step_id}",
                result=status,
            )
        except Exception:  # an audit failure must not abort a deploy
            pass

    def _target(self, transport: Any = None) -> Any:
        target = transport or self.transport
        return target(self._machine) if callable(target) else target

    # --------------------------------------------------------------- runbook
    def _run(
        self, job: DeployJob, step_id: str, title: str,
        params: dict[str, Any] | None = None, *, stdin: bytes | None = None,
        optional: bool = False, transport: Any = None,
    ) -> StepResult:
        from .steps import get_step

        if job.status == "cancelled":
            raise DeployCancelled("deploy cancelled")
        if time.time() - job.created_at > self.config.deploy_timeout_s:
            raise DeployFailure("timeout", "the deploy exceeded the job timeout")
        step = get_step(step_id)
        record = job.step(step_id, title or step.title)
        record.status = "running"
        started = time.perf_counter()
        try:
            result = self._target(transport).run(
                self._machine, step.build(params or {}), stdin=stdin, timeout_s=step.timeout_s,
            )
        except Exception as exc:
            record.status = "failed"
            record.detail = self.redact(str(exc), limit=300)
            record.duration_ms = round((time.perf_counter() - started) * 1000, 1)
            self._record(job, step_id, "failed")
            if optional:
                return record
            raise DeployFailure(step_id, record.detail) from exc
        record.duration_ms = round((time.perf_counter() - started) * 1000, 1)
        record.output = self.redact((result.stdout or result.stderr).strip(), limit=2000)
        if result.returncode != 0 and not optional:
            record.status = "failed"
            record.detail = self.redact(
                (result.stderr or "step exited with a non-zero status").strip(), limit=300,
            )
            self._record(job, step_id, "failed")
            raise DeployFailure(step_id, record.detail)
        record.status = "ok" if result.returncode == 0 else "warning"
        self._record(job, step_id, record.status)
        return record

    def _health(
        self, job: DeployJob, machine: Machine, port: int, *,
        label: str = "health", cancel: threading.Event | None = None,
    ) -> bool:
        attempts = max(3, self.config.retries + 3)
        record = job.step(label, "Health check")
        record.status = "running"
        last: dict[str, Any] = {}
        for attempt in range(1, attempts + 1):
            if cancel is not None and cancel.is_set():
                record.status = "cancelled"
                raise DeployCancelled("deploy cancelled during the health check")
            last = self.checks.health(machine, port)
            payload = last.get("payload") if isinstance(last.get("payload"), dict) else {}
            if last.get("ok") and payload:
                record.status = "ok"
                record.detail = (
                    f"{last.get('latency_ms')} ms · model={payload.get('model', '?')} "
                    f"version={payload.get('version', '?')}"
                )
                record.output = self.redact(str(payload), limit=800)
                self._record(job, label, "ok")
                return True
            if attempt < attempts:
                self.sleep(min(2.0, 0.5 * attempt))
        record.status = "failed"
        record.detail = (
            f"no healthy response after {attempts} attempts "
            f"(last status {last.get('status') or 'no response'})"
        )
        record.output = self.redact(str(last), limit=800)
        self._record(job, label, "failed")
        return False

    def _restore(self, job: DeployJob, machine: Machine, params: DeployParams) -> bool:
        try:
            restore = self._run(
                job, "deploy.rollback", "Restore previous container",
                {"container": params.container},
            )
        except DeployFailure:
            job.steps[-1].status = "failed"
            return False
        return restore.status == "ok" and self._health(job, machine, params.port, label="rollback.health")

    def execute_deploy(
        self, job: DeployJob, machine: Machine, params: DeployParams,
        cancel: threading.Event,
    ) -> DeployJob:
        self._machine = machine
        job.image = params.image
        job.container = params.container
        job.port = params.port
        started = False
        token = secrets.token_urlsafe(32)
        try:
            preflight = self._run(job, "deploy.preflight", "Preflight")
            text = preflight.output
            docker_ok = "docker=missing" not in text
            if not docker_ok:
                raise DeployFailure("deploy.preflight", "Docker is not installed on the host")
            gpu_detected = "gpu=none" not in text and "gpu=" in text
            use_gpu = params.gpu or gpu_detected
            if params.gpu and not gpu_detected:
                raise DeployFailure(
                    "deploy.preflight",
                    "GPU was requested but nvidia-smi reported no GPU",
                )
            preflight.detail = f"docker=yes · gpu={'yes' if gpu_detected else 'no'}"

            pull = self._run(
                job, "deploy.pull", "Pull image by digest", {"image": params.image},
                optional=True,
            )
            if pull.status != "ok":
                save = job.step("deploy.save", "Save image locally for transfer")
                from .steps import get_step

                save_started = time.perf_counter()
                try:
                    code, raw, err = self.local_transport.run_bytes(
                        machine, get_step("deploy.save").build({"image": params.image}),
                        timeout_s=get_step("deploy.save").timeout_s,
                    )
                except Exception as exc:
                    save.status = "failed"
                    save.detail = self.redact(str(exc), 300)
                    raise DeployFailure(
                        "deploy.pull",
                        "pull failed and the image is not available locally for docker save",
                    ) from exc
                save.duration_ms = round((time.perf_counter() - save_started) * 1000, 1)
                if code != 0:
                    save.status = "failed"
                    save.detail = self.redact((err or b"").decode("utf-8", "replace"), 300)
                    self._record(job, "deploy.save", "failed")
                    raise DeployFailure(
                        "deploy.pull",
                        "pull failed and the image is not available locally for docker save",
                    )
                save.status = "ok"
                save.detail = f"{len(raw)} bytes ready to stream"
                self._record(job, "deploy.save", "ok")
                self._run(
                    job, "deploy.load", "Load image over SSH", stdin=raw,
                    optional=False,
                )

            env_bytes = f"API_TOKEN={token}\nMODEL_ID={params.model_id}\n".encode("utf-8")
            self._run(
                job, "deploy.write_env", "Write owner-only env file",
                {"env_path": params.env_path}, stdin=env_bytes,
            )
            self.tokens.write(machine.id, token, params.model_id)
            job.token_written = True
            token = ""  # the local file and container now hold it; checks use job._token

            self._run(
                job, "deploy.prepare", "Keep the previous container",
                {"container": params.container},
            )
            self._run(
                job, "deploy.start", "Start container",
                {"container": params.container, "image": params.image, "port": params.port,
                 "env_path": params.env_path, "gpu": use_gpu},
            )
            started = True
            job.gpu = use_gpu

            if not self._health(job, machine, params.port, cancel=cancel):
                raise DeployFailure("health", "health check failed")

            auth = job.step("auth", "Auth check (401 without token)")
            auth_result = self.checks.auth_without_token(machine, params.port)
            auth.status = "ok" if auth_result.get("rejected") else "failed"
            auth.detail = f"HTTP {auth_result.get('status')} without a token"
            self._record(job, "auth", auth.status)
            if auth.status != "ok":
                raise DeployFailure("auth", "the endpoint accepted a request without a token")

            inference = job.step("inference", "Test inference")
            token_value = self.tokens.path_for(machine.id)
            # Read the token back only inside this process and only for the check.
            token_for_check = ""
            try:
                for line in token_value.read_text(encoding="utf-8").splitlines():
                    if line.startswith("API_TOKEN="):
                        token_for_check = line.split("=", 1)[1]
            except OSError:
                pass
            result = self.checks.inference(machine, params.port, token_for_check)
            token_for_check = ""
            inference.status = "ok" if result.get("ok") else "failed"
            inference.detail = (
                f"{result.get('latency_ms')} ms · detections={result.get('detection_count', 0)}"
            )
            inference.output = self.redact(str(result.get("payload")), limit=800)
            self._record(job, "inference", inference.status)
            if inference.status != "ok":
                raise DeployFailure("inference", "test inference did not return HTTP 200")

            job.verified = True
            self._register_provider(job, machine, params)
            job.status = "completed"
            job.error = ""
            return job
        except DeployCancelled:
            job.status = "cancelled"
            job.error = "cancelled by the operator"
            if started:
                job.rolled_back = self._restore(job, machine, params)
            return job
        except DeployFailure as exc:
            job.error = self.redact(str(exc), limit=400)
            job.status = "failed"
            if started and not job.rolled_back:
                job.rolled_back = self._restore(job, machine, params)
            return job
        except Exception as exc:  # never leak a raw traceback to the API
            job.error = self.redact(f"{exc.__class__.__name__}: {exc}", limit=400)
            job.status = "failed"
            if started:
                job.rolled_back = self._restore(job, machine, params)
            return job
        finally:
            job._token = ""
            job.updated_at = time.time()

    def _register_provider(self, job: DeployJob, machine: Machine, params: DeployParams) -> None:
        step = job.step("provider", "Register in the provider registry")
        if self.providers is None:
            step.status = "warning"
            step.detail = "no provider manager is configured"
            return
        provider_id = f"fleet-{machine.id}"
        secret_env = (
            f"EDGEGRIP_FLEET_{re.sub(r'[^A-Z0-9]+', '_', machine.id.upper()).strip('_')}_TOKEN"
        )
        payload = {
            "id": provider_id,
            "type": "edgegrip_http",
            "url": self.checks.base_url(machine, params.port) + "/predict",
            "auth": {"type": "static_token", "secret_env": secret_env},
            "tags": ["local"] if machine.local else ["cloud"],
            "priority": 10,
            "region": machine.region or "fleet",
            "local_only_ok": machine.local,
            "timeout": 10.0,
        }
        try:
            try:
                self.providers.update(provider_id, payload)
            except KeyError:
                self.providers.add(payload)
            step.status = "ok"
            step.detail = f"{provider_id} · secret env {secret_env}"
            job.provider_id = provider_id
            self._record(job, "provider", "ok")
        except Exception as exc:
            step.status = "warning"
            step.detail = self.redact(f"deployment succeeded but registration failed: {exc}", 300)
            self._record(job, "provider", "warning")

    def execute_rollback(
        self, job: DeployJob, machine: Machine, params: DeployParams,
    ) -> DeployJob:
        self._machine = machine
        job.image = params.image
        job.container = params.container
        try:
            self._run(
                job, "deploy.rollback", "Restore previous container",
                {"container": params.container},
            )
            healthy = self._health(job, machine, params.port, label="rollback.health")
            job.status = "completed" if healthy else "failed"
            job.verified = healthy
            job.rolled_back = healthy
            if not healthy:
                job.error = "rollback restored the container but the health check failed"
            return job
        except DeployFailure as exc:
            job.status = "failed"
            job.error = self.redact(str(exc), limit=400)
            return job
        finally:
            job.updated_at = time.time()


def sample_image_path() -> Path | None:
    for pattern in ("images/*.jpg", "images/*.png", "sample_images/*.jpg"):
        found = sorted(Path(".").glob(pattern))
        if found:
            return found[0]
    return None

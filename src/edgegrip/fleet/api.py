"""Phase 10 fleet API. Every route is simulation/operations only."""

from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .config import FleetValidationError
from .manager import FleetBusy, FleetManager
from .ssh import FleetError
from .steps import StepError


class MachineRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=80)
    host: str = Field(..., min_length=1, max_length=253)
    port: int = Field(22, ge=1, le=65535)
    user: str = Field("edgegrip", max_length=32)
    key_path: str = Field("", max_length=500)
    tag: str = Field("other", max_length=16)
    region: str = Field("", max_length=60)
    notes: str = Field("", max_length=500)


class ConnectionTestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fingerprint: str = Field("", max_length=200)
    trust: bool = False


class DeployRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    image: str = Field("", max_length=400)
    container: str = Field("", max_length=63)
    port: int = Field(8001, ge=1024, le=65535)
    gpu: bool = False
    model_id: str = Field("", max_length=120)
    confirm: bool = False


class ConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm: bool = False


def _fleet_call(action: Callable[[], Any]) -> Any:
    try:
        return action()
    except FleetError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=str(exc),
            headers={"X-Fleet-Reason": exc.code},
        ) from exc
    except FleetBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc).strip("'")) from exc
    except (FleetValidationError, StepError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def create_fleet_router(manager_provider: Callable[[], FleetManager]) -> APIRouter:
    router = APIRouter(prefix="/api/fleet", tags=["fleet"])

    def manager() -> FleetManager:
        return manager_provider()

    @router.get("/machines")
    def machines() -> dict[str, Any]:
        return {"machines": manager().machines()}

    @router.post("/machines")
    def add_machine(body: MachineRequest) -> dict[str, Any]:
        return _fleet_call(lambda: manager().add_machine(body.model_dump()))

    @router.put("/machines/{machine_id}")
    def update_machine(machine_id: str, body: MachineRequest) -> dict[str, Any]:
        return _fleet_call(lambda: manager().update_machine(machine_id, body.model_dump()))

    @router.delete("/machines/{machine_id}")
    def remove_machine(machine_id: str, confirm: bool = False) -> dict[str, Any]:
        if not confirm:
            raise HTTPException(status_code=400, detail="confirmation is required")
        return _fleet_call(lambda: manager().remove_machine(machine_id))

    @router.post("/machines/{machine_id}/scan")
    def scan(machine_id: str) -> dict[str, Any]:
        return _fleet_call(lambda: manager().scan(machine_id))

    @router.post("/machines/{machine_id}/test")
    def test_connection(machine_id: str, body: ConnectionTestRequest) -> dict[str, Any]:
        return _fleet_call(
            lambda: manager().test_connection(
                machine_id, fingerprint=body.fingerprint, trust=body.trust,
            )
        )

    @router.post("/machines/{machine_id}/monitor")
    def monitor(machine_id: str) -> dict[str, Any]:
        return _fleet_call(lambda: manager().monitor_once(machine_id))

    @router.post("/machines/{machine_id}/deploy")
    def deploy(machine_id: str, body: DeployRequest) -> dict[str, Any]:
        if not body.confirm:
            raise HTTPException(status_code=400, detail="confirmation is required")
        job = _fleet_call(
            lambda: manager().start_deploy(
                machine_id, body.model_dump(exclude={"confirm"}), background=True,
            )
        )
        return {"job": job.to_dict()}

    @router.post("/machines/{machine_id}/rollback")
    def rollback(machine_id: str, body: ConfirmRequest) -> dict[str, Any]:
        if not body.confirm:
            raise HTTPException(status_code=400, detail="confirmation is required")
        job = _fleet_call(lambda: manager().rollback(machine_id, background=True))
        return {"job": job.to_dict()}

    @router.post("/machines/{machine_id}/stop")
    def stop_container(machine_id: str, body: ConfirmRequest) -> dict[str, Any]:
        if not body.confirm:
            raise HTTPException(status_code=400, detail="confirmation is required")
        return _fleet_call(lambda: manager().stop_container(machine_id))

    @router.post("/machines/{machine_id}/prepare-vm")
    def prepare_vm(machine_id: str) -> dict[str, Any]:
        return _fleet_call(lambda: manager().prepare_vm(machine_id))

    @router.get("/jobs/{job_id}")
    def job_detail(job_id: str) -> dict[str, Any]:
        return _fleet_call(lambda: {"job": manager().job(job_id).to_dict()})

    @router.post("/jobs/{job_id}/cancel")
    def cancel(job_id: str) -> dict[str, Any]:
        return _fleet_call(lambda: manager().cancel_job(job_id))

    @router.get("/status")
    def status() -> dict[str, Any]:
        return manager().status()

    @router.get("/evidence")
    def evidence() -> dict[str, Any]:
        return manager().evidence()

    @router.get("/local/gpu")
    def local_gpu() -> dict[str, Any]:
        return manager().local_gpu()

    return router

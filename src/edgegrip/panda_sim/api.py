"""FastAPI router for the Panda 7-DOF simulation.

Mounted under ``/api/panda`` by the EdgeGrip console. Handlers are synchronous
so FastAPI runs them in its worker thread pool; the engine serialises PyBullet
access internally. Long pick-and-place work runs in a background task and is
polled through task IDs.
"""

from __future__ import annotations

from typing import Any, Callable, Literal

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from .errors import (
    IKFailure,
    PandaSimError,
    PerceptionUnavailable,
    SafetyViolation,
    SimulationUnavailable,
    TaskConflict,
)


class MoveJointsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    joints: list[float] = Field(..., min_length=7, max_length=7)


class MoveCartesianRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    position: list[float] = Field(..., min_length=3, max_length=3)
    orientation: list[float] | None = Field(None, min_length=4, max_length=4)


class GripperCloseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    object_id: int | None = Field(None, ge=-1)


class GripperWidthRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    width_m: float = Field(..., ge=0.0, le=0.08)


class SpawnObjectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["cube", "cuboid", "sphere", "cylinder", "small_box"] = "cube"
    position: list[float] = Field(..., min_length=3, max_length=3)
    yaw_deg: float = Field(0.0, ge=-180.0, le=180.0)
    size: list[float] | None = Field(None, min_length=1, max_length=3)
    mass: float = Field(0.10, gt=0.0, le=5.0)
    color: list[float] | None = Field(None, min_length=3, max_length=4)
    friction: float = Field(1.8, ge=0.0, le=5.0)
    name: str | None = Field(None, min_length=1, max_length=48)


class PerceptionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instruction: str | None = Field(None, max_length=200)


class PickRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instruction: str = Field(..., min_length=1, max_length=200)
    place_position: list[float] | None = Field(None, min_length=3, max_length=3)


class SpeedRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    speed: float = Field(..., ge=0.1, le=4.0)


def _handle(exc: Exception) -> None:
    if isinstance(exc, SimulationUnavailable):
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if isinstance(exc, TaskConflict):
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if isinstance(exc, SafetyViolation):
        raise HTTPException(
            status_code=400, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    if isinstance(exc, IKFailure):
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if isinstance(exc, PerceptionUnavailable):
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if isinstance(exc, PandaSimError):
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    raise exc


def create_panda_router(provide_engine: Callable[[], Any]) -> APIRouter:
    router = APIRouter(prefix="/api/panda", tags=["panda-simulation"])

    @router.get("/status")
    def status() -> dict[str, Any]:
        try:
            return provide_engine().state()
        except Exception as exc:  # noqa: BLE001 - mapped to an HTTP error
            _handle(exc)

    @router.get("/telemetry")
    def telemetry() -> dict[str, Any]:
        try:
            return provide_engine().telemetry()
        except Exception as exc:
            _handle(exc)

    @router.get("/details")
    def details() -> dict[str, Any]:
        try:
            return provide_engine().robot_details()
        except Exception as exc:
            _handle(exc)

    @router.post("/start")
    def start() -> dict[str, Any]:
        try:
            return provide_engine().start()
        except Exception as exc:
            _handle(exc)

    @router.post("/stop")
    def stop() -> dict[str, Any]:
        try:
            return provide_engine().stop()
        except Exception as exc:
            _handle(exc)

    @router.post("/reset")
    def reset() -> dict[str, Any]:
        try:
            return provide_engine().reset()
        except Exception as exc:
            _handle(exc)

    @router.post("/pause")
    def pause() -> dict[str, Any]:
        try:
            return provide_engine().pause()
        except Exception as exc:
            _handle(exc)

    @router.post("/resume")
    def resume() -> dict[str, Any]:
        try:
            return provide_engine().resume()
        except Exception as exc:
            _handle(exc)

    @router.post("/speed")
    def speed(body: SpeedRequest) -> dict[str, Any]:
        try:
            return provide_engine().set_speed(body.speed)
        except Exception as exc:
            _handle(exc)

    @router.get("/stream/frame")
    @router.get("/frame")
    def frame(t: str | None = Query(None, max_length=40)) -> Response:
        try:
            payload = provide_engine().frame_jpeg()
        except Exception as exc:
            _handle(exc)
        return Response(
            content=payload,
            media_type="image/jpeg",
            headers={"Cache-Control": "no-store"},
        )

    @router.get("/objects")
    def objects() -> dict[str, Any]:
        try:
            engine = provide_engine()
            engine.ensure_started()
            return {"objects": engine.objects.state()}
        except Exception as exc:
            _handle(exc)

    @router.post("/objects")
    def spawn(body: SpawnObjectRequest) -> dict[str, Any]:
        try:
            engine = provide_engine()
            item = engine.spawn_object(
                body.kind,
                position=body.position,
                yaw_deg=body.yaw_deg,
                size=body.size,
                mass=body.mass,
                color=tuple(body.color) if body.color else None,
                friction=body.friction,
                name=body.name,
            )
            return {"object": item.to_dict()}
        except Exception as exc:
            _handle(exc)

    @router.delete("/objects/{name}")
    def remove(name: str) -> dict[str, Any]:
        try:
            removed = provide_engine().remove_object(name)
        except Exception as exc:
            _handle(exc)
        if not removed:
            raise HTTPException(status_code=404, detail="object not found")
        return {"removed": name}

    @router.post("/move/joints")
    def move_joints(body: MoveJointsRequest) -> dict[str, Any]:
        try:
            return provide_engine().move_joints(body.joints).to_dict()
        except Exception as exc:
            _handle(exc)

    @router.post("/move/cartesian")
    def move_cartesian(body: MoveCartesianRequest) -> dict[str, Any]:
        try:
            return provide_engine().move_cartesian(
                body.position, body.orientation
            ).to_dict()
        except Exception as exc:
            _handle(exc)

    @router.post("/move/home")
    def move_home() -> dict[str, Any]:
        try:
            return provide_engine().move_home().to_dict()
        except Exception as exc:
            _handle(exc)

    @router.post("/gripper/open")
    def gripper_open() -> dict[str, Any]:
        try:
            return provide_engine().gripper_open()
        except Exception as exc:
            _handle(exc)

    @router.post("/gripper/close")
    def gripper_close(body: GripperCloseRequest) -> dict[str, Any]:
        try:
            return provide_engine().gripper_close(body.object_id)
        except Exception as exc:
            _handle(exc)

    @router.post("/gripper/width")
    def gripper_width(body: GripperWidthRequest) -> dict[str, Any]:
        try:
            return provide_engine().gripper_set_width(body.width_m)
        except Exception as exc:
            _handle(exc)

    @router.post("/perception/run")
    def run_perception(body: PerceptionRequest) -> dict[str, Any]:
        try:
            result = provide_engine().run_perception(body.instruction)
            payload = result.to_dict()
            payload.pop("frame", None)
            return payload
        except Exception as exc:
            _handle(exc)

    @router.get("/perception/status")
    def perception_status() -> dict[str, Any]:
        try:
            engine = provide_engine()
            engine.ensure_started()
            return engine.perception.status()
        except Exception as exc:
            _handle(exc)

    @router.post("/pick")
    def pick(body: PickRequest) -> dict[str, Any]:
        try:
            record = provide_engine().run_pick(
                body.instruction, body.place_position
            )
            return record.to_dict()
        except Exception as exc:
            _handle(exc)

    @router.get("/tasks")
    def tasks(limit: int = Query(20, ge=1, le=50)) -> dict[str, Any]:
        try:
            engine = provide_engine()
            engine.ensure_started()
            return {
                "active_task_id": (
                    engine.tasks.active_task().task_id
                    if engine.tasks.active_task()
                    else None
                ),
                "tasks": engine.tasks.list(limit=limit),
            }
        except Exception as exc:
            _handle(exc)

    @router.get("/tasks/{task_id}")
    def task(task_id: str) -> dict[str, Any]:
        try:
            engine = provide_engine()
            engine.ensure_started()
            record = engine.tasks.get(task_id)
        except Exception as exc:
            _handle(exc)
        if record is None:
            raise HTTPException(status_code=404, detail="task not found")
        return record.to_dict()

    @router.post("/tasks/{task_id}/cancel")
    def cancel_task(task_id: str) -> dict[str, Any]:
        try:
            engine = provide_engine()
            engine.ensure_started()
            if engine.tasks.get(task_id) is None:
                raise HTTPException(status_code=404, detail="task not found")
            return {"cancelled": engine.tasks.cancel(task_id)}
        except HTTPException:
            raise
        except Exception as exc:
            _handle(exc)

    @router.post("/estop")
    def estop() -> dict[str, Any]:
        try:
            return provide_engine().emergency_stop()
        except Exception as exc:
            _handle(exc)

    @router.post("/estop/clear")
    def clear_estop() -> dict[str, Any]:
        try:
            return provide_engine().clear_emergency_stop()
        except Exception as exc:
            _handle(exc)

    return router

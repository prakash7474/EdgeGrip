"""FastAPI router for the Robot Lab dashboard.

Every endpoint is simulation-only. Handlers are synchronous so FastAPI runs
them in its worker threadpool: a PyBullet command never blocks the event loop.
The engine serialises backend access internally.
"""

from __future__ import annotations

from typing import Any, Callable, Literal

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from .backend import BackendUnavailable
from .engine import RobotLabEngine, TaskConflict
from .perception import PerceptionUnavailable
from .safety import SafetyViolation

class PerceptionRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompts: str | None = Field(None, max_length=400)


class TaskCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instruction: str = Field(..., min_length=1, max_length=200)


class ExecuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approved: bool = False


class ModeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["OBSERVE_ONLY", "PLAN_ONLY", "ASSISTED", "AUTO_SIMULATION"]
    confirm: bool = False


class JointCommandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    joints: list[float] = Field(..., min_length=6, max_length=6)


class ToolRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: Literal["parallel", "three_finger"]


class GripperRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["open", "close"] | None = None
    opening_m: float | None = Field(None, ge=0.0, le=0.2)


class TaskHistoryEvent(BaseModel):
    state: str
    timestamp: str
    detail: str = ""


class RobotTaskResponse(BaseModel):
    """Typed response for task endpoints; nested plans keep their documented shape."""

    model_config = ConfigDict(extra="allow")

    task_id: str
    instruction: str
    state: str
    track_id: str | None = None
    label: str | None = None
    created_at: str
    updated_at: str
    reasons: list[str] = Field(default_factory=list)
    history: list[TaskHistoryEvent] = Field(default_factory=list)
    grasp_plan: dict | None = None
    motion_plan: dict | None = None
    selection: dict | None = None
    result: dict | None = None


class TaskEnvelope(BaseModel):
    task: RobotTaskResponse


def _engine_call(action: Callable[[], Any]) -> Any:
    try:
        return action()
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TaskConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except SafetyViolation as exc:
        raise HTTPException(status_code=409, detail=exc.reason) from exc
    except (PerceptionUnavailable, BackendUnavailable) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def create_robot_lab_router(engine_provider: Callable[[], RobotLabEngine]) -> APIRouter:
    router = APIRouter(prefix="/api/robot-lab", tags=["robot-lab"])

    def engine() -> RobotLabEngine:
        return engine_provider()

    @router.get("/status")
    def status() -> dict:
        return engine().status()

    @router.get("/scene")
    def scene() -> dict:
        return engine().scene()

    @router.get("/frame")
    def frame() -> Response:
        payload = _engine_call(lambda: engine().frame_jpeg())
        return Response(
            content=payload,
            media_type="image/jpeg",
            headers={"Cache-Control": "no-store"},
        )

    @router.get("/objects")
    def objects() -> dict:
        return engine().objects()

    @router.get("/tasks")
    def tasks(limit: int = Query(20, ge=1, le=100)) -> dict:
        return engine().tasks_payload(limit=limit)

    @router.get("/tasks/{task_id}", response_model=RobotTaskResponse)
    def task_detail(task_id: str) -> Any:
        return _engine_call(lambda: engine().task(task_id))

    @router.post("/perception/run")
    def perception_run(body: PerceptionRunRequest) -> dict:
        return _engine_call(lambda: engine().infer())

    @router.post("/tasks", response_model=TaskEnvelope)
    def create_task(body: TaskCreateRequest) -> Any:
        task = _engine_call(lambda: engine().create_task(body.instruction))
        return {"task": task.to_dict()}

    @router.post("/tasks/{task_id}/plan", response_model=TaskEnvelope)
    def plan_task(task_id: str) -> Any:
        task = _engine_call(lambda: engine().plan_task(task_id))
        return {"task": task.to_dict()}

    @router.post("/tasks/{task_id}/execute", response_model=TaskEnvelope)
    def execute_task(task_id: str, body: ExecuteRequest | None = None) -> Any:
        approved = bool(body.approved) if body else False
        task = _engine_call(lambda: engine().execute_task(task_id, approved=approved))
        return {"task": task.to_dict()}

    @router.post("/joints")
    def command_joints(body: JointCommandRequest) -> dict:
        return _engine_call(lambda: engine().set_joints(body.joints))

    @router.post("/tool")
    def attach_tool(body: ToolRequest) -> dict:
        return _engine_call(lambda: engine().select_tool(body.tool))

    @router.post("/tool/detach")
    def detach_tool() -> dict:
        return _engine_call(lambda: engine().detach_tool())

    @router.post("/gripper")
    def gripper(body: GripperRequest) -> dict:
        return _engine_call(
            lambda: engine().gripper_command(
                action=body.action, opening_m=body.opening_m
            )
        )

    @router.get("/telemetry")
    def telemetry() -> dict:
        return engine().telemetry()

    @router.post("/stop")
    def stop() -> dict:
        return _engine_call(lambda: engine().stop())

    @router.post("/pause")
    def pause() -> dict:
        return _engine_call(lambda: engine().pause())

    @router.post("/resume")
    def resume() -> dict:
        return _engine_call(lambda: engine().resume())

    @router.post("/clear-estop")
    def clear_estop() -> dict:
        return _engine_call(lambda: engine().clear_estop())

    @router.post("/reset")
    def reset() -> dict:
        return _engine_call(lambda: engine().reset())

    @router.post("/mode")
    def set_mode(body: ModeRequest) -> dict:
        if body.mode == "AUTO_SIMULATION" and not body.confirm:
            raise HTTPException(
                status_code=400,
                detail="AUTO_SIMULATION requires confirm=true; it still runs in simulation only",
            )
        return _engine_call(lambda: engine().set_mode(body.mode))

    return router

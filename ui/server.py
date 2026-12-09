"""FastAPI application for the local EdgeGrip console.

Phase 9 keeps the Phase 7/8 read-only dashboard endpoints and adds the console
screens: Home (checklist + live status), Providers, Models and Decisions.

Safety rules enforced here:

* Host header validation on every request (DNS rebinding),
* Origin validation and a CSRF token on every unsafe method,
* optional read-only mode that refuses every unsafe method,
* an append-only ``ui_audit.jsonl`` entry for every write attempt,
* confirmation for provider deletion and model rollback,
* secrets are never returned: provider payloads only name an environment
  variable.

The console reads existing SQLite files and run artifacts read-only. Writes go
through the existing libraries (``ProviderManager``, ``ModelRegistry`` and
``DecisionLog``); it never runs a shell command.
"""

from __future__ import annotations

import hmac
import os
import re
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request, Response as FastAPIResponse
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from edgegrip.decisions.log import DECIDERS, OUTCOMES
from edgegrip.fleet.api import create_fleet_router
from edgegrip.fleet.manager import FleetManager
from edgegrip.models.registry import ModelRegistryError
from edgegrip.panda_sim.api import create_panda_router
from edgegrip.providers.manager import ProviderManager
from edgegrip.providers.registry import RegistryError
from edgegrip.robot_lab.api import create_robot_lab_router
from edgegrip.robot_lab.engine import RobotLabEngine
from edgegrip.vision.api import create_vision_router
from edgegrip.vision.service import build_analyzer
from ui.console import (
    DEMO_BANNER,
    DemoConsole,
    DemoProviderManager,
    LiveConsole,
)
from ui.data import DemoSource, LiveSource, parse_mock_providers
from ui.run_control import (
    PROJECT_ROOT,
    RunBusyError,
    RunManager,
    RunValidationError,
    validate_run_params,
)
from ui.security import SecurityPolicy

STATIC_DIR = Path(__file__).resolve().parent / "static"
INDEX_PATH = STATIC_DIR / "index.html"
MODEL_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
TASK_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
ACTION_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


class BindError(ValueError):
    """The requested bind would expose the UI without the token gate."""


def is_loopback_host(host: str) -> bool:
    from ui.data import is_loopback

    return is_loopback(host)


def validate_bind(host: str, *, allow_remote: bool, token: str) -> None:
    """Refuse a non-loopback bind unless explicitly allowed and token-gated."""
    if is_loopback_host(host):
        return
    if not allow_remote:
        raise BindError(
            "refusing a non-loopback bind without --allow-remote"
        )
    if not token.strip():
        raise BindError(
            "refusing a non-loopback bind without API_TOKEN; set the same "
            "X-API-Token value the real server uses"
        )


class RunStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: Literal["camera", "images"] = "camera"
    fps: float = Field(2.0, ge=0.1, le=30.0)
    deadline_ms: float = Field(8000.0, ge=100.0, le=60000.0)
    duration: float = Field(60.0, ge=1.0, le=3600.0)
    endpoints: list[str] = Field(default_factory=list, max_length=8)
    camera: int = Field(0, ge=0, le=16)


class MockFaultRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm: bool = False
    ms: int = Field(1000, ge=0, le=30000)


class ProviderUpsertRequest(BaseModel):
    """Provider config from the management screen.

    ``auth`` is validated by the registry so the same inline-secret rules apply
    to API writes and to ``providers.yaml`` at startup.
    """

    model_config = ConfigDict(extra="forbid")

    id: str | None = None
    type: str
    url: str
    auth: dict[str, Any]
    tags: list[str] = Field(default_factory=list)
    priority: int = 100
    region: str = ""
    local_only_ok: bool = True
    cost_weight: float = 1.0
    health_url: str = ""
    timeout: float = 10.0


class RollbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm: bool = False
    to_version: str | None = Field(None, max_length=64)


class OutcomeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outcome: Literal["success", "fail", "unknown"]


class SettingsUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    retention_days: float | None = Field(None, ge=1, le=3650)
    thumbnail_retention_days: float | None = Field(None, ge=1, le=365)
    audit_rate: float | None = Field(None, ge=0.0, le=1.0)
    tree_mode: str | None = Field(None, pattern="^(off|shadow|live)$")
    reward_weights: dict[str, float] | None = None
    read_only: bool | None = None


def _index_html(demo: bool, csrf_token: str) -> str:
    try:
        text = INDEX_PATH.read_text(encoding="utf-8")
    except OSError:
        return "<!doctype html><title>EdgeGrip UI</title><h1>UI assets missing</h1>"
    banner = (
        f'<div id="demo-banner" class="demo-banner" role="status">'
        f"{DEMO_BANNER}</div>"
        if demo else ""
    )
    text = text.replace("<!--DEMO_BANNER-->", banner)
    text = text.replace("<!--DEMO_STATE-->", "true" if demo else "false")
    text = text.replace(
        "<!--CSRF_META-->",
        f'<meta name="csrf-token" content="{csrf_token}">',
    )
    return text


def _iso_query(value: str, name: str) -> str:
    """Validate a timestamp filter without accepting arbitrary SQL text."""
    text = (value or "").strip()
    if not text:
        return ""
    if len(text) > 40:
        raise HTTPException(status_code=400, detail=f"{name} is too long")
    try:
        from datetime import datetime

        datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(
            status_code=400, detail=f"{name} must be an ISO-8601 timestamp"
        ) from exc
    return text


def create_app(
    *,
    demo: bool = False,
    token: str | None = None,
    mock_providers: list[str] | None = None,
    source: DemoSource | LiveSource | None = None,
    run_manager: RunManager | None = None,
    provider_manager: Any = None,
    project_root: Path = PROJECT_ROOT,
    console: DemoConsole | LiveConsole | None = None,
    read_only: bool = False,
    csrf_mode: str = "browser",
    allowed_hosts: list[str] | None = None,
    audit_path: str | Path | None = None,
    manifest_path: str | Path | None = None,
    decision_log_path: str | Path | None = None,
    robot_lab: Any = None,
    panda_sim: Any = None,
    fleet: FleetManager | None = None,
    vision: Any = None,
) -> FastAPI:
    """Build the console application.

    Args:
        demo: Use synthetic data and show the fixed simulation banner.
        token: X-API-Token value. Empty disables the gate (loopback only).
        mock_providers: ``name=url`` local mock control endpoints.
        source: Optional injected data source for tests.
        run_manager: Optional injected run controller for tests.
        console: Optional injected console data layer.
        read_only: Refuse every unsafe method.
        csrf_mode: ``browser`` (default) enforces CSRF for requests carrying
            Origin/Sec-Fetch-*; ``always`` enforces it for every unsafe method.
        allowed_hosts: Extra Host header names (required for a remote bind).
        audit_path: Override the append-only write audit log path.
        robot_lab: Optional Robot Lab engine for tests. When omitted, the
            engine is built from ``ROBOT_LAB_*`` environment settings on the
            first request to ``/api/robot-lab/*``; it never starts PyBullet at
            app startup.
        panda_sim: Optional Panda 7-DOF engine for tests. When omitted it is
            built lazily on the first ``/api/panda/*`` request and never opens
            a physics client until ``POST /api/panda/start``.
        fleet: Optional Phase 10 fleet manager for tests. When omitted it is
            created on the first ``/api/fleet/*`` request, so no SSH, Docker or
            monitoring work happens at startup.
        vision: Optional Mirage vision analyzer for tests. When omitted it is
            built from ``MIRAGE_*`` settings on the first ``/api/vision/*``
            request; the model itself is loaded lazily on the first analysis.
    """
    resolved_token = (token if token is not None else os.getenv("API_TOKEN", "")).strip()
    parsed_mocks = parse_mock_providers(mock_providers or [])
    if source is None:
        source = DemoSource() if demo else LiveSource(mock_providers=parsed_mocks)
    if run_manager is None:
        run_manager = RunManager(demo=demo, project_root=project_root, source=source)
    if provider_manager is None:
        provider_manager = DemoProviderManager() if demo else ProviderManager()
    if console is None:
        console = (
            DemoConsole(source, provider_manager)
            if demo
            else LiveConsole(
                source,
                provider_manager,
                project_root=project_root,
                manifest_path=manifest_path,
                decision_log_path=decision_log_path,
            )
        )
    policy = SecurityPolicy(
        allowed_hosts=allowed_hosts or [],
        csrf_mode=csrf_mode,
        read_only=read_only,
        audit_path=audit_path,
    )

    app = FastAPI(title="EdgeGrip console", version="9.0.0")
    app.state.source = source
    app.state.runs = run_manager
    app.state.providers = provider_manager
    app.state.token_configured = bool(resolved_token)
    app.state.demo = demo
    app.state.console = console
    app.state.security = policy
    app.state.read_only = policy.read_only
    app.state.robot_lab = robot_lab

    def provide_robot_lab() -> RobotLabEngine:
        if app.state.robot_lab is None:
            app.state.robot_lab = RobotLabEngine()
        return app.state.robot_lab

    app.include_router(create_robot_lab_router(provide_robot_lab))

    app.state.panda_sim = panda_sim

    def provide_panda_sim() -> Any:
        if app.state.panda_sim is None:
            from edgegrip.panda_sim.engine import PandaSimEngine

            app.state.panda_sim = PandaSimEngine()
        return app.state.panda_sim

    app.include_router(create_panda_router(provide_panda_sim))

    app.state.vision = vision

    def provide_vision() -> Any:
        if app.state.vision is None:
            app.state.vision = build_analyzer()
        return app.state.vision

    app.include_router(create_vision_router(provide_vision))

    app.state.fleet = fleet

    def provide_fleet() -> FleetManager:
        if app.state.fleet is None:
            app.state.fleet = FleetManager(
                provider_manager=provider_manager,
                audit=policy.audit,
            )
        return app.state.fleet

    app.include_router(create_fleet_router(provide_fleet))

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        # Pydantic's default 422 body echoes the rejected input, which could be
        # a pasted secret. Keep the location and message, drop the value.
        detail = [
            {
                "loc": list(error.get("loc", [])),
                "msg": str(error.get("msg") or "invalid value"),
                "type": str(error.get("type") or "value_error"),
            }
            for error in exc.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": detail})

    @app.middleware("http")
    async def security_gate(request: Request, call_next):
        unsafe = request.method in {"POST", "PUT", "PATCH", "DELETE"}
        path = request.url.path
        if unsafe:
            # Host first, then auth, then Origin/CSRF/read-only:
            # a rejected write is still audited.
            blocked = policy.check_host(request)
            if blocked is not None:
                status, reason, body = blocked
                policy.audit_write(request, result=f"blocked:{reason}")
                return JSONResponse(status_code=status, content=body)
            if resolved_token and (path.startswith("/api/") or path.startswith("/stream/")):
                supplied = request.headers.get("X-API-Token", "")
                if not hmac.compare_digest(supplied, resolved_token):
                    policy.audit_write(request, result="blocked:token")
                    return JSONResponse(
                        status_code=401,
                        content={
                            "detail": "Unauthorized. Send X-API-Token.",
                            "auth_required": True,
                        },
                        headers={"WWW-Authenticate": "X-API-Token"},
                    )
            blocked = policy.check_write(request)
            if blocked is not None:
                status, reason, body = blocked
                policy.audit_write(request, result=f"blocked:{reason}")
                return JSONResponse(status_code=status, content=body)
        else:
            blocked = policy.check_host(request)
            if blocked is not None:
                status, _, body = blocked
                return JSONResponse(status_code=status, content=body)
            if resolved_token and (path.startswith("/api/") or path.startswith("/stream/")):
                supplied = request.headers.get("X-API-Token", "")
                if not hmac.compare_digest(supplied, resolved_token):
                    return JSONResponse(
                        status_code=401,
                        content={
                            "detail": "Unauthorized. Send X-API-Token.",
                            "auth_required": True,
                        },
                        headers={"WWW-Authenticate": "X-API-Token"},
                    )

        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' blob: data:; style-src 'self'; "
            "script-src 'self'; connect-src 'self'; base-uri 'none'; "
            "frame-ancestors 'none'",
        )
        if unsafe and path.startswith("/api/"):
            policy.audit_write(request, result=f"HTTP {response.status_code}")
        return response

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return _index_html(demo, policy.csrf_token)

    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        return {
            "status": "ok",
            "demo": demo,
            "auth_required": bool(resolved_token),
            "read_only": policy.read_only,
        }

    @app.get("/api/session")
    def session() -> dict[str, Any]:
        environment = console.environment()
        return {
            "app": "EdgeGrip console",
            "version": "9.0.0",
            "demo": demo,
            "synthetic": demo,
            "banner": DEMO_BANNER if demo else None,
            "environment": environment,
            "read_only": policy.read_only,
            "csrf_token": policy.csrf_token,
            "auth_required": bool(resolved_token),
        }

    @app.get("/api/home")
    def home() -> dict[str, Any]:
        return console.home(
            source.state(run=run_manager.status()),
            source.latency(),
        )

    @app.get("/api/models")
    def models() -> dict[str, Any]:
        return console.models()

    @app.post("/api/models/{model_id}/rollback")
    def models_rollback(model_id: str, body: RollbackRequest) -> dict[str, Any]:
        if not MODEL_ID_RE.match(model_id):
            raise HTTPException(status_code=400, detail="invalid model id")
        if not body.confirm:
            raise HTTPException(status_code=400, detail="confirmation is required")
        try:
            return console.rollback(model_id, body.to_version)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="model not found") from exc
        except (ModelRegistryError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/decisions")
    def decisions(
        q: str = Query("", max_length=120),
        decider: str = Query("", max_length=16),
        outcome: str = Query("", max_length=16),
        action: str = Query("", max_length=64),
        since: str = Query("", max_length=40),
        until: str = Query("", max_length=40),
        limit: int = Query(50, ge=1, le=200),
        offset: int = Query(0, ge=0, le=1_000_000),
    ) -> dict[str, Any]:
        if decider and decider not in DECIDERS:
            raise HTTPException(status_code=400, detail="unknown decider")
        if outcome and outcome not in OUTCOMES:
            raise HTTPException(status_code=400, detail="unknown outcome")
        if action and not ACTION_RE.match(action):
            raise HTTPException(status_code=400, detail="invalid action filter")
        return console.decisions(
            q=q,
            decider=decider,
            outcome=outcome,
            action=action,
            since=_iso_query(since, "since"),
            until=_iso_query(until, "until"),
            limit=limit,
            offset=offset,
        )

    @app.post("/api/decisions/{task_id}/outcome")
    def decisions_outcome(task_id: str, body: OutcomeRequest) -> dict[str, Any]:
        if not TASK_ID_RE.match(task_id):
            raise HTTPException(status_code=400, detail="invalid task id")
        try:
            return console.label(task_id, body.outcome)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="task not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # ----------------------------------------------------------- Phase 9 M3/M4
    @app.get("/api/tree")
    def tree() -> dict[str, Any]:
        return console.tree()

    @app.post("/api/tree/mode")
    def tree_mode(body: dict[str, Any]) -> dict[str, Any]:
        mode = str(body.get("mode") or "")
        if mode not in {"off", "shadow", "live"}:
            raise HTTPException(status_code=400, detail="mode must be off, shadow or live")
        confirm = bool(body.get("confirm"))
        if mode == "live" and not confirm:
            raise HTTPException(status_code=400, detail="confirmation is required to switch to live")
        try:
            return console.set_tree_mode(mode, confirm=confirm)
        except (ValueError, KeyError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/tree/retrain")
    def tree_retrain() -> dict[str, Any]:
        try:
            return console.retrain_tree()
        except (ValueError, KeyError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.get("/api/savings")
    def savings() -> dict[str, Any]:
        return console.savings()

    @app.get("/api/routing")
    def routing() -> dict[str, Any]:
        return console.routing()

    @app.post("/api/routing/ab")
    def routing_ab(body: dict[str, Any]) -> dict[str, Any]:
        enabled = bool(body.get("enabled"))
        return console.set_ab(enabled)

    @app.get("/api/runs")
    def runs_history() -> dict[str, Any]:
        return console.runs_history()

    @app.get("/api/evidence")
    def evidence() -> dict[str, Any]:
        return console.evidence()

    @app.get("/api/alerts")
    def alerts() -> dict[str, Any]:
        return console.alerts()

    @app.get("/api/reports")
    def reports() -> dict[str, Any]:
        return console.reports()

    @app.post("/api/reports/export")
    def reports_export(body: dict[str, Any]) -> dict[str, Any]:
        fmt = str(body.get("format") or "md")
        if fmt not in {"csv", "md"}:
            raise HTTPException(status_code=400, detail="format must be csv or md")
        try:
            return console.export_report(fmt, body.get("label"))
        except (ValueError, OSError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.get("/api/settings")
    def settings_get() -> dict[str, Any]:
        return console.settings()

    @app.put("/api/settings")
    def settings_put(body: SettingsUpdateRequest) -> dict[str, Any]:
        try:
            return console.update_settings(body.model_dump(exclude_none=True))
        except (ValueError, KeyError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.get("/api/help")
    def help_page() -> dict[str, Any]:
        return console.help()

    # --------------------------------------------------------- phase 7/8 data
    @app.get("/api/state")
    def state() -> dict[str, Any]:
        return source.state(run=run_manager.status())

    @app.get("/api/latency")
    def latency() -> dict[str, Any]:
        return source.latency()

    @app.get("/api/events")
    def events(limit: int = Query(100, ge=1, le=500)) -> list[dict[str, Any]]:
        return source.events(limit=limit)

    @app.get("/api/actuation")
    def actuation(limit: int = Query(50, ge=1, le=200)) -> list[dict[str, Any]]:
        return source.actuation(limit=limit)

    @app.get("/stream/frame")
    def frame() -> Response:
        return Response(
            content=source.frame_jpeg(),
            media_type="image/jpeg",
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/run/start")
    def run_start(body: RunStartRequest) -> dict[str, Any]:
        # Re-validate the typed body so the child always receives a plain dict.
        try:
            params = validate_run_params(body.model_dump(), demo=demo)
            return run_manager.start(params)
        except RunBusyError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except RunValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/run/stop")
    def run_stop() -> dict[str, Any]:
        try:
            return run_manager.stop()
        except RunBusyError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    # ------------------------------------------------------- provider registry
    @app.get("/api/providers")
    def providers_list() -> dict[str, Any]:
        return provider_manager.list()

    @app.get("/api/providers/{provider_id}")
    def providers_get(provider_id: str) -> dict[str, Any]:
        try:
            return provider_manager.public(provider_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="provider not found") from exc

    @app.post("/api/providers")
    def providers_add(body: ProviderUpsertRequest) -> dict[str, Any]:
        payload = body.model_dump()
        if not payload.get("id"):
            raise HTTPException(status_code=400, detail="id is required")
        try:
            return provider_manager.add(payload)
        except RegistryError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.put("/api/providers/{provider_id}")
    def providers_update(provider_id: str, body: ProviderUpsertRequest) -> dict[str, Any]:
        try:
            return provider_manager.update(provider_id, body.model_dump())
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="provider not found") from exc
        except RegistryError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/providers/{provider_id}")
    def providers_remove(provider_id: str, request: Request,
                         confirm: bool = False) -> dict[str, Any]:
        # A browser must confirm a deletion. Scripts that predate the console
        # (and send no Origin/Sec-Fetch headers) keep working; the UI always
        # sends confirm=true and the write is audited.
        if not confirm and policy.browser_context(request.headers):
            raise HTTPException(status_code=400, detail="confirmation is required")
        try:
            return provider_manager.remove(provider_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="provider not found") from exc

    @app.post("/api/providers/{provider_id}/test")
    def providers_test(provider_id: str) -> dict[str, Any]:
        try:
            return provider_manager.test(provider_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="provider not found") from exc

    @app.get("/api/providers/{provider_id}/health")
    def providers_health(provider_id: str) -> dict[str, Any]:
        try:
            return provider_manager.health(provider_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="provider not found") from exc

    @app.post("/api/providers/{provider_id}/refresh")
    def providers_refresh(provider_id: str) -> dict[str, Any]:
        try:
            return provider_manager.refresh(provider_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="provider not found") from exc

    @app.post("/api/mock/{provider}/{action}")
    def mock_fault(provider: str, action: str, body: MockFaultRequest) -> dict[str, Any]:
        try:
            return source.mock_fault(
                provider, action, confirmed=body.confirm, ms=body.ms
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/stop")
    def software_stop() -> dict[str, Any]:
        return source.software_stop()

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app

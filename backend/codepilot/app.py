"""Loopback-only FastAPI server. WebSockets notify, REST snapshots remain authoritative."""

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import MAX_CALLS, PROJECT, REQUEST_LIMIT, ROOT, VERSION
from .agent import Runner
from .comparison import compare
from .providers import MODEL_NAME
from .schema import CreateRequest, Decision, Run, ServiceError
from .store import Store, single_runner
from .tools import FILES, Practice
from .workspace_api import workspace_routes


def same_origin(headers, *, required=False) -> bool:
    origin = headers.get("origin")
    if not origin:
        return not required
    return origin == "http://" + headers.get("host", "")


def create_app(
    *,
    db_path: Path | None = None,
    key: str | None = None,
    project: Practice | None = None,
    transport: httpx.BaseTransport | None = None,
    source_transport: httpx.BaseTransport | None = None,
) -> FastAPI:
    database = db_path or Path(os.getenv("CODEPILOT_DB") or ROOT / ".state" / "workbench.sqlite3")
    secret = (key if key is not None else os.getenv("DEEPSEEK_API_KEY", "")).strip()
    subscribers: set[asyncio.Event] = set()

    def publish():
        for signal in subscribers:
            signal.set()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        loop = asyncio.get_running_loop()
        with single_runner(database):
            app.state.store = Store(database, lambda: loop.call_soon_threadsafe(publish))
            app.state.runner = Runner(app.state.store, secret, project or Practice(), transport)
            try:
                yield
            finally:
                app.state.store.close()

    app = FastAPI(title="CodePilot AI", version=VERSION, lifespan=lifespan, docs_url=None, redoc_url=None)
    app.include_router(workspace_routes(app, secret, database, source_transport))
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        if not same_origin(request.headers) or request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"detail": "仅允许本机同源访问。"}, 403)
        if (
            request.method == "POST"
            and request.headers.get("content-type", "").split(";")[0] != "application/json"
        ):
            return JSONResponse({"detail": "请使用 JSON 请求。"}, 415)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
            "img-src 'self' data:; style-src 'self' 'unsafe-inline'; connect-src 'self' ws://127.0.0.1:* ws://localhost:*"
        )
        if request.url.path.startswith("/api/") or request.url.path in {"/", "/index.html"}:
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(ServiceError)
    async def domain_error(request: Request, exc: ServiceError):
        return JSONResponse({"detail": str(exc)}, exc.status)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        return JSONResponse({"detail": "请求参数有误，检查长度、任务类型和动作编号。"}, 422)

    @app.get("/api/bootstrap")
    def bootstrap():
        return {
            **app.state.store.bootstrap(),
            "version": VERSION,
            "project": PROJECT,
            "files": list(FILES),
            "deepseek_enabled": bool(secret),
            "model": MODEL_NAME,
            "max_calls": MAX_CALLS,
            "request_limit": REQUEST_LIMIT,
        }

    @app.get("/api/context/comparison")
    def comparison():
        return compare()

    @app.get("/api/runs/{run_id}")
    def read_run(run_id: str) -> Run:
        return app.state.store.get(run_id)

    @app.post("/api/runs")
    def create(req: CreateRequest) -> Run:
        return app.state.runner.start(req)

    @app.post("/api/runs/{run_id}/actions/{action_id}")
    def decide(run_id: str, action_id: str, decision: Decision) -> Run:
        if decision.feedback:
            app.state.runner.check_text(decision.feedback)
        return app.state.store.decide(run_id, action_id, decision)

    @app.post("/api/runs/{run_id}/cancel")
    def cancel(run_id: str) -> Run:
        return app.state.store.cancel(run_id)

    @app.get("/api/runs/{run_id}/events")
    def events(run_id: str, after: int = 0):
        app.state.store.get(run_id)
        return app.state.store.events(after, run_id)

    @app.websocket("/api/updates")
    async def updates(ws: WebSocket, after: int = 0):
        if not same_origin(ws.headers, required=True) or after < 0:
            await ws.close(code=1008)
            return
        await ws.accept()
        signal = asyncio.Event()
        subscribers.add(signal)
        cursor = after

        async def pump():
            nonlocal cursor
            while True:
                signal.clear()
                batch = app.state.store.events(cursor)
                if batch:
                    cursor = batch[-1]["cursor"]
                    await ws.send_json({"type": "events", "events": batch, "cursor": cursor})
                    continue
                await signal.wait()

        sender = asyncio.create_task(pump())
        try:
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            subscribers.discard(signal)
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)

    dist = ROOT / "frontend" / "dist"
    if dist.is_dir():
        app.mount("/", StaticFiles(directory=dist, html=True), name="workbench")
    return app

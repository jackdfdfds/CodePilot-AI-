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

from . import MAX_CALLS, OUTPUT_LIMIT, REQUEST_LIMIT, ROOT, VERSION
from .agent import Runner
from .catalog import Catalog
from .providers import MODEL_NAME
from .retrieval import SearchIndex
from .schema import (
    CreateRequest,
    Credential,
    Decision,
    PatchDecision,
    ProgressDecision,
    RestoreRequest,
    Run,
    ServiceError,
    VerifyRequest,
)
from .store import Store, single_runner
from .workspace_api import workspace_routes


def same_origin(headers, *, required=False) -> bool:
    origin = headers.get("origin")
    if not origin:
        return not required
    host = headers.get("host", "")
    if origin == "http://" + host:
        return True
    # Embedded local browsers can report localhost in Origin while the page
    # uses 127.0.0.1, or vice versa. Both names remain loopback-only.
    from urllib.parse import urlparse

    parsed = urlparse(origin)
    origin_host = parsed.hostname or ""
    request_host = host.rsplit(":", 1)[0].strip("[]")
    return parsed.scheme == "http" and {origin_host, request_host} <= {"localhost", "127.0.0.1"}


def create_app(
    *,
    db_path: Path | None = None,
    key: str | None = None,
    offline: bool = False,
    transport: httpx.BaseTransport | None = None,
    source_transport: httpx.BaseTransport | None = None,
    static_path: Path | None = None,
) -> FastAPI:
    database = db_path or Path(os.getenv("CODEPILOT_DB") or ROOT / ".state" / "workbench.sqlite3")
    subscribers: set[asyncio.Event] = set()

    def publish():
        for signal in subscribers:
            signal.set()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        loop = asyncio.get_running_loop()
        with single_runner(database):
            app.state.store = Store(database, lambda: loop.call_soon_threadsafe(publish))
            app.state.search_index = SearchIndex(database.parent / (database.name + ".search"))
            try:
                app.state.catalog = Catalog(
                    database, key=key, offline=offline, legacy_deepseek=app.state.store.used_legacy_deepseek()
                )
                app.state.runner = Runner(
                    app.state.store, app.state.catalog, transport, search_index=app.state.search_index
                )
                yield
            finally:
                try:
                    await asyncio.to_thread(app.state.search_index.close)
                finally:
                    app.state.store.close()

    app = FastAPI(title="CodePilot AI", version=VERSION, lifespan=lifespan, docs_url=None, redoc_url=None)
    app.include_router(workspace_routes(app, database, source_transport))
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        if not same_origin(request.headers) or (
            request.headers.get("sec-fetch-site") == "cross-site" and not request.headers.get("origin")
        ):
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
        catalog = app.state.catalog.public()
        return {
            **catalog,
            **app.state.store.bootstrap(),
            "version": VERSION,
            "smart_search": True,
            "unified_tasks": True,
            "output_limit": OUTPUT_LIMIT,
            "deepseek_enabled": catalog["providers"][0]["configured"],
            "model": MODEL_NAME,
            "max_calls": MAX_CALLS,
            "request_limit": REQUEST_LIMIT,
        }

    @app.get("/api/providers")
    def providers():
        return app.state.catalog.public()

    def configure(provider: str, data: Credential | None):
        catalog = app.state.catalog
        with catalog.lock:
            if app.state.store.active():
                raise ServiceError("请先等待当前任务结束，再修改密钥。")
            if data is None:
                catalog.configure(provider, None)
            else:
                catalog.configure(
                    provider,
                    data.key.get_secret_value(),
                    data.remember,
                    override_environment=data.override_environment,
                )
            return catalog.public()

    @app.post("/api/providers/{provider}/credential")
    def set_credential(provider: str, data: Credential):
        return configure(provider, data)

    @app.delete("/api/providers/{provider}/credential")
    def clear_credential(provider: str):
        return configure(provider, None)

    @app.delete("/api/conversations/{leaf_id}")
    def remove_conversation(leaf_id: str):
        return app.state.store.remove_conversation(leaf_id)

    @app.post("/api/conversations/restore")
    def restore_conversation(data: RestoreRequest):
        return app.state.store.restore_conversation(data.token, data.also)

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

    @app.post("/api/runs/{run_id}/progress")
    def decide_progress(run_id: str, decision: ProgressDecision) -> Run:
        return app.state.store.decide_progress(run_id, decision)

    @app.post("/api/runs/{run_id}/cancel")
    def cancel(run_id: str) -> Run:
        return app.state.store.cancel(run_id)

    @app.get("/api/runs/{run_id}/patch")
    def patch(run_id: str):
        return app.state.store.review_patch(run_id, app.state.catalog.secrets)

    @app.post("/api/runs/{run_id}/patch")
    def decide_patch(run_id: str, data: PatchDecision) -> Run:
        return app.state.store.decide_patch(run_id, data, app.state.catalog.secrets)

    @app.post("/api/runs/{run_id}/patch/verify", status_code=202)
    def verify_patch(run_id: str, data: VerifyRequest) -> Run:
        return app.state.store.verify_patch(run_id, data.revision, app.state.catalog.secrets)

    @app.get("/api/runs/{run_id}/events")
    def events(run_id: str, after: int = 0):
        app.state.store.get(run_id)
        return app.state.store.events(after, run_id)

    @app.websocket("/api/updates")
    async def updates(ws: WebSocket, after: int = 0, history: int | None = None, stream: bool = False):
        if not same_origin(ws.headers, required=True) or after < 0:
            await ws.close(code=1008)
            return
        await ws.accept()
        signal = asyncio.Event()
        subscribers.add(signal)
        cursor = after
        version = app.state.store.history_version if history is None else history

        async def pump():
            nonlocal cursor, version
            request = None
            sent = 0
            while True:
                signal.clear()
                if version != app.state.store.history_version:
                    snapshot = app.state.store.history()
                    version = snapshot["history_version"]
                    await ws.send_json(
                        {
                            "type": "history",
                            "history_version": version,
                            "runs": [h.model_dump() for h in snapshot["runs"]],
                        }
                    )
                    continue
                # Drain durable events before the first delta of a new request.
                # Each socket owns its offset, so a reconnect gets the entire
                # current draft without replaying the upstream model request.
                live = app.state.store.live_answer() if stream else None
                if live and request == (live.run_id, live.revision):
                    if len(live.text) == sent:
                        await signal.wait()
                        continue
                    reset = not sent or not live.text
                    await ws.send_json(
                        {
                            "type": "answer",
                            "run_id": live.run_id,
                            "revision": live.revision,
                            "reset": reset,
                            "delta": live.text[sent:],
                        }
                    )
                    sent = len(live.text)
                    # Coalesce fast bursts without delaying the first character.
                    await asyncio.sleep(0.025)
                    continue
                batch = app.state.store.events(cursor)
                if batch:
                    cursor = batch[-1]["cursor"]
                    await ws.send_json({"type": "events", "events": batch, "cursor": cursor})
                    continue
                if live:
                    request = (live.run_id, live.revision)
                    sent = 0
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

    dist = static_path or ROOT / "frontend" / "dist"
    if dist.is_dir():
        app.mount("/", StaticFiles(directory=dist, html=True), name="workbench")
    return app

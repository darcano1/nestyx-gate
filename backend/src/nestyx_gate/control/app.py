"""The control process: dashboard, administrative API and agent IPC."""

from __future__ import annotations

import contextlib
import functools
import gzip
import logging
import mimetypes
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from starlette.exceptions import HTTPException

from .. import __version__
from ..common.config import Config
from ..common.errors import INTERNAL, GateError
from .agent_service import AgentService, agent_ipc
from .api import access, accounts, inventory, operations
from .gate import Gate
from .security import Throttle

log = logging.getLogger("nestyx_gate.control")

MAX_BODY = 2 * 1024 * 1024
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
    "style-src-attr 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; "
    "manifest-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
    "Strict-Transport-Security": "max-age=31536000",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}


def _error(exc: GateError) -> JSONResponse:
    return JSONResponse({"error": exc.as_dict()}, status_code=exc.status)


def create_app(config: Config, *, with_ipc: bool = True) -> FastAPI:
    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        gate = Gate(config)
        app.state.gate = gate
        app.state.service = AgentService(gate)
        app.state.throttle = Throttle()
        ipc = agent_ipc(app.state.service, [config.users.uid("mcp")]) if with_ipc else None
        await gate.start()
        if ipc:
            await ipc.start()
        try:
            yield
        finally:
            if ipc:
                await ipc.stop()
            await gate.stop()

    app = FastAPI(
        title="Nestyx Gate dashboard API",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    hosts = {h.lower() for h in config.public_hosts}
    origins = config.origins()

    @app.middleware("http")
    async def guard(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        response: Response
        host = request.headers.get("host", "")
        name = host[1:].split("]")[0] if host.startswith("[") else host.rsplit(":", 1)[0]
        origin = request.headers.get("origin")
        unsafe = request.method not in ("GET", "HEAD")
        site = request.headers.get("sec-fetch-site")
        length = request.headers.get("content-length", "0")
        if name.lower() not in hosts and request.url.path != "/healthz":
            response = _error(
                GateError(
                    "unknown_host",
                    "This host name is not configured. Add it to public_hosts in gate.toml.",
                    421,
                )
            )
        elif (origin is not None and origin not in origins) or (
            unsafe and origin is None and site != "same-origin"
        ):
            response = _error(GateError("origin_rejected", "Requests from this origin are not allowed.", 403))
        elif unsafe and (
            not length.isdigit() or int(length) > MAX_BODY or "transfer-encoding" in request.headers
        ):
            response = _error(GateError("request_too_large", "The request is too large.", 413))
        else:
            try:
                response = await call_next(request)
            except Exception:
                log.exception("unhandled error in %s %s", request.method, request.url.path)
                response = _error(INTERNAL)
        for header, value in SECURITY_HEADERS.items():
            response.headers.setdefault(header, value)
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.exception_handler(GateError)
    async def gate_error(_: Request, exc: GateError) -> JSONResponse:
        return _error(exc)

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Never echo the input: it may be a password or a private key.
        fields = [
            {
                "field": ".".join(str(p) for p in e["loc"][1:]),
                "message": e["msg"].removeprefix("Value error, "),
            }
            for e in exc.errors()[:20]
        ]
        message = fields[0]["message"] if fields else "The request is not valid."
        return _error(GateError("invalid_request", message, 422, fields=fields))

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, exc: HTTPException) -> JSONResponse:
        return _error(GateError("http_error", str(exc.detail), exc.status_code))

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    for module in (accounts, inventory, access, operations):
        app.include_router(module.router)

    _serve_dashboard(app, config.web_dir)
    return app


@functools.lru_cache(maxsize=256)
def _compressed(path: Path, _modified: int) -> bytes:
    return gzip.compress(path.read_bytes(), mtime=0)


def _file(request: Request, path: Path, cache: str) -> Response:
    """A dashboard file. API answers are never compressed: they contain secrets (BREACH)."""
    headers = {"Cache-Control": cache}
    if path.suffix not in (".js", ".css", ".html", ".svg"):
        return FileResponse(path, headers=headers)
    headers["Vary"] = "Accept-Encoding"
    if "gzip" not in request.headers.get("accept-encoding", ""):
        return FileResponse(path, headers=headers)
    body = _compressed(path, path.stat().st_mtime_ns)
    media_type = mimetypes.types_map.get(path.suffix, "application/octet-stream")
    return Response(body, media_type=media_type, headers={**headers, "Content-Encoding": "gzip"})


def _serve_dashboard(app: FastAPI, web_dir: Path) -> None:
    root = web_dir.resolve()

    @app.get("/{path:path}", include_in_schema=False)
    async def dashboard(path: str, request: Request) -> Response:
        if path.startswith("api/"):
            return _error(GateError("not_found", "No such endpoint.", 404))
        candidate = (root / path).resolve()
        if path and candidate.is_relative_to(root) and candidate.is_file():
            immutable = path.startswith("assets/")
            return _file(
                request, candidate, "public, max-age=31536000, immutable" if immutable else "no-cache"
            )
        index = root / "index.html"
        if not index.is_file():
            return _error(GateError("dashboard_missing", "The dashboard files are not installed.", 503))
        return _file(request, index, "no-cache")


def main(config: Config) -> None:
    uvicorn.run(
        create_app(config),
        host=config.control.host,
        port=config.control.port,
        ssl_certfile=str(config.cert),
        ssl_keyfile=str(config.key),
        proxy_headers=False,
        server_header=False,
        log_config=None,
        access_log=False,
        timeout_graceful_shutdown=5,
    )

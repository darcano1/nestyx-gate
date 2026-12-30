"""The MCP process: a protocol adapter without authority.

It holds no credentials, no database and no policy. Every call is forwarded with
the caller's token to the control plane, which decides.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
from collections.abc import AsyncIterator
from typing import Any

import mcp_types as types
import uvicorn
from mcp.server.lowlevel import Server
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.types import ASGIApp, Receive, Scope, Send

from .. import __version__
from ..common.config import Config
from ..common.errors import INTERNAL, GateError
from ..common.ipc import Client
from ..common.tools import INSTRUCTIONS, TOOLS, input_schema

log = logging.getLogger("nestyx_gate.mcp")
Json = dict[str, Any]

MAX_BODY = 4 * 1024 * 1024


def _client_ip(request: Request, trusted: tuple[str, ...]) -> str:
    peer = request.client.host if request.client else "0.0.0.0"  # noqa: S104
    if peer in trusted:
        forwarded = request.headers.get("x-forwarded-for", "").split(",")[-1].strip()
        if forwarded:
            return forwarded[:64]
    return peer


def _bearer(request: Request) -> str:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


def _error(exc: GateError) -> JSONResponse:
    headers = {"WWW-Authenticate": 'Bearer realm="nestyx-gate"'} if exc.status == 401 else None
    return JSONResponse({"error": exc.as_dict()}, status_code=exc.status, headers=headers)


def tool_list() -> list[types.Tool]:
    return [
        types.Tool(
            name=name,
            title=tool.title,
            description=tool.description,
            input_schema=input_schema(tool),
            annotations=types.ToolAnnotations(
                read_only_hint=tool.read_only,
                destructive_hint=tool.destructive,
                open_world_hint=True,
            ),
        )
        for name, tool in TOOLS.items()
    ]


class Adapter:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.control = Client(config.socket("agent"), "control plane")
        self.mcp: Server[Any] = Server(
            "nestyx-gate",
            version=__version__,
            title="Nestyx Gate",
            instructions=INSTRUCTIONS,
            on_list_tools=self._list,
            on_call_tool=self._call,
        )

    async def _list(self, _: Any, __: types.PaginatedRequestParams | None) -> types.ListToolsResult:
        return types.ListToolsResult(tools=tool_list())

    async def _call(self, ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        request: Request = ctx.request
        try:
            result = await self.control.call(
                "tool",
                {
                    "token": _bearer(request),
                    "ip": _client_ip(request, self.config.trusted_proxies),
                    "tool": params.name,
                    "arguments": params.arguments or {},
                },
            )
            failed = False
        except GateError as exc:
            result, failed = {"error": exc.as_dict()}, True
        except Exception:
            log.exception("tool call failed")
            result, failed = {"error": INTERNAL.as_dict()}, True
        if "url_path" in result:
            url = f"https://{request.headers['host']}{result.pop('url_path')}"
            result["url"] = url
            result["example"] = str(result["example"]).replace("URL", f"'{url}'")
        text = json.dumps(result, ensure_ascii=False, indent=1)
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=text)], structured_content=result, is_error=failed
        )

    # -- plain HTTP ----------------------------------------------------------

    async def _transfer(self, request: Request) -> Response:
        ticket = request.path_params["ticket"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{40,50}", ticket):
            return _error(GateError("invalid_ticket", "The transfer link is not valid.", 404))
        params = {"ticket": ticket, "ip": _client_ip(request, self.config.trusted_proxies)}
        if request.method == "PUT":
            try:
                result: Json = {}
                async for item, _ in self.control.stream("transfer.put", params, upload=request.stream()):
                    result = item
                return JSONResponse({"status": "ok", **result})
            except GateError as exc:
                return _error(exc)
        stream = self.control.stream("transfer.get", params)
        try:
            # The first item decides between an error reply and a download.
            first = await anext(stream)
        except GateError as exc:
            return _error(exc)

        async def body() -> AsyncIterator[bytes]:
            yield first[1]
            async for _, chunk in stream:
                if chunk:
                    yield chunk

        return StreamingResponse(body(), media_type="application/octet-stream")

    def app(self) -> ASGIApp:
        hosts = [f"[{h}]" if ":" in h else h for h in self.config.public_hosts]
        port = self.config.mcp.port
        security = TransportSecuritySettings(
            allowed_hosts=[*hosts, *(f"{h}:{port}" for h in hosts)],
            # Agents are not browsers. A browser origin must be configured explicitly.
            allowed_origins=list(self.config.extra_origins),
        )
        mcp_app = self.mcp.streamable_http_app(
            json_response=True,
            json_cancel_on_disconnect=True,
            stateless_http=True,
            max_request_body_size=MAX_BODY,
            transport_security=security,
        )

        async def protected(scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] == "http" and scope["path"].startswith("/mcp"):
                request = Request(scope)
                try:
                    await self.control.call(
                        "authenticate",
                        {
                            "token": _bearer(request),
                            "ip": _client_ip(request, self.config.trusted_proxies),
                        },
                    )
                except GateError as exc:
                    await _error(exc)(scope, receive, send)
                    return
            await mcp_app(scope, receive, send)

        async def healthz(_: Request) -> Response:
            return JSONResponse({"status": "ok"})

        async def checked_transfer(request: Request) -> Response:
            host = request.headers.get("host", "").lower()
            if host not in {h.lower() for h in security.allowed_hosts}:
                return _error(GateError("unknown_host", "This host name is not configured.", 421))
            if "origin" in request.headers and request.headers["origin"] not in security.allowed_origins:
                return _error(GateError("origin_rejected", "Requests from this origin are not allowed.", 403))
            return await self._transfer(request)

        @contextlib.asynccontextmanager
        async def lifespan(_: Starlette) -> AsyncIterator[None]:
            async with self.mcp.session_manager.run():
                yield

        return Starlette(
            routes=[
                Route("/healthz", healthz, methods=["GET"]),
                Route("/transfer/{ticket}", checked_transfer, methods=["GET", "PUT"]),
                Mount("/", app=protected),
            ],
            lifespan=lifespan,
        )


def main(config: Config) -> None:
    uvicorn.run(
        Adapter(config).app(),
        host=config.mcp.host,
        port=config.mcp.port,
        ssl_certfile=str(config.cert),
        ssl_keyfile=str(config.key),
        proxy_headers=False,
        server_header=False,
        log_config=None,
        access_log=False,
        timeout_graceful_shutdown=5,
    )

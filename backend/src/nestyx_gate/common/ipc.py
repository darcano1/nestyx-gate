"""Local IPC over Unix sockets, authenticated by the kernel.

A frame is ``u32 json length, u32 binary length, json, binary``. One connection
carries one call. Closing the connection cancels the call, which makes timeouts
and revocation propagate without extra protocol.

Callers are identified with ``SO_PEERCRED``: the kernel reports the uid of the
process that connected, so no shared secret is needed between the processes.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import socket
import struct
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from pathlib import Path
from typing import Any

from .errors import INTERNAL, GateError

log = logging.getLogger("nestyx_gate.ipc")

MAX_JSON = 8 * 1024 * 1024
MAX_BINARY = 1024 * 1024
CHUNK = 256 * 1024
BUFFER = 1024 * 1024
_HEADER = struct.Struct(">II")
_UCRED = struct.Struct("3i")

Json = dict[str, Any]


async def read_frame(reader: asyncio.StreamReader) -> tuple[Json, bytes] | None:
    try:
        json_len, bin_len = _HEADER.unpack(await reader.readexactly(_HEADER.size))
    except asyncio.IncompleteReadError:
        return None
    if json_len > MAX_JSON or bin_len > MAX_BINARY:
        raise GateError("ipc_frame_too_large", "IPC frame exceeds the limit.", 413)
    message = json.loads(await reader.readexactly(json_len))
    if not isinstance(message, dict):
        raise GateError("ipc_bad_frame", "IPC frame is not an object.")
    return message, await reader.readexactly(bin_len) if bin_len else b""


async def write_frame(writer: asyncio.StreamWriter, message: Json, binary: bytes = b"") -> None:
    payload = json.dumps(message, separators=(",", ":")).encode()
    if len(payload) > MAX_JSON or len(binary) > MAX_BINARY:
        raise GateError("ipc_frame_too_large", "IPC frame exceeds the limit.", 413)
    writer.write(_HEADER.pack(len(payload), len(binary)) + payload + binary)
    await writer.drain()


def peer_uid(sock: socket.socket) -> int:
    raw = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, _UCRED.size)
    return int(_UCRED.unpack(raw)[1])


class Call:
    """Server-side view of one request."""

    def __init__(
        self, params: Json, body: bytes, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self.params = params
        self.body = body
        self._reader = reader
        self._writer = writer

    async def send(self, item: Json, binary: bytes = b"") -> None:
        """Stream an item before the final result."""
        await write_frame(self._writer, {"s": item}, binary)

    async def chunks(self) -> AsyncIterator[bytes]:
        """Iterate over binary chunks sent by the client after the request."""
        while True:
            frame = await read_frame(self._reader)
            if frame is None:
                raise GateError("upload_interrupted", "The upload ended before it was complete.")
            if frame[0].get("end"):
                return
            yield frame[1]


Handler = Callable[[Call], Awaitable[Json]]


class Server:
    """Serves a method table to an allowlist of peer uids."""

    def __init__(self, path: Path, allowed_uids: Iterable[int]) -> None:
        self.path = path
        self.allowed = frozenset(allowed_uids)
        self._methods: dict[str, tuple[Handler, bool]] = {}
        self._server: asyncio.AbstractServer | None = None

    def method(self, name: str, *, uploads: bool = False) -> Callable[[Handler], Handler]:
        """Register a handler. ``uploads`` handlers consume further client frames."""

        def register(handler: Handler) -> Handler:
            self._methods[name] = (handler, uploads)
            return handler

        return register

    async def start(self) -> None:
        self.path.unlink(missing_ok=True)
        self._server = await asyncio.start_unix_server(self._serve, path=str(self.path), limit=BUFFER)
        # Access is decided by SO_PEERCRED below; the mode only has to let the
        # peer user reach the socket.
        self.path.chmod(0o666)

    async def stop(self) -> None:
        if self._server:
            self._server.close()
        self.path.unlink(missing_ok=True)

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            uid = peer_uid(writer.get_extra_info("socket"))
            if uid not in self.allowed:
                log.warning("rejected IPC peer uid=%d on %s", uid, self.path.name)
                return
            frame = await read_frame(reader)
            if frame is None:
                return
            message, body = frame
            await self._dispatch(message, body, reader, writer)
        except (ConnectionError, asyncio.IncompleteReadError, ValueError, GateError) as exc:
            log.debug("ipc connection dropped: %s", type(exc).__name__)
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    async def _dispatch(
        self, message: Json, body: bytes, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        name = str(message.get("m"))
        params = message.get("p")
        entry = self._methods.get(name)
        if entry is None or not isinstance(params, dict):
            await write_frame(writer, {"e": GateError("ipc_unknown_method", "Unknown method.").as_dict()})
            return
        handler, uploads = entry
        task = asyncio.ensure_future(handler(Call(params, body, reader, writer)))
        # A plain call sends nothing after the request, so EOF means the caller left.
        watcher = None if uploads else asyncio.ensure_future(reader.read(1))
        try:
            waiting: set[asyncio.Future[Any]] = {task} | ({watcher} if watcher else set())
            await asyncio.wait(waiting, return_when=asyncio.FIRST_COMPLETED)
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
                return
            try:
                reply: Json = {"r": task.result()}
            except GateError as exc:
                reply = {"e": exc.as_dict()}
            except Exception:
                log.exception("unhandled error in %s", name)
                reply = {"e": INTERNAL.as_dict()}
            await write_frame(writer, reply)
        finally:
            if watcher:
                watcher.cancel()
            if not task.done():
                task.cancel()


class Client:
    def __init__(self, path: Path, unavailable: str) -> None:
        self.path = path
        self._unavailable = unavailable

    async def _open(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        try:
            return await asyncio.open_unix_connection(str(self.path), limit=BUFFER)
        except OSError as exc:
            raise GateError("component_unavailable", f"The {self._unavailable} is not running.", 503) from exc

    @staticmethod
    def _result(message: Json) -> Json:
        error = message.get("e")
        if error:
            raise GateError(
                str(error.get("code")),
                str(error.get("message")),
                int(error.get("status", 400)),
                **(error.get("details") or {}),
            )
        result = message.get("r")
        return result if isinstance(result, dict) else {}

    async def call(self, method: str, params: Json | None = None, body: bytes = b"") -> Json:
        async for item, _ in self.stream(method, params, body):
            return item
        raise GateError("component_unavailable", f"The {self._unavailable} closed the connection.", 503)

    async def stream(
        self,
        method: str,
        params: Json | None = None,
        body: bytes = b"",
        upload: AsyncIterator[bytes] | None = None,
    ) -> AsyncIterator[tuple[Json, bytes]]:
        """Yield streamed items; the last item is the final result."""
        reader, writer = await self._open()
        sender: asyncio.Task[None] | None = None
        try:
            await write_frame(writer, {"m": method, "p": params or {}}, body)
            if upload is not None:
                sender = asyncio.create_task(self._send_chunks(writer, upload))
            while True:
                try:
                    frame = await read_frame(reader)
                except (ConnectionError, asyncio.IncompleteReadError):
                    frame = None
                if frame is None:
                    if sender:
                        # The upload itself may be the reason, for example a stalled client.
                        await asyncio.wait({sender}, timeout=1)
                        if sender.done() and isinstance(cause := sender.exception(), GateError):
                            raise cause
                    raise GateError(
                        "component_unavailable", f"The {self._unavailable} closed the connection.", 503
                    )
                message, binary = frame
                if "s" in message:
                    yield message["s"], binary
                    continue
                yield self._result(message), binary
                return
        finally:
            if sender:
                sender.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await sender
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    @staticmethod
    async def _send_chunks(writer: asyncio.StreamWriter, upload: AsyncIterator[bytes]) -> None:
        # On any failure the connection closes without an end marker, and the
        # receiver treats the upload as incomplete.
        try:
            async for data in upload:
                for start in range(0, len(data), CHUNK):
                    await write_frame(writer, {}, data[start : start + CHUNK])
            await write_frame(writer, {"end": True})
        except (Exception, asyncio.CancelledError):
            writer.close()
            raise

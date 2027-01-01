"""The part of the gateway that talks to servers, against the SSH server of this machine.

The lab exercises the whole gateway, but only with Linux servers and bash, because the
gateway itself needs Linux. Here the executor runs alone on the machine it connects to,
so macOS, Windows and accounts with another shell are covered too.

``lab/account.sh`` or ``lab/account.ps1`` prepares a disposable machine and writes a file;
NESTYX_SERVER tells the tests where it is.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import socket
import sys
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Any

import pytest

from nestyx_gate.common.errors import GateError
from nestyx_gate.executor.execution import Engine, Execution
from nestyx_gate.executor.ssh import SshPool, Target
from nestyx_gate.executor.transfer import Files, open_files

collect_ignore = ["test_posix.py" if sys.platform == "win32" else "test_windows.py"]

Json = dict[str, Any]
LIMIT = 100 * 1024 * 1024
#: Read once, because OpenSSH refuses clients that connect too often without a login.
HOST_KEYS: list[str] = []


class Direct:
    """In place of the tunnels: an ordinary connection."""

    frozen = False

    async def open_tcp(self, _: object, host: str, port: int) -> socket.socket:
        connection = socket.socket()
        connection.setblocking(False)
        await asyncio.get_running_loop().sock_connect(connection, (host, port))
        return connection


class Secrets:
    """In place of the vault."""

    def __init__(self) -> None:
        self.stored: dict[str, Json] = {}

    def open(self, secret_id: str, _: str) -> Json:
        return self.stored[secret_id]


class Server:
    def __init__(self, account: Json, spool: Path) -> None:
        self.account = account
        self.secrets, self.spool = Secrets(), spool
        self.pool = SshPool(Direct(), self.secrets, lambda _: None)  # type: ignore[arg-type]
        self.engine = self.new_engine()

    def new_engine(self) -> Engine:
        engine = Engine(self.pool, self.spool, lambda _: None)
        engine.frozen = False
        return engine

    async def connect(self) -> None:
        if not HOST_KEYS:
            found = await self.pool.scan_host_keys(None, self.account["host"], self.account["port"])
            HOST_KEYS.extend(key["public_key"] for key in found)
        if "key_file" in self.account:
            self.secrets.stored["key"] = {"private_key": Path(self.account["key_file"]).read_text()}
        password = {"password": self.account["password"], "host_keys": HOST_KEYS}
        binding = Target.from_json(self.target(auth="password")).binding
        self.secrets.stored["password"] = {**password, "binding": binding}

    def target(self, auth: str = "", login_shell: bool = False) -> Json:
        auth = auth or self.account["auth"]
        return {
            "server_id": "srv_0",
            "host": self.account["host"],
            "port": self.account["port"],
            "username": self.account["user"],
            "auth": {"kind": auth, "secret_id": auth},
            "host_keys": HOST_KEYS,
            "platform": self.account["platform"],
            "login_shell": login_shell,
        }

    def params(self, command: str, kind: str, **options: Any) -> Json:
        params = {"id": f"job_{secrets.token_hex(8)}", "agent_id": "agt_0", "started_at": time.time()}
        return {**params, "kind": kind, "command": command, "target": self.target(), **options}

    def launch(self, command: str, kind: str = "command", **options: Any) -> Execution:
        return self.engine.launch(self.params(command, kind, **options))

    async def run(self, command: str, kind: str = "command", **options: Any) -> Execution:
        return await finished(self.launch(command, kind, **options))

    def files(self, *roots: str) -> AbstractAsyncContextManager[Files]:
        return open_files(self.pool, Target.from_json(self.target()), list(roots) or None)


async def finished(item: Execution, seconds: float = 90) -> Execution:
    assert item.task
    await asyncio.wait_for(asyncio.shield(item.task), seconds)
    return item


async def until(condition: Callable[[], Awaitable[bool]], seconds: float = 20) -> None:
    async with asyncio.timeout(seconds):
        while not await condition():
            await asyncio.sleep(0.3)


def stdout(item: Execution) -> str:
    return str(item.out.read(0, LIMIT)["text"])


def stderr(item: Execution) -> str:
    return str(item.err.read(0, LIMIT)["text"])


async def shows(session: Execution, text: str) -> None:
    """Wait until a terminal shows the text."""

    async def shown() -> bool:
        return text in stdout(session) + session.out.partial()

    try:
        await until(shown)
    except TimeoutError:
        pytest.fail(f"The terminal does not show {text!r} but: {stdout(session) + session.out.partial()}")


async def chunks(data: bytes) -> AsyncIterator[bytes]:
    for start in range(0, len(data), 65536):
        yield data[start : start + 65536]


async def content(files: Files, path: str) -> bytes:
    return b"".join([part async for part in files.read(path, LIMIT)])


async def code(work: Awaitable[Any]) -> str:
    """The code of the error that the work ends with, or an empty text."""
    try:
        await work
    except GateError as exc:
        return exc.code
    return ""


@pytest.fixture
async def server(tmp_path: Path) -> AsyncIterator[Server]:
    described = os.environ.get("NESTYX_SERVER")
    assert described, "Prepare a disposable machine with lab/account.sh and set NESTYX_SERVER."
    server = Server(json.loads(Path(described).read_text(encoding="utf-8-sig")), tmp_path)
    await server.connect()
    yield server
    await server.engine.stop()
    await server.pool.close()

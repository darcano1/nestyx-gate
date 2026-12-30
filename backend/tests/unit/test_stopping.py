"""Remote job scripts, bounded replies and decisions that must survive a wait."""

from __future__ import annotations

import asyncio
import os
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import asyncssh
import pytest
from fastapi import Response

from nestyx_gate.common.errors import GateError
from nestyx_gate.control import schemas
from nestyx_gate.control.api import accounts
from nestyx_gate.control.db import Database, migrate
from nestyx_gate.control.security import Throttle
from nestyx_gate.executor.execution import _KILL, _LAUNCH, Engine, wrap_windows
from nestyx_gate.executor.ssh import run_limited
from nestyx_gate.netd.egress import ruleset

JOB = "job_0123456789abcdef"


def script(home: Path, text: str, data: str = "") -> str:
    done = subprocess.run(
        ["sh", "-c", text], input=data, capture_output=True, text=True, env={**os.environ, "HOME": str(home)}
    )
    return done.stdout.strip()


def start(home: Path, command: str, limit: int = 100) -> None:
    assert script(home, _LAUNCH.format(id=JOB, login="", limit=limit), command + "\n") == "started"


def alive(marker: str) -> bool:
    return subprocess.run(["pgrep", "-f", marker], capture_output=True).returncode == 0


# -- jobs on the server ---------------------------------------------------------


def test_stop_script_reports_what_is_true(tmp_path: Path) -> None:
    kill = _KILL.format(id=JOB)
    assert script(tmp_path, kill) == "missing"
    # The second child ignores the polite signal, and its parent is gone.
    start(tmp_path, "(trap '' TERM; exec sleep 8231) & sleep 8232")
    time.sleep(0.5)
    assert alive("^sleep 8231$")
    assert script(tmp_path, kill) == "stopped"
    assert not alive("^sleep 823[12]$")
    assert script(tmp_path, kill) == "stopped"


def test_stop_script_spares_a_recycled_process_id(tmp_path: Path) -> None:
    stranger = subprocess.Popen(["sleep", "8233"], start_new_session=True)
    try:
        directory = tmp_path / ".nestyx-gate/jobs" / JOB
        directory.mkdir(parents=True)
        (directory / "pid").write_text(f"{stranger.pid}\n")
        assert script(tmp_path, _KILL.format(id=JOB)) == "stopped"
        assert stranger.poll() is None
        (directory / "pid").write_text("1; touch /tmp/x\n")
        assert script(tmp_path, _KILL.format(id=JOB)) == "missing"
    finally:
        stranger.kill()
        stranger.wait()


def test_job_ends_itself_after_its_time(tmp_path: Path) -> None:
    """Without any help from the gateway, even if it ignores the first signal."""
    start(tmp_path, "trap '' TERM; sleep 8234; sleep 8235", limit=1)
    assert alive("^sleep 8234$")
    deadline = time.time() + 25
    while alive("^sleep 823[45]$"):
        assert time.time() < deadline
        time.sleep(0.5)


# -- a hostile server -------------------------------------------------------------


async def _answers(process: asyncssh.SSHServerProcess[bytes]) -> None:
    try:
        if process.command == "endless":
            while True:
                process.stdout.write(b"x" * 65536)
                await process.stdout.drain()
        process.stdout.write(b"fine")
        if process.command == "no status":
            process.close()
        else:
            process.exit(0)
    except (asyncssh.Error, OSError):
        pass


async def test_replies_of_a_server_are_limited() -> None:
    class Open(asyncssh.SSHServer):
        def begin_auth(self, username: str) -> bool:
            return False

    server = await asyncssh.listen(
        "127.0.0.1",
        0,
        server_factory=Open,
        server_host_keys=[asyncssh.generate_private_key("ssh-ed25519")],
        process_factory=_answers,
        encoding=None,
    )
    async with (
        server,
        asyncssh.connect("127.0.0.1", server.get_port(), known_hosts=None, config=None, username="x") as link,
    ):
        assert await run_limited(link, "good") == (b"fine", b"")
        with pytest.raises(OSError, match="oversized"):
            async with asyncio.timeout(10):
                await run_limited(link, "endless")
        with pytest.raises(OSError, match="no exit status"):
            await run_limited(link, "no status")


# -- the engine -------------------------------------------------------------------


def test_cancel_overtakes_start(tmp_path: Path) -> None:
    engine = Engine(None, tmp_path, lambda _: None)  # type: ignore[arg-type]
    engine.frozen = False
    engine.forbid([JOB])
    with pytest.raises(GateError) as caught:
        engine.launch({"id": JOB, "kind": "job", "agent_id": "a", "target": {}})
    assert caught.value.code == "cancelled"


@pytest.mark.parametrize("shell", ["cmd", "powershell"])
def test_windows_directory_cannot_add_commands(shell: str) -> None:
    for name in ('C:\\a" & calc & "', "C:\\%TEMP%", "C:\\$(calc)", "C:\\a`b", "C:\\a\u201d; calc", "C:\\a|b"):
        with pytest.raises(GateError) as caught:
            wrap_windows(shell, "dir", name, True)
        assert caught.value.code == "invalid_path"


def test_windows_command_lines() -> None:
    folder = r"D:\Web Sites\it's"
    assert wrap_windows("cmd", "a & b", None, True) == "a & b"
    # Nothing runs elsewhere if the directory is missing, not even 'b'.
    assert wrap_windows("cmd", "a & b", folder, True) == rf'pushd "{folder}" || exit 1& a & b'
    assert wrap_windows("powershell", "a; b", folder, True) == (
        r"Set-Location -LiteralPath 'D:\Web Sites\it''s' -ErrorAction Stop; a; b"
    )
    # Without a full shell an uploaded whoami.bat must not replace whoami.
    guard = 'set "NoDefaultCurrentDirectoryInExePath=1"'
    assert wrap_windows("cmd", "whoami", None, False) == f"{guard}& whoami"
    assert wrap_windows("cmd", "whoami", folder, False) == rf'{guard}& pushd "{folder}" || exit 1& whoami'
    assert wrap_windows("powershell", "whoami", None, False) == "whoami"


# -- the firewall for openvpn -------------------------------------------------------


def test_openvpn_rules_touch_nobody_else() -> None:
    text = ruleset(
        "t", 991, {60578: [("192.0.2.1", 1194, "udp")], 60579: [("2001:db8::1", 443, "tcp6-client")]}
    )
    assert "meta skgid 60578 ip daddr 192.0.2.1 udp dport 1194 accept" in text
    assert "meta skgid 60579 ip6 daddr 2001:db8::1 tcp dport 443 accept" in text
    output = text.split("chain output {")[1]
    assert "policy accept;" in output
    # Packets without a socket match no user id, so the rule has to be a positive one.
    assert "meta skuid 991 jump openvpn" in output
    assert "!=" not in text


# -- sign-in ------------------------------------------------------------------------


@pytest.mark.parametrize("change", [{"password_hash": "new"}, {"disabled": 1}])
async def test_sign_in_loses_against_a_reset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: dict[str, Any]
) -> None:
    """The password is right when the check starts, and no longer valid when it ends."""
    migrate(tmp_path / "control.db")
    database = Database(tmp_path / "control.db")
    user = {"id": "usr_1", "username": "eve", "password_hash": "old", "role": "admin", "created_at": 1.0}
    database.insert("users", user)

    async def slow(_: str | None, __: str) -> bool:
        database.update("users", "usr_1", change)
        return True

    monkeypatch.setattr(accounts, "verify_password", slow)
    gate: Any = SimpleNamespace(
        db=database,
        audit=SimpleNamespace(record=lambda *_, **__: None),
        config=SimpleNamespace(trusted_proxies=()),
    )
    request: Any = SimpleNamespace(client=SimpleNamespace(host="192.0.2.9"), headers={})
    body = schemas.LoginIn(username="eve", password="correct-horse-battery-1")
    with pytest.raises(GateError) as caught:
        await accounts.login(body, request, Response(), gate, Throttle())
    assert caught.value.code == "invalid_login"
    assert database.value("SELECT count(*) FROM web_sessions") == 0
    database.close()

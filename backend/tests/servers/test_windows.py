"""Windows servers, with cmd or PowerShell as the default shell of OpenSSH.

The tests run as an administrator on the server itself. The account the gateway uses is
an ordinary one.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tarfile
import time
from collections.abc import Iterator
from pathlib import Path

import asyncssh
import pytest

from nestyx_gate.common.errors import GateError
from nestyx_gate.common.remote import DIAGNOSTICS, build_diagnostic, match_words, quote_words
from nestyx_gate.executor.execution import Execution
from nestyx_gate.executor.ssh import Target, windows_shell
from nestyx_gate.executor.transfer import open_files

from .conftest import LIMIT, Server, chunks, code, content, finished, shows, stderr, stdout, until


def has_cmd(server: Server) -> bool:
    return bool(server.account["shell"] == "cmd")


@pytest.fixture
def base(server: Server) -> Iterator[str]:
    """Only ``open`` is allowed. The account itself may read and write everything here."""
    path = Path(f"C:/nestyx-{secrets.token_hex(4)}")
    for name in ("open/sub", "open2", "closed"):
        (path / name).mkdir(parents=True)
        (path / name / "secret.txt").write_text("TOP")
    for link, target in (
        (["/J", rf"{path}\open\junction"], rf"{path}\closed"),
        (["/D", rf"{path}\open\dirlink"], rf"{path}\closed"),
        ([rf"{path}\open\filelink.txt"], rf"{path}\closed\secret.txt"),
    ):
        subprocess.run(["cmd", "/c", "mklink", *link, target], check=True, capture_output=True)
    grant = [str(path), "/grant", f"{server.account['user']}:(OI)(CI)M", "/T", "/Q"]
    subprocess.run(["icacls", *grant], check=True, capture_output=True)
    yield path.as_posix()
    shutil.rmtree(path, ignore_errors=True)


def pings() -> int:
    """Programs started by the tests that are still there."""
    found = subprocess.run(["tasklist", "/FI", "IMAGENAME eq ping.exe"], capture_output=True, text=True)
    return found.stdout.lower().count("ping.exe")


async def no_pings() -> bool:
    return not pings()


async def restricted(server: Server, root: str, template: str, command: str, folder: str = "") -> Execution:
    """What control does with a command under a policy that allows ``template`` below ``root``."""
    words, positions = match_words(command, [template], [root], windows=True)
    async with server.files(root) as files:
        for position in positions:
            words[position] = await files.resolve(words[position])
        directory = await files.resolve(folder) if folder else None
    return await server.run(quote_words(words, windows=True), directory=directory)


# -- connections and commands ---------------------------------------------------


async def test_the_server_is_recognised(server: Server) -> None:
    target = Target.from_json(server.target())
    result = await server.pool.test(target)
    print(result["server_version"])
    assert result["platform"] == "windows"
    async with server.pool.use(target) as connection:
        assert await windows_shell(connection) == server.account["shell"]


async def test_login_with_a_key(server: Server) -> None:
    key = asyncssh.generate_private_key("ssh-ed25519")
    server.secrets.stored["key"] = {"private_key": key.export_private_key().decode()}
    await server.run("mkdir .ssh")
    async with server.files() as files:
        await files.write(".ssh/authorized_keys", chunks(key.export_public_key()), LIMIT, None)
    done = await server.run("whoami", target=server.target(auth="key"))
    assert stdout(done).strip().endswith(f"\\{server.account['user']}"), stderr(done)


async def test_result_of_a_command(server: Server) -> None:
    command = (
        "echo out& echo err 1>&2& exit 7"
        if has_cmd(server)
        else "'out'; [Console]::Error.WriteLine('err'); exit 7"
    )
    done = await server.run(command, full=True)
    assert (done.state, done.exit_code) == ("failed", 7)
    assert (stdout(done).split(), stderr(done).split()) == (["out"], ["err"])


async def test_working_directory_and_standard_input(server: Server, base: str) -> None:
    folder = Path(base, "open", "it's a test")
    folder.mkdir()
    show = "cd" if has_cmd(server) else "(Get-Location).Path"
    done = await server.run(show, directory=str(folder), full=True)
    assert stdout(done).strip() == str(folder)
    done = await server.run("findstr x", stdin="axa\r\nbbb\r\n", full=True)
    assert stdout(done).strip() == "axa"
    # No part of a command runs elsewhere.
    separator = "&" if has_cmd(server) else ";"
    done = await server.run(f"echo one{separator} echo two", directory=f"{folder}\\missing", full=True)
    assert done.exit_code == 1
    assert "one" not in stdout(done) and "two" not in stdout(done)


async def test_words_of_restricted_commands_are_literal(server: Server, base: str) -> None:
    script = Path(base, "open", "words.py")
    script.write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\n")
    words = ["a,b", "=x", "@y", "a=b,c", "-o=x", "C:\\x\\y", "1,2,3", "+z", "a@b.example.com"]
    line = quote_words([sys.executable, "-I", str(script), *words], windows=True)
    done = await server.run(line)
    assert json.loads(stdout(done)) == words, stderr(done)


async def test_a_command_ends_with_its_time(server: Server) -> None:
    started = time.monotonic()
    done = await server.run("ping -n 60 127.0.0.1", timeout=4)
    assert (done.state, done.reason) == ("timed_out", "time_limit")
    assert time.monotonic() - started < 20
    await until(no_pings)


# -- jobs and terminals ---------------------------------------------------------


async def test_a_job(server: Server) -> None:
    command = (
        "(for /L %i in (1,1,6) do @echo line %i& ping -n 2 127.0.0.1 >nul)& exit 5"
        if has_cmd(server)
        else '1..6 | ForEach-Object { "line $_"; Start-Sleep 1 }; exit 5'
    )
    job = await server.run(command, "job", full=True)
    assert (job.state, job.exit_code) == ("failed", 5), (job.reason, stderr(job))
    assert [line.strip() for line in stdout(job).splitlines()] == [f"line {i}" for i in range(1, 7)]


async def test_cancelling_a_job(server: Server) -> None:
    job = server.launch("ping -n 60 127.0.0.1", "job")

    async def running() -> bool:
        return pings() == 1

    await until(running)
    await server.engine.cancel([job], "cancelled_by_agent")
    assert (job.state, job.reason) == ("cancelled", "cancelled_by_agent")
    await until(no_pings)


async def test_a_job_is_lost_with_its_connection(server: Server) -> None:
    """Its program goes on without the gateway."""
    job = server.launch("ping -n 60 127.0.0.1", "job")

    async def running() -> bool:
        return pings() == 1

    await until(running)
    await server.pool.close()
    await finished(job)
    assert (job.state, job.reason) == ("lost", "connection_lost")
    subprocess.run(["taskkill", "/F", "/IM", "ping.exe"], capture_output=True)


async def test_a_terminal_keeps_its_state(server: Server) -> None:
    session = server.launch("", "session")

    async def connected() -> bool:
        return session.process is not None

    await until(connected)
    await shows(session, ">")
    server.engine.write(session, "set NGX=4242\r" if has_cmd(server) else "$NGX = 4242\r")
    await asyncio.sleep(1)
    server.engine.write(session, "echo [%NGX%]\r" if has_cmd(server) else '"[$NGX]"\r')
    await shows(session, "[4242]")
    assert "\x1b" not in stdout(session)
    server.engine.write(session, "exit\r")
    assert (await finished(session)).state == "succeeded"


# -- diagnostics ----------------------------------------------------------------


@pytest.mark.parametrize("name", DIAGNOSTICS)
async def test_diagnostics(server: Server, name: str) -> None:
    if "windows" not in DIAGNOSTICS[name].scripts:
        pytest.skip("not offered on windows")
    if "containers" in name or "container" in DIAGNOSTICS[name].parameters:
        pytest.skip("needs Docker")
    arguments = {"service": "sshd"} if "service" in DIAGNOSTICS[name].parameters else {}
    done = await server.run(build_diagnostic(name, arguments, "windows", []))
    assert done.exit_code == 0, (stdout(done)[:500], stderr(done))
    expected = {
        "system_info": r"(?s)Windows (Server|10 or 11) .*start: \d.*TotalPhysicalMemory +: \d{9}",
        "disk_usage": r"(?m)^C:\\ .* NTFS +\d+ +\d+",
        "processes": r"(?m)^ *\d+ .* sshd\s*$",
        "listening_ports": r":22 .*LISTENING",
        "service_status": r"RUNNING",
    }[name]
    assert re.search(expected, stdout(done)), stdout(done)


# -- files ----------------------------------------------------------------------


async def test_files(server: Server, base: str) -> None:
    root = f"{base}/open/sub"
    async with server.files(root) as files:
        path = f"{root}/caff\u00e8 it's.yml"
        assert await files.write(path, chunks(b"one\n"), LIMIT, None) == {"path": path, "bytes": 4}
        await files.write(path.replace("/", "\\"), chunks(b"second\n"), LIMIT, None)
        assert await content(files, path) == b"second\n"
        entries = {entry["name"]: entry for entry in (await files.listing(root))["entries"]}
        assert set(entries) == {"caff\u00e8 it's.yml", "secret.txt"}
        assert (entries["secret.txt"]["type"], entries["secret.txt"]["size"]) == ("file", 3)
        data = os.urandom(30 * 1024 * 1024)
        await files.write(f"{root}/large.bin", chunks(data), LIMIT, None)
        assert await content(files, f"{root}/large.bin") == data


async def test_directories(server: Server, base: str, tmp_path: Path) -> None:
    archive = tmp_path / "a.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        for name in ("app/run.cmd", "app/Data/a.txt", "app/data/b.txt"):
            info = tarfile.TarInfo(name)
            info.size = len(name)
            tar.addfile(info, io.BytesIO(name.encode()))
    async with server.files(f"{base}/open") as files:
        assert (await files.unpack(f"{base}/open/new", archive, LIMIT))["files"] == 3
        assert (await files.pack(f"{base}/open/new", tmp_path / "b.tar.gz", LIMIT))["files"] == 3
        packed = await files.pack(f"{base}/open", tmp_path / "c.tar.gz", LIMIT)
        assert packed["skipped_links"] == 3
    with tarfile.open(tmp_path / "b.tar.gz") as tar:
        names = {m.name.split("/", 1)[1].lower() for m in tar if m.isfile()}
        assert names == {"app/run.cmd", "app/data/a.txt", "app/data/b.txt"}
    with tarfile.open(tmp_path / "c.tar.gz") as tar:
        assert not [name for name in tar.getnames() if "link" in name or "junction" in name]


async def test_no_way_out_of_an_allowed_directory(server: Server, base: str, tmp_path: Path) -> None:
    root = f"{base}/open"
    ways = [
        f"{base}/closed/secret.txt",
        f"{root}/../closed/secret.txt",
        f"{root}\\..\\closed\\secret.txt",
        f"{root}/junction/secret.txt",
        f"{root}/JUNCTION/secret.txt",
        f"{root}/dirlink/secret.txt",
        f"{root}/filelink.txt",
        f"//?/{base}/closed/secret.txt",
        "\\\\.\\" + f"{base}/closed/secret.txt".replace("/", "\\"),
        f"//127.0.0.1/C$/{base[3:]}/closed/secret.txt",
        f"/{base}/closed/secret.txt",
        f"C:{base[3:]}/closed/secret.txt",
        f"{root}/junction /secret.txt",
        f"{root}/junction./secret.txt",
        f"{root}/junction::$INDEX_ALLOCATION/secret.txt",
        f"{base}/open2/secret.txt",
        f"{root}/.. /closed/secret.txt",
        ".ssh/authorized_keys",
    ]
    async with server.files(root) as files:
        for path in ways:
            with pytest.raises((GateError, asyncssh.SFTPError)) as caught:
                await content(files, path)
            print(path, "->", getattr(caught.value, "code", caught.value))
        for name in ("junction", "dirlink"):
            assert await code(files.listing(f"{root}/{name}")) == "path_not_allowed"
            assert (
                await code(files.write(f"{root}/{name}/new", chunks(b"x"), LIMIT, None)) == "path_not_allowed"
            )
            with tarfile.open(tmp_path / "a.tar.gz", "w:gz") as tar:
                tar.addfile(tarfile.TarInfo(f"{name}/new"))
            assert await code(files.unpack(root, tmp_path / "a.tar.gz", LIMIT)) == "path_not_allowed"
    for path in ways:
        with pytest.raises((GateError, asyncssh.SFTPError)):
            await restricted(server, root, "type {path}", f'type "{path}"')
    assert sorted(p.name for p in Path(base, "closed").iterdir()) == ["secret.txt"]


async def test_restricted_commands(server: Server, base: str) -> None:
    root = f"{base}/open"
    for path in (f"{root}/sub/secret.txt", f"{root}/sub/secret.txt".replace("/", "\\")):
        assert stdout(await restricted(server, root, "type {path}", f"type {path}")).strip() == "TOP"
    # Neither shell may take a comma for the end of a word.
    Path(base, "open", "x,", "sub").mkdir(parents=True)
    Path(base, "open", "x,", "sub", "a.txt").write_text("MINE")
    done = await restricted(server, root, "type {path}", f"type {root}/x,/sub/a.txt")
    assert stdout(done).strip() == "MINE", stderr(done)
    with pytest.raises(GateError, match="special meaning"):
        await restricted(server, root, "type {path}", f"type {root}/CON")


async def test_an_uploaded_program_does_not_replace_a_real_one(server: Server, base: str) -> None:
    root = f"{base}/open"
    async with server.files(root) as files:
        await files.write(f"{root}/whoami.bat", chunks(b"@echo PLANTED\r\n"), LIMIT, None)
    done = await restricted(server, root, "whoami", "whoami", root)
    assert stdout(done).strip().endswith(f"\\{server.account['user']}"), stderr(done)
    # A full shell behaves like the shell of the server always does.
    done = await server.run("whoami", directory=root.replace("/", "\\"), full=True)
    assert ("PLANTED" in stdout(done)) is has_cmd(server)


async def test_the_link_check_works_for_this_account(server: Server, base: str) -> None:
    async with open_files(server.pool, Target.from_json(server.target()), None) as files:
        assert files._links
        assert await files._links.is_link(f"/{base}/open/junction")
        assert await files._links.is_link(f"/{base}/open/filelink.txt")
        assert not await files._links.is_link(f"/{base}/open/sub")
        assert not await files._links.is_link(f"/{base}/open/missing")

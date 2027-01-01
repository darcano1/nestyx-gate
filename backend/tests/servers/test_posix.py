"""Linux and macOS servers, with whatever shell the account has."""

from __future__ import annotations

import asyncio
import io
import os
import re
import secrets
import tarfile
from pathlib import Path
from typing import Any

import asyncssh
import pytest

from nestyx_gate.common.errors import GateError
from nestyx_gate.common.remote import DIAGNOSTICS, build_diagnostic, quote, quote_words
from nestyx_gate.control.workflows import render_workflow
from nestyx_gate.executor.execution import _LAUNCH, Execution, _sh
from nestyx_gate.executor.ssh import Target, run_limited

from .conftest import LIMIT, Server, chunks, code, content, finished, shows, stderr, stdout, until


async def folder(server: Server, filling: str = "true") -> str:
    """A new directory, and a command that fills it."""
    path = f"{server.account['home']}/it's {secrets.token_hex(4)}"
    made = await server.run(f"mkdir {quote(path)} && cd {quote(path)} && {filling}")
    assert made.exit_code == 0, stderr(made)
    return path


async def processes(server: Server, pattern: str) -> int:
    return len(stdout(await server.run(f"pgrep -f {quote(pattern)}")).split())


# -- connections and commands ---------------------------------------------------


async def test_the_server_is_recognised(server: Server) -> None:
    result = await server.pool.test(Target.from_json(server.target()))
    assert result["platform"] == server.account["platform"]
    assert stdout(await server.run('echo "$SHELL"')).strip() == server.account["shell"]


async def test_login_with_a_password(server: Server) -> None:
    done = await server.run("whoami", target=server.target(auth="password"))
    assert stdout(done).strip() == server.account["user"]


async def test_result_of_a_command(server: Server) -> None:
    done = await server.run("echo out\u00e8; echo err >&2; exit 7")
    assert (done.state, done.exit_code) == ("failed", 7)
    assert (stdout(done), stderr(done)) == ("out\u00e8\n", "err\n")


async def test_working_directory_and_standard_input(server: Server) -> None:
    path = await folder(server, "mkdir 'caff\u00e8 \"1\"'") + '/caff\u00e8 "1"'
    done = await server.run("pwd; cat", directory=path, stdin="a\nb")
    assert stdout(done) == f"{path}\na\nb"
    # Not even the first command runs elsewhere.
    done = await server.run("echo one; echo two", directory=f"{path}/missing")
    assert (done.exit_code, stdout(done)) == (1, "")


async def test_words_of_restricted_commands_are_literal(server: Server) -> None:
    words = ["=ls", "a:=ls", "-o=ls", "~", "*", "{a,b}", "$HOME", "%1", "^x", "a b", "it's", "#", ";id", ""]
    done = await server.run(quote_words(["printf", "[%s]", *words]))
    assert stdout(done) == "".join(f"[{word}]" for word in words)


@pytest.mark.parametrize("kind", ["command", "job"])
async def test_login_shell_reads_the_profile(server: Server, kind: str) -> None:
    name = ".zprofile" if "zsh" in server.account["shell"] else ".profile"
    await server.run(f"echo 'export FROM_PROFILE=yes' > {quote(server.account['home'] + '/' + name)}")
    for login, expected in ((False, "[]\n"), (True, "[yes]\n")):
        done = await server.run('echo "[$FROM_PROFILE]"', kind, target=server.target(login_shell=login))
        assert stdout(done) == expected


async def test_a_command_ends_with_its_time(server: Server) -> None:
    done = await server.run("echo begin; exec sleep 8301", timeout=2)
    assert (done.state, done.reason, stdout(done)) == ("timed_out", "time_limit", "begin\n")

    async def gone() -> bool:
        return not await processes(server, "^sleep 8301$")

    await until(gone)


# -- jobs -----------------------------------------------------------------------

COUNT = "i=0; while [ $i -lt 8 ]; do i=$((i+1)); echo line $i; echo error $i >&2; sleep 1; done; exit 5"


def assert_counted(job: Execution) -> None:
    assert (job.state, job.exit_code) == ("failed", 5), (job.reason, stderr(job))
    assert stdout(job).splitlines() == [f"line {i}" for i in range(1, 9)]
    assert stderr(job).splitlines() == [f"error {i}" for i in range(1, 9)]


async def test_a_job_outlives_its_connection(server: Server) -> None:
    job = server.launch(COUNT, "job")
    await asyncio.sleep(2.5)
    await server.pool.close()
    assert_counted(await finished(job))
    assert (await server.run(f"test ! -e .nestyx-gate/jobs/{job.id}")).exit_code == 0


async def test_a_job_outlives_the_gateway(server: Server) -> None:
    params = server.params(COUNT, "job", directory="/tmp")
    server.engine.launch(params)
    await asyncio.sleep(2.5)
    await server.engine.stop()
    await server.pool.close()
    await asyncio.sleep(2)
    server.engine = server.new_engine()
    assert_counted(await finished(server.engine.resume(params, None)))


async def test_a_quiet_job_is_not_taken_for_dead(server: Server) -> None:
    done = await server.run("sleep 12; echo late", "job")
    assert (done.state, stdout(done)) == ("succeeded", "late\n"), done.reason


async def test_cancelling_ends_every_process_of_a_job(server: Server) -> None:
    job = server.launch("sh -c \"trap '' TERM; exec sleep 8311\" & sleep 8312", "job")

    async def running() -> bool:
        return await processes(server, "^sleep 831[12]$") == 2

    await until(running)
    await server.engine.cancel([job], "cancelled_by_agent")
    assert (job.state, job.reason) == ("cancelled", "cancelled_by_agent")
    assert not await processes(server, "^sleep 831[12]$")


async def test_time_limit_of_a_job(server: Server) -> None:
    done = await server.run("trap '' TERM; echo begin; sleep 8321; sleep 8322", "job", timeout=3)
    assert (done.state, done.reason, stdout(done)) == ("timed_out", "time_limit", "begin\n")
    assert not await processes(server, "^sleep 832[12]$")


async def test_a_job_ends_itself_without_the_gateway(server: Server) -> None:
    launcher = _LAUNCH.format(id=f"job_{secrets.token_hex(8)}", login="", limit=1)
    async with server.pool.use(Target.from_json(server.target())) as connection:
        script = b"trap '' TERM; sleep 8331; sleep 8332\n"
        assert (await run_limited(connection, _sh(launcher), script))[0] == b"started\n"
    assert await processes(server, "^sleep 8331$") == 1

    async def gone() -> bool:
        return not await processes(server, "^sleep 833[12]$")

    await until(gone, 30)


async def test_a_job_that_something_else_killed(server: Server) -> None:
    job = server.launch("echo begin; sleep 8341", "job")

    async def running() -> bool:
        return await processes(server, "^sleep 8341$") == 1

    await until(running)
    await server.run(f"pkill -KILL -f {quote(f'{job.id}/wrap')}; pkill -f '^sleep 8341$'")
    await finished(job)
    assert (job.state, job.reason, stdout(job)) == ("failed", "killed_on_server", "begin\n")


async def test_a_workflow(server: Server) -> None:
    workflow: dict[str, Any] = {
        "parameters": [{"name": "tag", "pattern": ".*", "default": None}],
        "steps": [
            {"name": "It's first", "command": 'pwd; echo "[$PARAM_TAG]"', "continue_on_error": False},
            {"name": "May fail", "command": "cd /; exit 3", "continue_on_error": True},
            {"name": "Fails", "command": "pwd; exit 4", "continue_on_error": False},
            {"name": "Never", "command": "echo never", "continue_on_error": False},
        ],
    }
    for tag in ("v1.2.3", "=ls", "a'; id; '"):
        done = await server.run(render_workflow(workflow, {"tag": tag}), "job", directory="/usr/bin")
        assert (done.state, done.exit_code, stderr(done)) == ("failed", 4, "")
        assert stdout(done).splitlines() == [
            "==> [1/4] It's first",
            "/usr/bin",
            f"[{tag}]",
            "==> [2/4] May fail",
            "==> [2/4] failed with exit code 3",
            "==> [3/4] Fails",
            "/usr/bin",
            "==> [3/4] failed with exit code 4",
        ]


# -- terminals ------------------------------------------------------------------


async def test_a_terminal_keeps_its_state(server: Server) -> None:
    session = server.launch("", "session")

    async def connected() -> bool:
        return session.process is not None

    await until(connected)
    await shows(session, "%" if "zsh" in server.account["shell"] else "$")
    server.engine.write(session, "cd /usr/bin && MARK=o''k\n")
    server.engine.write(session, 'echo "$MARK:$(pwd):$(tput cols)"\n')
    await shows(session, "ok:/usr/bin:160")
    server.engine.write(session, "sleep 8351\n")
    await asyncio.sleep(1)
    server.engine.write(session, "\x03")
    server.engine.write(session, "echo inter''rupted\n")
    await shows(session, "interrupted")
    assert not await processes(server, "^sleep 8351$")
    assert "\x1b" not in stdout(session)
    server.engine.write(session, "exit 0\n")
    assert (await finished(session)).state == "succeeded"


# -- diagnostics ----------------------------------------------------------------

SERVICE = {"linux": "ssh.service", "macos": "com.openssh.sshd"}


@pytest.mark.parametrize("name", DIAGNOSTICS)
async def test_diagnostics(server: Server, name: str) -> None:
    platform, repository = server.account["platform"], ""
    if platform not in DIAGNOSTICS[name].scripts:
        pytest.skip(f"not offered on {platform}")
    if "containers" in name or "container" in DIAGNOSTICS[name].parameters:
        pytest.skip("needs Docker")
    if "directory" in DIAGNOSTICS[name].parameters:
        repository = await folder(
            server,
            "git init -q . && touch new && "
            "git -c user.name=x -c user.email=x@example.com commit -q --allow-empty -m 'First commit'",
        )
    values = {"service": SERVICE[platform], "lines": 5, "directory": repository}
    arguments = {key: values[key] for key in DIAGNOSTICS[name].parameters}
    done = await server.run(build_diagnostic(name, arguments, platform, [server.account["home"]]))
    assert done.exit_code == 0, stderr(done)
    expected = {
        "system_info": r"load average",
        "disk_usage": r"(?m)^Filesystem.*\n(.*\n)*.* /$",
        "memory": r"Mem:|hw\.memsize: \d+",
        "processes": r"(?s)PID.*USER.*%CPU",
        "listening_ports": r"[.:]22 .*LISTEN|LISTEN.*:22 ",
        "service_status": r"state = |Active: active",
        "git_status": r"(?s)^## .*\?\? new",
        "git_log": r"First commit",
    }.get(name, "")
    assert re.search(expected, stdout(done)), stdout(done)


# -- files ----------------------------------------------------------------------


async def test_files(server: Server) -> None:
    root = await folder(server)
    async with server.files(root) as files:
        path = f"{root}/caff\u00e8 it's.yml"
        assert await files.write(path, chunks(b"one\n"), LIMIT, 0o640) == {"path": path, "bytes": 4}
        await files.write(path, chunks(b"second\n"), LIMIT, None)
        assert await content(files, path) == b"second\n"
        [entry] = (await files.listing(root))["entries"]
        assert (entry["name"], entry["size"], entry["mode"]) == ("caff\u00e8 it's.yml", 7, "-rw-r-----")
        data = os.urandom(30 * 1024 * 1024)
        await files.write(f"{root}/large.bin", chunks(data), LIMIT, None)
        assert await content(files, f"{root}/large.bin") == data


async def test_directories(server: Server, tmp_path: Path) -> None:
    root, archive = f"{await folder(server)}/new", tmp_path / "a.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        for name, mode in (("app/run.sh", 0o755), ("app/Data/a.txt", 0o644), ("app/data/b.txt", 0o600)):
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(name), mode
            tar.addfile(info, io.BytesIO(name.encode()))
    async with server.files(server.account["home"]) as files:
        assert (await files.unpack(root, archive, LIMIT))["files"] == 3
        await server.run("ln -s /etc app/link", directory=root)
        packed = await files.pack(root, tmp_path / "b.tar.gz", LIMIT)
        assert (packed["files"], packed["skipped_links"]) == (3, 1)
    with tarfile.open(tmp_path / "b.tar.gz") as tar:
        # macOS does not distinguish "Data" and "data".
        members = {m.name.split("/", 1)[1].lower(): m for m in tar if m.isfile()}
        assert set(members) == {"app/run.sh", "app/data/a.txt", "app/data/b.txt"}
        assert members["app/run.sh"].mode & 0o111
        found = tar.extractfile(members["app/data/a.txt"])
        assert found and found.read() == b"app/Data/a.txt"


async def test_no_way_out_of_an_allowed_directory(server: Server, tmp_path: Path) -> None:
    base = await folder(
        server,
        "mkdir -p open/sub open2 closed && "
        "for d in open/sub open2 closed; do echo TOP > $d/secret.txt; done && "
        "ln -s ../closed open/link && ln -s ../closed/secret.txt open/file && ln -s sub open/inner",
    )
    ways = [
        f"{base}/closed/secret.txt",
        f"{base}/open/../closed/secret.txt",
        f"{base}/open/link/secret.txt",
        f"{base}/open/LINK/secret.txt",
        f"{base}/open/sub/../link/secret.txt",
        f"{base}/open/file",
        f"{base}/open/FILE",
        f"{base}/open2/secret.txt",
        f"{base}/OPEN/../closed/secret.txt",
        f"/System/Volumes/Data{base}/closed/secret.txt",
        ".ssh/authorized_keys",
        f"{server.account['home']}/.ssh/authorized_keys",
    ]
    async with server.files(f"{base}/open") as files:
        for path in ways:
            # Where upper and lower case differ, two of these names do not exist.
            with pytest.raises((GateError, asyncssh.SFTPNoSuchFile)) as caught:
                await content(files, path)
            assert getattr(caught.value, "code", "") == "path_not_allowed" or re.search("LINK|FILE", path)
        for path in (f"{base}/open/link/new", f"{base}/closed/new", f"{base}/open/../closed/new"):
            assert await code(files.write(path, chunks(b"x"), LIMIT, None)) == "path_not_allowed"
        # A link that stays inside is fine, and writing to a link replaces it.
        assert await content(files, f"{base}/open/inner/secret.txt") == b"TOP\n"
        await files.write(f"{base}/open/file", chunks(b"mine"), LIMIT, None)
        with tarfile.open(tmp_path / "a.tar.gz", "w:gz") as tar:
            tar.addfile(tarfile.TarInfo("link/new"))
        assert await code(files.unpack(f"{base}/open", tmp_path / "a.tar.gz", LIMIT)) == "path_not_allowed"
    left = await server.run("cat closed/secret.txt; ls closed", directory=base)
    assert stdout(left) == "TOP\nsecret.txt\n"


async def test_an_allowed_directory_may_be_reached_through_a_link(server: Server) -> None:
    """On macOS /tmp, /var and /etc are links."""
    name = f"/tmp/nestyx-{secrets.token_hex(4)}"
    async with server.files(name) as files:
        await server.run(f"mkdir {name} && echo inside > {name}/a.txt")
        assert await content(files, f"{name}/a.txt") == b"inside\n"
        real = await files.resolve(f"{name}/a.txt")
        assert real == (f"/private{name}/a.txt" if server.account["platform"] == "macos" else f"{name}/a.txt")
        assert await content(files, real) == b"inside\n"
        assert await code(files.existing("/tmp")) == "path_not_allowed"

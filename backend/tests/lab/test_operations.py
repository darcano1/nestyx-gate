"""Commands, jobs, sessions, files and workflows through MCP."""

from __future__ import annotations

import base64
import hashlib
import io
import os
import pwd
import signal
import tarfile
import time
from pathlib import Path

import pytest

import lab as harness

from .conftest import Agent, World


def remote(world: World, site: str) -> Path:
    return Path(world.home(site))


# -- commands -----------------------------------------------------------------


def test_command_timeout_stops_the_process(world: World, full: Agent) -> None:
    result = full.ok(
        "execute_command", server="direct", command="echo begin; exec sleep 987", timeout_seconds=2
    )
    assert (result["status"], result["reason"]) == ("timed_out", "time_limit")
    assert result["stdout"] == "begin\n"
    world.wait(lambda: not os.popen("pgrep -f '^sleep 987$'").read(), 10, "process ended")


def test_working_directory_and_stdin(full: Agent) -> None:
    result = full.ok(
        "execute_command",
        server="direct",
        command="pwd; cat",
        working_directory="/usr/share",
        stdin="hello ü",
    )
    assert result["stdout"] == "/usr/share\nhello ü"


def test_large_output_is_shortened_in_the_middle(full: Agent) -> None:
    result = full.ok("execute_command", server="direct", command="seq 1 200000")
    assert result["truncated"]
    assert len(result["stdout"]) < 31_000
    assert result["stdout"].startswith("1\n2\n")
    assert result["stdout"].endswith("199999\n200000\n")


def test_terminal_escapes_are_removed(full: Agent) -> None:
    command = r"printf '\033]0;title\007\033[31mred\033[0m\n\033]52;c;ZXZpbA==\007end\n'"
    assert full.ok("execute_command", server="direct", command=command)["stdout"] == "red\nend\n"


def test_slow_command_turns_into_a_job(full: Agent) -> None:
    result = full.ok("execute_command", server="direct", command="sleep 48; echo late")
    assert result["status"] == "running"
    assert full.wait_job(result["job_id"])["stdout"] == "late\n"


# -- jobs ---------------------------------------------------------------------


def test_cancel_job_kills_the_whole_process_group(world: World, full: Agent) -> None:
    job = full.ok("start_job", server="direct", command="sleep 654 & sleep 655; wait")["job_id"]
    world.wait(lambda: os.popen("pgrep -f '^sleep 65[45]$'").read().count("\n") == 2, 15, "job running")
    assert full.ok("cancel_job", job_id=job)["status"] == "cancelled"
    assert not os.popen("pgrep -f '^sleep 65[45]$'").read()
    assert not list((remote(world, "d") / ".nestyx-gate" / "jobs").glob("*"))


def test_job_survives_a_crash_of_the_executor(world: World, full: Agent) -> None:
    job = full.ok(
        "start_job", server="site-a", command="for i in $(seq 1 25); do echo line $i; sleep 1; done; exit 7"
    )["job_id"]
    time.sleep(4)
    lab = world.lab
    lab.stop_process("executor", signal.SIGKILL)
    time.sleep(3)
    lab.start_service("executor")
    world.wait(lambda: world.api.call("GET", "/overview")["executor_connected"], 30, "executor back")
    done = full.wait_job(job, 90)
    assert (done["status"], done["exit_code"]) == ("failed", 7)
    # No line lost and none repeated.
    assert done["stdout"].splitlines() == [f"line {i}" for i in range(1, 26)]


def test_job_survives_a_restart_of_the_whole_gateway(world: World, full: Agent) -> None:
    job = full.ok("start_job", server="direct", command="for i in $(seq 1 25); do echo $i; sleep 1; done")[
        "job_id"
    ]
    time.sleep(3)
    for name in ("mcp", "control", "executor", "netd"):
        world.lab.stop_process(name)
    # Nothing of the gateway stays in the firewall of the machine.
    table = f"nestyx_gate_{pwd.getpwnam(harness.OVPN_USER).pw_uid}"
    assert table not in os.popen("nft list tables").read()
    world.lab.start_gateway()
    world.wait(lambda: world.api.call("GET", "/overview")["executor_connected"], 30, "executor back")
    done = full.wait_job(job, 90)
    assert done["status"] == "succeeded"
    assert done["stdout"].split() == [str(i) for i in range(1, 26)]
    # Configuration, identities and tunnels work as before.
    assert full.ok("execute_command", server="site-b", command="cat site")["stdout"] == "site-b\n"


def test_job_survives_a_dropped_connection(world: World, full: Agent) -> None:
    job = full.ok("start_job", server="direct", command="for i in $(seq 1 20); do echo $i; sleep 1; done")[
        "job_id"
    ]
    time.sleep(4)
    # Ends the listener and every open connection of this server.
    os.system("pkill -KILL -u labd2 sshd-session; pkill -KILL -f 'sshd: labd2'")
    done = full.wait_job(job, 90)
    assert done["status"] == "succeeded"
    assert done["stdout"].split() == [str(i) for i in range(1, 21)]


# -- sessions -----------------------------------------------------------------


def read_until(agent: Agent, session: str, needle: str, offset: int = 0) -> tuple[str, int]:
    text, deadline = "", time.time() + 15
    while needle not in text:
        assert time.time() < deadline, text
        part = agent.ok("session_read", session_id=session, offset=offset, wait_seconds=2)
        text += part["output"]
        offset = part["next_offset"]
    return text, offset


def test_interactive_session_keeps_state(full: Agent) -> None:
    session = full.ok("open_session", server="site-b")["session_id"]
    full.ok("session_write", session_id=session, data="cd /usr/share && MARK=o''k\n")
    full.ok("session_write", session_id=session, data='echo "$MARK:$(pwd):$(tput cols)"\n')
    text, _ = read_until(full, session, "ok:/usr/share:160")
    assert "\x1b" not in text
    full.ok("session_write", session_id=session, data="sleep 500\n")
    time.sleep(0.5)
    full.ok("session_write", session_id=session, data="\x03")
    full.ok("session_write", session_id=session, data="echo inter''rupted\n")
    read_until(full, session, "interrupted")
    full.ok("close_session", session_id=session)
    assert full.refused("session_write", session_id=session, data="x") in ("not_found", "session_closed")


# -- files --------------------------------------------------------------------


def test_small_files(world: World, full: Agent) -> None:
    path = f"{world.home('d')}/config.yml"
    content = "name: café\n" * 100
    result = full.ok("upload_file", server="direct", path=path, content=content, mode="0640")
    assert result["sha256"] == hashlib.sha256(content.encode()).hexdigest()
    assert Path(path).read_text() == content
    assert Path(path).stat().st_mode & 0o777 == 0o640
    assert full.ok("download_file", server="direct", path=path)["content"] == content
    names = {e["name"] for e in full.ok("list_files", server="direct", path=world.home("d"))["entries"]}
    assert "config.yml" in names
    assert not {n for n in names if n.startswith(".config.yml") or "nestyx-upload" in n}


def test_binary_file_in_parts(world: World, full: Agent) -> None:
    data = os.urandom(250_000)
    path = remote(world, "d") / "blob.bin"
    path.write_bytes(data)
    assert full.refused("download_file", server="direct", path=str(path)) == "binary_file"
    received, offset = b"", 0
    while True:
        part = full.ok("download_file", server="direct", path=str(path), encoding="base64", offset=offset)
        received += base64.b64decode(part["content"])
        offset = part["next_offset"]
        if part["complete"]:
            break
    assert received == data


@pytest.mark.parametrize("site", ["site-a", "direct"])
def test_large_file_transfer(world: World, full: Agent, site: str) -> None:
    data = os.urandom(30 * 1024 * 1024)
    path = f"{world.home('a' if site == 'site-a' else 'd')}/large.bin"
    ticket = full.ok("create_transfer", server=site, path=path, direction="upload")
    url = ticket["url"]
    assert full.http.put(url, content=data).status_code == 200
    assert Path(path).read_bytes() == data
    # The link worked once.
    assert full.http.put(url, content=b"again").status_code == 404
    assert Path(path).read_bytes() == data
    down = full.ok("create_transfer", server=site, path=path, direction="download")["url"]
    # An upload link is not a download link.
    assert full.http.put(down, content=b"x").status_code == 404
    response = full.http.get(full.ok("create_transfer", server=site, path=path, direction="download")["url"])
    assert response.content == data


def test_directory_transfer(world: World, full: Agent) -> None:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, body, mode in (
            ("app/run.sh", b"#!/bin/sh\n", 0o755),
            ("app/data/a.txt", b"a" * 5000, 0o644),
        ):
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(body), mode
            tar.addfile(info, io.BytesIO(body))
    target = f"{world.home('a')}/release"
    ticket = full.ok("create_transfer", server="site-a", path=target, direction="upload", directory=True)
    response = full.http.put(ticket["url"], content=buffer.getvalue())
    assert response.status_code == 200, response.text
    assert Path(target, "app/data/a.txt").read_bytes() == b"a" * 5000
    assert Path(target, "app/run.sh").stat().st_mode & 0o111
    ticket = full.ok("create_transfer", server="site-a", path=target, direction="download", directory=True)
    with tarfile.open(fileobj=io.BytesIO(full.http.get(ticket["url"]).content)) as tar:
        assert {m.name.split("/", 1)[1] for m in tar if m.isfile()} >= {"app/run.sh", "app/data/a.txt"}


@pytest.mark.parametrize("name", ["../../escape.txt", "/tmp/escape-absolute.txt"])
def test_archive_cannot_escape_its_directory(world: World, full: Agent, name: str) -> None:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        link = tarfile.TarInfo("link")
        link.type, link.linkname = tarfile.SYMTYPE, "/tmp"
        tar.addfile(link)
        for entry in (name, "link/through-link.txt"):
            info = tarfile.TarInfo(entry)
            info.size = 1
            tar.addfile(info, io.BytesIO(b"x"))
    base = f"{world.home('d')}/one/two/three"
    ticket = full.ok("create_transfer", server="direct", path=base, direction="upload", directory=True)
    full.http.put(ticket["url"], content=buffer.getvalue())
    for outside in (
        f"{world.home('d')}/one/escape.txt",
        "/tmp/escape-absolute.txt",
        "/tmp/through-link.txt",
    ):
        assert not Path(outside).exists()


# -- workflows ----------------------------------------------------------------


def test_workflow(world: World) -> None:
    api, agent = world.api, world.agent("workflows", "d")
    api.call(
        "POST",
        "/workflows",
        {
            "name": "Release",
            "directory": world.home("d"),
            "parameters": [{"name": "tag", "description": "version", "pattern": r"v[0-9]+(\.[0-9]+){2}"}],
            "steps": [
                {"name": "Fetch", "command": 'echo "tag=$PARAM_TAG"'},
                {"name": "Check", "command": "test -f site"},
                {"name": "Fail", "command": "echo broken >&2; false"},
                {"name": "Never", "command": "echo must not run"},
            ],
            "server_ids": [world.servers["d"]["id"]],
        },
    )
    context = agent.ok("get_deployment_context", server="direct")
    assert context["workflows"][0]["steps"] == ["Fetch", "Check", "Fail", "Never"]
    bad = {"tag": "v1.2.3; touch /tmp/pwned-workflow"}
    assert agent.refused("execute_workflow", server="direct", workflow="Release", parameters=bad)
    assert not Path("/tmp/pwned-workflow").exists()
    job = agent.ok("execute_workflow", server="direct", workflow="Release", parameters={"tag": "v1.2.3"})
    done = agent.wait_job(job["job_id"])
    assert done["status"] == "failed"
    assert "tag=v1.2.3" in done["stdout"]
    assert "must not run" not in done["stdout"]
    # This access mode has no free commands.
    assert agent.refused("execute_command", server="direct", command="id") == "operation_not_allowed"


def test_diagnostics(world: World) -> None:
    agent = world.agent("read_only", "a")
    assert "Linux" in agent.ok("run_diagnostic", server="site-a", diagnostic="system_info")["stdout"]
    assert "Filesystem" in agent.ok("run_diagnostic", server="site-a", diagnostic="disk_usage")["stdout"]
    described = agent.ok("describe_server", server="site-a")
    assert described["permissions"]["mode"] == "read_only"
    text = str(described)
    for hidden in ("10.0.0.10", "app.internal", harness.SITES["a"] + "@"):
        assert hidden not in text

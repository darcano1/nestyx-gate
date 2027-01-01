"""Stopping work must be true: confirmed by the server, or reported as not confirmed."""

from __future__ import annotations

import hashlib
import os
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

import lab as harness
from nestyx_gate.netd.netns import Namespace
from nestyx_gate.netd.validate import NetdError

from .conftest import World, drop_connections


def running(pattern: str) -> bool:
    return bool(os.popen(f"pgrep -f '{pattern}'").read())


@contextmanager
def unreachable(world: World) -> Iterator[None]:
    """The server without a VPN stops answering; what runs on it goes on."""
    world.lab.stop_process("sshd-d")
    drop_connections("d")
    try:
        yield
    finally:
        world.lab.start_sshd("d")


@pytest.mark.parametrize("restart", [False, True])
def test_kill_switch_does_not_forget_an_unreachable_job(world: World, restart: bool) -> None:
    agent = world.agent("full", "d")
    job = agent.ok("start_job", server="direct", command="sleep 712")["job_id"]
    world.wait(lambda: running("^sleep 712$"), 15, "job running")
    try:
        with unreachable(world):
            answer = world.api.call("POST", "/kill-switch", {"active": True})
            assert (answer["worker_reached"], answer["unconfirmed"]) == (True, 1)
            row = world.api.call("GET", f"/executions/{job}")
            assert (row["state"], row["stop_requested"]) == ("running", "kill_switch")
            if restart:
                world.lab.stop_process("executor")
                world.lab.start_service("executor")
            assert running("^sleep 712$")
        # The kill switch is still active, and the gateway connects only to end the job.
        world.wait(lambda: not running("^sleep 712$"), 90, "job ended")
        world.wait(lambda: world.api.call("GET", f"/executions/{job}")["state"] != "running", 20, "state")
        row = world.api.call("GET", f"/executions/{job}")
        assert (row["state"], row["reason"]) == ("cancelled", "kill_switch")
        assert agent.refused("list_servers") == "kill_switch_active"
    finally:
        world.api.call("POST", "/kill-switch", {"active": False})
    world.wait(lambda: world.api.call("GET", "/overview")["executor_connected"], 30, "executor")
    assert agent.ok("execute_command", server="direct", command="cat site")["stdout"] == "site-d\n"


def test_cancel_reports_that_it_is_not_confirmed(world: World) -> None:
    agent = world.agent("full", "d")
    job = agent.ok("start_job", server="direct", command="sleep 713")["job_id"]
    world.wait(lambda: running("^sleep 713$"), 15, "job running")
    with unreachable(world):
        answer = agent.ok("cancel_job", job_id=job)
        assert (answer["status"], answer["stopping"]) == ("running", True)
    world.wait(lambda: agent.ok("get_job_status", job_id=job)["status"] == "cancelled", 90, "cancelled")
    assert not running("^sleep 713$")


def test_processes_of_another_user_are_reported(world: World) -> None:
    """The account cannot end them, for example after sudo. Claiming success would be a lie."""
    home = Path(world.home("d"))
    python = home / "as-root"
    shutil.copy(Path(sys.executable).resolve(), python)
    python.chmod(0o4755)
    script = "import os, time; os.setreuid(0, 0); time.sleep(714)"
    agent = world.agent("full", "d")
    try:
        job = agent.ok("start_job", server="direct", command=f"{python} -I -S -c '{script}'")["job_id"]
        world.wait(lambda: running("as-root -I -S"), 15, "job running")
        time.sleep(1)
        agent.ok("cancel_job", job_id=job)
        world.wait(lambda: agent.ok("get_job_status", job_id=job)["status"] != "running", 60, "given up")
        final = agent.ok("get_job_status", job_id=job)
        assert (final["status"], final["reason"]) == ("lost", "still_running")
        assert "may still be running" in final["message"]
        assert "may still be running" in agent.ok("get_job_output", job_id=job)["message"]
        assert running("as-root -I -S")
    finally:
        os.system("pkill -KILL -f 'as-root -I -S'")
        python.unlink()


def test_short_commands_end_with_the_permission(world: World) -> None:
    agent = world.agent("full", "d")
    command = {"server": "direct", "command": "sleep 41", "timeout_seconds": 45}
    argv = [sys.executable, "-c", "import time; time.sleep(3)"]
    waiter = subprocess.Popen(argv)
    from threading import Thread

    result: dict[str, object] = {}
    thread = Thread(target=lambda: result.update(agent.call("execute_command", **command)))
    thread.start()
    waiter.wait()
    assert running("^sleep 41$")
    grant = {"agent_id": agent.id, "server_id": world.servers["d"]["id"]}
    world.api.call("POST", "/grants", {**grant, "policy_id": world.policy("read_only")})
    thread.join(20)
    assert (result["status"], result["reason"]) == ("cancelled", "access_revoked")
    assert not running("^sleep 41$")


# -- approved uploads -----------------------------------------------------------


def test_approved_upload_covers_one_content(world: World) -> None:
    agent = world.agent("full", "d", require_approval=["upload"])
    path = Path(world.home("d"), "approved.bin")
    request = {"server": "direct", "path": str(path), "direction": "upload"}
    assert agent.refused("create_transfer", **request) == "checksum_required"
    good, bad = b"approved content", b"something else!!"
    request["sha256"] = hashlib.sha256(good).hexdigest()
    approval = agent.ok("create_transfer", **request)["approval_id"]
    [shown] = [a["summary"] for a in world.api.call("GET", "/approvals") if a["id"] == approval]
    assert request["sha256"] in shown
    world.api.call("POST", f"/approvals/{approval}/decision", {"approve": True})
    other = {**request, "sha256": hashlib.sha256(bad).hexdigest()}
    assert agent.refused("create_transfer", **other, approval_id=approval) == "approval_mismatch"
    url = agent.ok("create_transfer", **request, approval_id=approval)["url"]
    assert agent.http.put(url, content=bad).json()["error"]["code"] == "checksum_mismatch"
    assert not path.exists()
    assert not list(path.parent.glob(".approved.bin.*"))


def test_announced_checksum_is_checked(world: World) -> None:
    agent = world.agent("full", "d")
    path = Path(world.home("d"), "announced.bin")
    data = os.urandom(3_000_000)
    request = {"server": "direct", "path": str(path), "direction": "upload"}
    url = agent.ok("create_transfer", **request, sha256=hashlib.sha256(data).hexdigest())["url"]
    assert agent.http.put(url, content=data).status_code == 200
    assert path.read_bytes() == data


# -- the openvpn process ----------------------------------------------------------


def openvpn_processes() -> list[tuple[str, str, str]]:
    found = []
    for pid in subprocess.run(
        ["pgrep", "-u", harness.OVPN_USER, "-x", "openvpn"], capture_output=True, text=True
    ).stdout.split():
        status = dict(
            line.split(":\t", 1)
            for line in Path(f"/proc/{pid}/status").read_text().splitlines()
            if ":\t" in line
        )
        found.append((pid, status["Uid"].split()[0], status["Gid"].split()[0]))
    return found


def test_openvpn_reaches_only_its_server(world: World) -> None:
    """What a hostile VPN server could do with a taken-over openvpn process."""
    agent = world.agent("full", "b")
    second = world.api.call("POST", "/vpns", world.openvpn_body("second openvpn"))
    try:
        agent.ok("execute_command", server="site-b", command="true")
        world.api.call("POST", f"/vpns/{second['id']}/connect")
        processes = openvpn_processes()
        assert len(processes) == 2
        (pid, uid, gid), (_, _, other) = processes
        assert gid != other

        def act(group: str, *argv: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                ["setpriv", f"--reuid={uid}", f"--regid={group}", "--clear-groups", *argv],
                capture_output=True,
                text=True,
                timeout=20,
            )

        connect = (
            "import socket, sys\n"
            "s = socket.socket(); s.settimeout(2)\n"
            "print(s.connect_ex((sys.argv[1], int(sys.argv[2]))))\n"
        )
        gateway = ("127.0.0.1", str(harness.CONTROL_PORT))
        neighbour = (f"{harness.NET}.30", "22")
        for address in (gateway, neighbour):
            outside = subprocess.run(
                [sys.executable, "-c", connect, *address], capture_output=True, text=True
            )
            assert outside.stdout.strip() == "0", "the target has to exist for this test to mean anything"
            for group in (gid, other):
                assert act(group, sys.executable, "-c", connect, *address).stdout.strip() != "0"
        # One tunnel may not look into the process of the other.
        assert act(gid, "cat", f"/proc/{pid}/environ").returncode == 0
        assert "Permission denied" in act(other, "cat", f"/proc/{pid}/environ").stderr
    finally:
        world.api.call("DELETE", f"/vpns/{second['id']}")
    assert agent.ok("execute_command", server="site-b", command="cat site")["stdout"] == "site-b\n"


def test_closed_namespace_hands_out_no_socket() -> None:
    """The descriptor number of a closed tunnel may belong to another one by now."""
    if os.geteuid() != 0:
        pytest.skip("needs root")
    first = Namespace()
    first.close()
    second = Namespace()
    try:
        with pytest.raises(NetdError):
            first.socket(socket.AF_INET, socket.SOCK_STREAM)
        with pytest.raises(NetdError):
            first.run("true")
        second.socket(socket.AF_INET, socket.SOCK_STREAM).close()
    finally:
        second.close()

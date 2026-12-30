"""Access that changes while something is under way, and a control process that lies."""

from __future__ import annotations

import io
import json
import os
import signal
import sqlite3
import tarfile
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx

import lab as harness

from .conftest import Agent, World

ROOT = harness.ROOT


def server_body(world: World, site: str, **changes: Any) -> dict[str, Any]:
    current = world.api.call("GET", f"/servers/{world.servers[site]['id']}")
    fields = ("alias", "name", "description", "host", "username", "auth_kind", "host_keys")
    vpn = current["vpn"]["id"] if current["vpn"] else None
    return {k: current[k] for k in fields} | {"credential_id": world.key["id"], "vpn_id": vpn} | changes


# -- transfer links -----------------------------------------------------------


def test_transfer_link_dies_with_its_token(world: World) -> None:
    agent = world.agent("full", "d")
    url = agent.ok("create_transfer", server="direct", path=f"{world.home('d')}/site", direction="download")[
        "url"
    ]
    world.api.call("DELETE", f"/agents/{agent.id}/tokens/{agent.token_id}")
    assert agent.http.get(url).status_code == 401


def test_transfer_link_respects_the_source_network(world: World) -> None:
    agent = world.agent("full", "d")
    url = agent.ok("create_transfer", server="direct", path=f"{world.home('d')}/site", direction="download")[
        "url"
    ]
    world.api.call("PATCH", f"/agents/{agent.id}", {"allowed_networks": ["198.18.0.0/15"]})
    assert agent.http.get(url).status_code == 403


def test_transfer_link_is_void_after_a_policy_change(world: World) -> None:
    agent = world.agent("full", "d")
    path = f"{world.home('d')}/after-change"
    url = agent.ok("create_transfer", server="direct", path=path, direction="upload")["url"]
    grant = {"agent_id": agent.id, "server_id": world.servers["d"]["id"]}
    policy = world.policy("full", require_approval=["upload"])
    world.api.call("POST", "/grants", {**grant, "policy_id": policy})
    response = agent.http.put(url, content=b"x")
    assert response.json()["error"]["code"] == "access_changed"
    assert not Path(path).exists()


def test_running_transfer_ends_with_the_token(world: World) -> None:
    agent = world.agent("full", "d")
    path = Path(world.home("d"), "slow-upload")
    url = agent.ok("create_transfer", server="direct", path=str(path), direction="upload")["url"]
    sent, done = threading.Event(), threading.Event()
    result: dict[str, Any] = {}

    def body() -> Iterator[bytes]:
        yield b"x" * 100_000
        sent.set()
        done.wait(30)
        yield b"y"

    def upload() -> None:
        try:
            result["status"] = agent.http.put(url, content=body()).status_code
        except httpx.HTTPError as exc:
            result["status"] = type(exc).__name__

    thread = threading.Thread(target=upload)
    thread.start()
    assert sent.wait(20)
    time.sleep(1)
    world.api.call("DELETE", f"/agents/{agent.id}/tokens/{agent.token_id}")
    time.sleep(1)
    done.set()
    thread.join(30)
    assert result["status"] != 200
    assert not path.exists()
    assert not list(path.parent.glob(".slow-upload.*"))


def test_parallel_transfers_are_limited(world: World) -> None:
    agent = world.agent("full", "d")
    settings = world.api.call("GET", "/settings")
    release = threading.Event()
    home, codes = world.home("d"), []

    def body() -> Iterator[bytes]:
        yield b"x"
        release.wait(30)

    def upload(number: int) -> None:
        path = f"{home}/parallel-{number}"
        url = agent.ok("create_transfer", server="direct", path=path, direction="upload")["url"]
        codes.append(agent.http.put(url, content=body() if number < 2 else b"x").status_code)

    world.api.call("PUT", "/settings", {**settings, "max_parallel_operations": 2})
    try:
        threads = [threading.Thread(target=upload, args=(n,)) for n in range(2)]
        for thread in threads:
            thread.start()
        time.sleep(3)
        upload(2)
        assert codes == [429]
    finally:
        release.set()
        world.api.call("PUT", "/settings", settings)
    for thread in threads:
        thread.join(30)
    assert codes == [429, 200, 200]


# -- approvals ----------------------------------------------------------------


def approve(world: World, agent: Agent, tool: str, **request: Any) -> str:
    approval = str(agent.ok(tool, **request)["approval_id"])
    world.api.call("POST", f"/approvals/{approval}/decision", {"approve": True})
    return approval


def test_approval_is_void_after_the_server_changed(world: World) -> None:
    agent = world.agent("full", "d", require_approval=["command"])
    request = {"server": "direct", "command": "cat site"}
    approval = approve(world, agent, "execute_command", **request)
    path = f"/servers/{world.servers['d']['id']}"
    world.api.call("PUT", path, server_body(world, "d", username="somebody-else"))
    try:
        assert agent.refused("execute_command", **request, approval_id=approval) == "approval_mismatch"
    finally:
        world.api.call("PUT", path, server_body(world, "d", username=harness.SITES["d"]))
    # The same situation as when it was approved: the approval counts again.
    assert agent.ok("execute_command", **request, approval_id=approval)["stdout"] == "site-d\n"


def test_approval_is_void_after_the_workflow_changed(world: World) -> None:
    agent = world.agent("workflows", "d", require_approval=["workflow"])
    body = {
        "name": "Approved release",
        "directory": world.home("d"),
        "steps": [{"name": "show", "command": "pwd"}],
        "server_ids": [world.servers["d"]["id"]],
    }
    workflow = world.api.call("POST", "/workflows", body)
    request = {"server": "direct", "workflow": "Approved release"}
    for change in ({"directory": "/tmp"}, {"timeout": 60}, {"steps": [{"name": "show", "command": "id"}]}):
        world.api.call("PUT", f"/workflows/{workflow['id']}", body)
        approval = approve(world, agent, "execute_workflow", **request)
        world.api.call("PUT", f"/workflows/{workflow['id']}", {**body, **change})
        assert agent.refused("execute_workflow", **request, approval_id=approval) == "approval_mismatch"
    world.api.call("DELETE", f"/workflows/{workflow['id']}")


def test_approver_sees_everything(world: World) -> None:
    agent = world.agent("full", "d", require_approval=["command", "upload"])
    hidden = "".join(chr(0xE0000 + ord(c)) for c in "rm")
    request = {
        "server": "direct",
        "command": f"cat{hidden}",
        "stdin": "typed input",
        "working_directory": "/srv",
    }
    approval = agent.ok("execute_command", **request)["approval_id"]
    [shown] = [a["summary"] for a in world.api.call("GET", "/approvals") if a["id"] == approval]
    for text in ("In /srv:", "cat", "typed input", "Invisible or control characters"):
        assert text in shown
    long = {"server": "direct", "command": "true " + "x" * 101_000}
    result = agent.call("execute_command", **long)
    assert result["error"]["code"] in ("too_long_for_approval", "invalid_arguments")


# -- policies -----------------------------------------------------------------


def test_policy_change_while_a_path_is_resolved(world: World) -> None:
    """The decision must not outlive the policy it was based on."""
    home = world.home("d")
    rules = {"allowed_commands": ["cat {path}"], "allowed_paths": [home]}
    agent = world.agent("restricted", "d", **rules)
    request = {"server": "direct", "command": f"cat {home}/site"}
    assert agent.ok("execute_command", **request)["stdout"] == "site-d\n"
    executor = world.lab.processes["executor"].pid
    result: dict[str, Any] = {}
    thread = threading.Thread(target=lambda: result.update(agent.call("execute_command", **request)))
    os.kill(executor, signal.SIGSTOP)
    try:
        thread.start()
        time.sleep(1.5)
        grant = {"agent_id": agent.id, "server_id": world.servers["d"]["id"]}
        world.api.call("POST", "/grants", {**grant, "policy_id": world.policy("read_only")})
    finally:
        os.kill(executor, signal.SIGCONT)
    thread.join(30)
    assert result["error"]["code"] == "access_changed"


def test_expired_grant_ends_running_work(world: World) -> None:
    agent = world.agent("full", "d")
    grant = {"agent_id": agent.id, "server_id": world.servers["d"]["id"], "policy_id": world.policy("full")}
    world.api.call("POST", "/grants", {**grant, "expires_at": time.time() + 4})
    job = agent.ok("start_job", server="direct", command="sleep 876")["job_id"]
    world.wait(lambda: world.api.call("GET", f"/executions/{job}")["state"] == "cancelled", 45, "expiry")
    assert not os.popen("pgrep -f '^sleep 876$'").read()


def test_stricter_policy_ends_what_it_no_longer_allows(world: World) -> None:
    agent = world.agent("full", "d")
    session = agent.ok("open_session", server="direct")["session_id"]
    job = agent.ok("start_job", server="direct", command="sleep 654")["job_id"]
    grant = {"agent_id": agent.id, "server_id": world.servers["d"]["id"]}
    world.api.call("POST", "/grants", {**grant, "policy_id": world.policy("read_only")})
    for execution in (session, job):
        row = world.api.call("GET", f"/executions/{execution}")
        assert (row["state"], row["reason"]) == ("cancelled", "access_revoked")
    assert not os.popen("pgrep -f '^sleep 654$'").read()


def test_kill_switch_reaches_jobs_after_an_outage(world: World) -> None:
    agent = world.agent("full")
    job = agent.ok("start_job", server="site-a", command="sleep 765")["job_id"]
    world.wait(lambda: bool(os.popen("pgrep -f '^sleep 765$'").read()), 15, "job running")
    world.lab.stop_process("executor")
    try:
        assert world.api.call("POST", "/kill-switch", {"active": True})["worker_reached"] is False
        assert os.popen("pgrep -f '^sleep 765$'").read()
        world.lab.start_service("executor")
        world.wait(lambda: not os.popen("pgrep -f '^sleep 765$'").read(), 40, "job killed while frozen")
        world.wait(lambda: world.api.call("GET", f"/executions/{job}")["state"] != "running", 20, "state")
        row = world.api.call("GET", f"/executions/{job}")
        assert (row["state"], row["reason"]) == ("cancelled", "kill_switch")
        world.wait(lambda: world.vpn_state(world.wireguard)["state"] == "down", 20, "tunnel closed")
    finally:
        world.api.call("POST", "/kill-switch", {"active": False})


# -- links on the server --------------------------------------------------------


def test_links_do_not_widen_a_restricted_policy(world: World) -> None:
    home = Path(world.home("d"))
    area = home / "area"
    (area / "real").mkdir(parents=True, exist_ok=True)
    (area / "real" / "file").write_text("inside\n")
    for name, target in (("out", "/etc"), ("in", "real")):
        if not (area / name).is_symlink():
            (area / name).symlink_to(target)
    os.system(f"chown -R {harness.SITES['d']} {area}")
    commands = ["cat {path}", "pwd"]
    agent = world.agent("restricted", "d", allowed_commands=commands, allowed_paths=[str(area)])

    def run(command: str, **extra: Any) -> dict[str, Any]:
        return agent.call("execute_command", server="direct", command=command, **extra)

    assert run(f"cat {area}/in/file")["stdout"] == "inside\n"
    assert run(f"cat {area}/out/passwd")["error"]["code"] == "path_not_allowed"
    assert run("pwd", working_directory=f"{area}/in")["stdout"] == f"{area}/real\n"
    assert run("pwd", working_directory=f"{area}/out")["error"]["code"] == "path_not_allowed"
    git = {"diagnostic": "git_status", "arguments": {"directory": f"{area}/out"}}
    assert agent.refused("run_diagnostic", server="direct", **git) == "path_not_allowed"


def test_archive_creates_nothing_through_a_link(world: World, full: Agent) -> None:
    home = Path(world.home("d"))
    outside, target = home / "outside", home / "unpack-here"
    for directory in (outside, target):
        directory.mkdir(exist_ok=True)
    (target / "link").symlink_to(outside)
    os.system(f"chown -R {harness.SITES['d']} {outside} {target}")
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        info = tarfile.TarInfo("link/new/deep/file")
        info.size = 1
        tar.addfile(info, io.BytesIO(b"x"))
    url = full.ok("create_transfer", server="direct", path=str(target), direction="upload", directory=True)[
        "url"
    ]
    assert full.http.put(url, content=buffer.getvalue()).json()["error"]["code"] == "path_not_allowed"
    assert not list(outside.iterdir())


# -- a compromised control process ----------------------------------------------


def test_stored_password_is_never_sent_elsewhere(world: World) -> None:
    """Change the database behind the API, as code running inside control could."""
    api, user = world.api, harness.SITES["d"]
    keys = api.call("POST", "/servers/scan", {"host": f"{harness.NET}.30", "port": 22})["host_keys"]
    body = {
        "alias": "bound-password",
        "name": "x",
        "host": f"{harness.NET}.30",
        "username": user,
        "auth_kind": "password",
        "password": harness.SERVER_PASSWORD,
        "host_keys": keys,
    }
    server = api.call("POST", "/servers", body)
    test = f"/servers/{server['id']}/test"
    assert api.call("POST", test)["ok"]
    foreign = api.call("GET", f"/servers/{world.servers['a']['id']}")["host_keys"]

    def tamper(column: str, value: Any) -> None:
        with sqlite3.connect(ROOT / "var/control/control.db", timeout=10) as db:
            db.execute(f"UPDATE servers SET {column}=? WHERE id=?", (value, server["id"]))

    for column, value, original in (
        ("vpn_id", world.wireguard["id"], None),
        ("host_keys", json.dumps(foreign), json.dumps(keys)),
        ("host", f"{harness.NET}.10", f"{harness.NET}.30"),
        ("username", "root", user),
    ):
        tamper(column, value)
        assert api.call("POST", test)["code"] == "password_not_valid_here", column
        tamper(column, original)
    assert api.call("POST", test)["ok"]
    # Through the API the password is asked for instead.
    without = {k: v for k, v in body.items() if k != "password"}
    changed = {**without, "vpn_id": world.wireguard["id"]}
    path = f"/servers/{server['id']}"
    assert api.call("PUT", path, changed, expect=422)["error"]["code"] == "password_required"
    api.call("DELETE", path)


# -- dashboard sessions ---------------------------------------------------------


def test_event_stream_ends_with_the_session(world: World) -> None:
    other = harness.Api()
    other.login()
    with other.http.stream("GET", "/api/events", timeout=60) as stream:
        lines = stream.iter_lines()
        assert next(lines).startswith("retry")
        with sqlite3.connect(ROOT / "var/control/control.db", timeout=10) as db:
            db.execute("DELETE FROM web_sessions WHERE rowid=(SELECT max(rowid) FROM web_sessions)")
        stop = threading.Event()

        def noise() -> None:
            # A busy stream must not postpone the check.
            while not stop.wait(1):
                world.api.call("POST", f"/servers/{world.servers['d']['id']}/test")

        thread = threading.Thread(target=noise)
        thread.start()
        try:
            started = time.time()
            for _ in lines:
                assert time.time() - started < 40
        finally:
            stop.set()
            thread.join()


def test_parallel_requests_keep_their_identity(world: World) -> None:
    """Many requests of several people at once: nobody is signed out or mistaken for another."""
    people = {"viewer": "parallel-viewer", "operator": "parallel-operator", "admin": "parallel-admin"}
    sessions = {}
    for role, name in people.items():
        body = {"username": name, "password": "correct-horse-battery-43", "role": role}
        world.api.call("POST", "/users", body)
        sessions[name] = harness.Api()
        sessions[name].login(name, body["password"])
    wrong: list[Any] = []

    def ask(name: str) -> None:
        for _ in range(60):
            response = sessions[name].http.get("/api/auth/me")
            if response.status_code != 200 or response.json()["username"] != name:
                wrong.append((name, response.status_code, response.text[:200]))

    threads = [threading.Thread(target=ask, args=(name,)) for name in people.values() for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert wrong == []


def test_parallel_guesses_are_throttled(world: World) -> None:
    codes: list[int] = []

    def guess() -> None:
        api = harness.Api()
        body = {"username": "nobody-parallel", "password": "wrong-password-1"}
        codes.append(api.http.post("/api/auth/login", json=body).status_code)

    threads = [threading.Thread(target=guess) for _ in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert codes.count(401) <= 5
    assert codes.count(429) >= 15

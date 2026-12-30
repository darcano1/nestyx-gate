"""The promises of THREAT_MODEL.md, tested from the outside."""

from __future__ import annotations

import json
import os
import pwd
import subprocess
import threading
import time
from pathlib import Path

import httpx
import pytest

import lab as harness

from .conftest import Agent, World, drop_connections

ROOT = harness.ROOT


def as_user(user: str, *argv: str) -> subprocess.CompletedProcess[str]:
    account = pwd.getpwnam(user)
    return subprocess.run(
        argv,
        user=account.pw_uid,
        group=account.pw_gid,
        extra_groups=[],
        capture_output=True,
        text=True,
        cwd="/",
    )


# -- agents and policies ------------------------------------------------------


def test_requests_without_a_valid_token(world: World, full: Agent) -> None:
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    for value in ("", "Bearer", "Bearer x", f"Bearer {full.token[:-1]}", f"Basic {full.token}"):
        response = full.post(message, Authorization=value)
        assert response.status_code == 401
        assert response.headers["www-authenticate"].startswith("Bearer")


def test_unassigned_server_does_not_exist_for_the_agent(world: World) -> None:
    agent = world.agent("full", "d")
    assert [s["alias"] for s in agent.ok("list_servers")["servers"]] == ["direct"]
    unknown = agent.call("describe_server", server="does-not-exist")
    hidden = agent.call("describe_server", server="site-a")
    assert hidden == unknown
    assert agent.refused("execute_command", server="site-a", command="id") == "not_found"


def test_agents_cannot_touch_each_others_work(world: World, full: Agent) -> None:
    other = world.agent("full")
    session = full.ok("open_session", server="direct")["session_id"]
    job = full.ok("start_job", server="direct", command="sleep 20")["job_id"]
    assert other.refused("session_write", session_id=session, data="id\n") == "not_found"
    assert other.refused("session_read", session_id=session) == "not_found"
    assert other.refused("get_job_output", job_id=job) == "not_found"
    assert other.refused("cancel_job", job_id=job) == "not_found"
    full.ok("close_session", session_id=session)
    full.ok("cancel_job", job_id=job)


@pytest.mark.parametrize(
    "command",
    [
        "id",
        "cat site; id",
        "cat site && id",
        "cat site | sh",
        "cat $(id)",
        "cat `id`",
        "cat site\nid",
        "cat ../../etc/passwd",
        "cat -- site",
        "/bin/cat site",
        "cat",
    ],
)
def test_restricted_mode_runs_only_the_template(world: World, command: str) -> None:
    agent = world.agent("restricted", "d", allowed_commands=["cat {word}"])
    result = agent.call("execute_command", server="direct", command=command)
    if "error" in result:
        assert result["error"]["code"] in ("command_not_allowed", "invalid_command")
    else:
        assert "uid=" not in result["stdout"]


def test_restricted_mode_treats_shell_syntax_as_text(world: World) -> None:
    agent = world.agent("restricted", "d", allowed_commands=["echo {word} '$(id)' '*'"])
    result = agent.ok("execute_command", server="direct", command="echo ok '$(id)' '*'")
    assert result["stdout"] == "ok $(id) *\n"
    assert agent.refused("open_session", server="direct") == "operation_not_allowed"
    assert (
        agent.refused("upload_file", server="direct", path="/tmp/x", content="x") == "operation_not_allowed"
    )


def test_read_only_mode(world: World) -> None:
    home = world.home("d")
    agent = world.agent("read_only", "d", allowed_paths=[home])
    assert agent.ok("download_file", server="direct", path=f"{home}/site")["content"] == "site-d\n"
    for tool, arguments in (
        ("execute_command", {"command": "id"}),
        ("start_job", {"command": "id"}),
        ("open_session", {}),
        ("upload_file", {"path": f"{home}/x", "content": "x"}),
        ("create_transfer", {"path": f"{home}/x", "direction": "upload"}),
        ("execute_workflow", {"workflow": "Release"}),
    ):
        assert agent.refused(tool, server="direct", **arguments) == "operation_not_allowed"
    for path in ("/etc/passwd", f"{home}/../../../../etc/passwd", f"{home}2/x"):
        assert agent.refused("download_file", server="direct", path=path) == "path_not_allowed"
    # A symbolic link does not lead out of the allowed directory.
    link = Path(home, "sneaky")
    link.symlink_to("/etc")
    assert agent.refused("download_file", server="direct", path=f"{home}/sneaky/passwd") == "path_not_allowed"
    assert agent.refused("list_files", server="direct", path=f"{home}/sneaky") == "path_not_allowed"
    injected = {"service": "x; id"}
    assert agent.refused("run_diagnostic", server="direct", diagnostic="service_status", arguments=injected)
    # No rule turns this mode into one that writes.
    rules = {"allow_upload": True, "allowed_paths": [home]}
    body = {"name": "read and write", "mode": "read_only", "rules": rules}
    assert world.api.call("POST", "/policies", body, expect=422)["error"]["code"] == "invalid_request"


def test_full_access_needs_the_global_switch(world: World) -> None:
    agent = world.agent("full", "d")
    session = agent.ok("open_session", server="direct")["session_id"]
    world.settings(full_access_enabled=False)
    try:
        assert agent.refused("execute_command", server="direct", command="id") == "not_found"
        row = world.api.call("GET", f"/executions/{session}")
        assert (row["state"], row["reason"]) == ("cancelled", "access_revoked")
        body = {"name": "another full", "mode": "full"}
        assert (
            world.api.call("POST", "/policies", body, expect=409)["error"]["code"] == "full_access_disabled"
        )
    finally:
        world.settings(full_access_enabled=True)


def test_group_grants_use_the_strictest_policy(world: World) -> None:
    api = world.api
    agent = world.agent("read_only", "")
    current = api.call("GET", f"/servers/{world.servers['d']['id']}")
    groups = [api.call("POST", "/groups", {"name": f"g{i}"})["id"] for i in range(2)]
    fields = ("alias", "name", "host", "username", "auth_kind", "host_keys")
    body = {k: current[k] for k in fields} | {"credential_id": world.key["id"]}
    api.call("PUT", f"/servers/{current['id']}", {**body, "group_ids": groups})
    for group, mode in zip(groups, ("full", "read_only"), strict=True):
        policy = world.policy(mode)
        api.call("POST", "/grants", {"agent_id": agent.id, "group_id": group, "policy_id": policy})
    assert agent.ok("describe_server", server="direct")["access"] == "read_only"
    api.call("PUT", f"/servers/{current['id']}", body)


# -- approvals ----------------------------------------------------------------


def test_approval_is_bound_to_one_request(world: World) -> None:
    agent = world.agent("full", "d", require_approval=["command", "upload"])
    request = {"server": "direct", "command": "cat site"}
    reply = agent.ok("execute_command", **request)
    approval = reply["approval_id"]
    assert reply["status"] == "approval_required"
    # Asking again does not flood the queue, and waiting for it does not run it.
    assert agent.ok("execute_command", **request)["approval_id"] == approval
    assert agent.ok("execute_command", **request, approval_id=approval)["status"] == "approval_required"

    waited: list[dict[str, object]] = []
    waiter = threading.Thread(
        target=lambda: waited.append(agent.ok("get_approval_status", approval_id=approval, wait_seconds=30))
    )
    waiter.start()
    time.sleep(1)
    started = time.time()
    world.api.call("POST", f"/approvals/{approval}/decision", {"approve": True})
    waiter.join(10)
    assert waited[0]["status"] == "approved"
    assert time.time() - started < 5

    other = {"server": "direct", "command": "id"}
    assert agent.refused("execute_command", **other, approval_id=approval) == "approval_mismatch"
    assert agent.ok("execute_command", **request, approval_id=approval)["stdout"] == "site-d\n"
    assert agent.refused("execute_command", **request, approval_id=approval) == "approval_expired"

    second = agent.ok("execute_command", **request)["approval_id"]
    assert second != approval
    world.api.call("POST", f"/approvals/{second}/decision", {"approve": False, "reason": "not today"})
    refused = agent.call("execute_command", **request, approval_id=second)
    assert refused["error"]["code"] == "approval_denied"
    assert "not today" in refused["error"]["message"]


# -- revocation ---------------------------------------------------------------


def test_revoking_a_token_ends_everything_at_once(world: World) -> None:
    agent = world.agent("full")
    session = agent.ok("open_session", server="site-a")["session_id"]
    job = agent.ok("start_job", server="direct", command="sleep 432")["job_id"]
    world.wait(lambda: bool(os.popen("pgrep -f '^sleep 432$'").read()), 10, "job running")
    world.api.call("DELETE", f"/agents/{agent.id}/tokens/{agent.token_id}")
    assert agent.post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 401
    for execution in (session, job):
        row = world.api.call("GET", f"/executions/{execution}")
        assert (row["state"], row["reason"]) == ("cancelled", "token_revoked")
    assert not os.popen("pgrep -f '^sleep 432$'").read()


def test_revocation_counts_even_while_the_executor_is_down(world: World) -> None:
    agent = world.agent("full")
    job = agent.ok("start_job", server="direct", command="sleep 543")["job_id"]
    world.wait(lambda: bool(os.popen("pgrep -f '^sleep 543$'").read()), 10, "job running")
    world.lab.stop_process("executor")
    world.api.call("DELETE", f"/agents/{agent.id}/tokens/{agent.token_id}")
    assert os.popen("pgrep -f '^sleep 543$'").read()
    world.lab.start_service("executor")
    world.wait(lambda: world.api.call("GET", f"/executions/{job}")["state"] != "running", 40, "job stopped")
    row = world.api.call("GET", f"/executions/{job}")
    assert (row["state"], row["reason"]) == ("cancelled", "token_revoked")
    assert not os.popen("pgrep -f '^sleep 543$'").read()


def test_transfer_link_dies_with_the_agent(world: World) -> None:
    agent = world.agent("full", "d")
    path = f"{world.home('d')}/late.txt"
    url = agent.ok("create_transfer", server="direct", path=path, direction="upload")["url"]
    world.api.call("PATCH", f"/agents/{agent.id}", {"disabled": True})
    assert agent.http.put(url, content=b"x").status_code == 401
    assert not Path(path).exists()


def test_expired_grant_and_source_network(world: World) -> None:
    api, agent = world.api, world.agent("read_only", "")
    policy = world.policy("read_only")
    body = {"agent_id": agent.id, "server_id": world.servers["d"]["id"], "policy_id": policy}
    api.call("POST", "/grants", {**body, "expires_at": time.time() + 2})
    assert agent.ok("list_servers")["servers"]
    time.sleep(2.5)
    assert not agent.ok("list_servers")["servers"]
    api.call("PATCH", f"/agents/{agent.id}", {"allowed_networks": ["198.18.0.0/15"]})
    assert agent.post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 403


def test_kill_switch(world: World) -> None:
    agent = world.agent("full")
    session = agent.ok("open_session", server="site-b")["session_id"]
    job = agent.ok("start_job", server="site-a", command="sleep 321")["job_id"]
    world.wait(lambda: bool(os.popen("pgrep -f '^sleep 321$'").read()), 15, "job running")
    world.api.call("POST", "/kill-switch", {"active": True, "reason": "test"})
    try:
        assert not os.popen("pgrep -f '^sleep 321$'").read()
        assert agent.refused("list_servers") == "kill_switch_active"
        for execution in (session, job):
            assert world.api.call("GET", f"/executions/{execution}")["state"] == "cancelled"
        for vpn in (world.wireguard, world.openvpn):
            assert world.vpn_state(vpn)["state"] == "down"
        error = world.api.call("POST", f"/servers/{world.servers['a']['id']}/test")
        assert error["code"] == "kill_switch_active"
        # It stays active across a restart of the executor.
        world.lab.stop_process("executor")
        world.lab.start_service("executor")
        world.wait(lambda: world.api.call("GET", "/overview")["executor_connected"], 30, "executor back")
        assert (
            world.api.call("POST", f"/servers/{world.servers['d']['id']}/test")["code"]
            == "kill_switch_active"
        )
    finally:
        world.api.call("POST", "/kill-switch", {"active": False})
    assert agent.ok("execute_command", server="site-a", command="cat site")["stdout"] == "site-a\n"


# -- host keys ----------------------------------------------------------------


def test_changed_host_key_blocks_the_connection(world: World) -> None:
    api, lab = world.api, world.lab
    agent = world.agent("full", "d")
    server_id = world.servers["d"]["id"]
    agent.ok("execute_command", server="direct", command="true")
    log = ROOT / "log" / "sshd-d.log"
    lab.start_sshd("d", fresh_key=True)
    time.sleep(1)
    drop_connections("d")
    before = log.stat().st_size
    result = api.call("POST", f"/servers/{server_id}/test")
    assert (result["ok"], result["code"]) == (False, "host_key_mismatch")
    assert agent.refused("execute_command", server="direct", command="id") == "host_key_mismatch"
    # The client left before it offered any credential.
    assert "userauth" not in log.read_bytes()[before:].decode()
    actions = [i["action"] for i in api.call("GET", "/audit?limit=20")["items"]]
    assert "server.host_key_mismatch" in actions

    # Trusting the new key is an explicit, authenticated decision.
    current = api.call("GET", f"/servers/{server_id}")
    keys = api.call("POST", "/servers/scan", {"host": current["host"], "port": 22})["host_keys"]
    assert {k["fingerprint"] for k in keys}.isdisjoint({k["fingerprint"] for k in current["host_keys"]})
    fields = ("alias", "name", "host", "username", "auth_kind")
    body = {k: current[k] for k in fields} | {"credential_id": world.key["id"], "host_keys": keys}
    api.call("PUT", f"/servers/{server_id}", body)
    assert api.call("POST", f"/servers/{server_id}/test")["ok"]


def test_password_is_bound_to_its_server(world: World) -> None:
    api, user = world.api, harness.SITES["d"]
    body = {
        "alias": "with-password",
        "name": "x",
        "host": f"{harness.NET}.30",
        "username": user,
        "auth_kind": "password",
        "password": harness.SERVER_PASSWORD,
        "host_keys": api.call("POST", "/servers/scan", {"host": f"{harness.NET}.30", "port": 22})[
            "host_keys"
        ],
    }
    server = api.call("POST", "/servers", body)
    path = f"/servers/{server['id']}"
    assert api.call("POST", f"{path}/test")["ok"]
    without = {k: v for k, v in body.items() if k != "password"}
    # Unrelated changes keep it; another destination does not.
    api.call("PUT", path, {**without, "description": "changed"})
    assert api.call("POST", f"{path}/test")["ok"]
    moved = {**without, "host": f"{harness.NET}.10"}
    assert api.call("PUT", path, moved, expect=422)["error"]["code"] == "password_required"

    agent = world.agent("full", "")
    grant = {"agent_id": agent.id, "server_id": server["id"], "policy_id": world.policy("full")}
    api.call("POST", "/grants", grant)
    # A remote file that contains the password, once in plain and once with an
    # escape sequence in the middle.
    word = harness.SERVER_PASSWORD
    note = Path(world.home("d"), "note")
    note.write_text(f"value {word} end\nvalue {word[:6]}\x1b[0m{word[6:]} end\n")
    leaked = agent.ok("execute_command", server="with-password", command="cat note")
    assert leaked["stdout"] == "value [REDACTED] end\n" * 2
    api.call("DELETE", path)


# -- secrets and isolation ----------------------------------------------------


def _secrets(world: World) -> dict[str, str]:
    client = ROOT / "client"
    key = (client / "id_ed25519").read_text().splitlines()
    wireguard = dict(
        line.split(" = ", 1) for line in (client / "site-a.conf").read_text().splitlines() if " = " in line
    )
    ovpn = (client / "site-b.ovpn").read_text()
    return {
        "ssh key": key[2],
        "wireguard key": wireguard["PrivateKey"].strip(),
        "wireguard psk": wireguard["PresharedKey"].strip(),
        "openvpn key": ovpn.split("BEGIN ENCRYPTED PRIVATE KEY-----\n")[1].splitlines()[1],
        "openvpn password": "vpn\\\\ pass",
        "key passphrase": "lab-key-passphrase",
        "server password": harness.SERVER_PASSWORD,
        "admin password": harness.ADMIN[1],
    }


def test_secrets_appear_nowhere(world: World, full: Agent) -> None:
    for site in ("site-a", "site-b", "direct"):
        full.ok("execute_command", server=site, command="true")
    secrets = _secrets(world) | {"agent token": full.token.split("_", 2)[2]}
    places: dict[str, str] = {}
    schema = json.loads((harness.REPO / "frontend" / "openapi.json").read_text())
    for path, methods in schema["paths"].items():
        if "get" not in methods or path in ("/api/events",):
            continue
        ids = {
            "vpn_id": world.wireguard["id"],
            "server_id": world.servers["a"]["id"],
            "agent_id": full.id,
            "execution_id": world.api.call("GET", "/executions?limit=1")["items"][0]["id"],
        }
        url = path.removeprefix("/api").format(**ids)
        places[path] = json.dumps(world.api.call("GET", url))
    places["openvpn diagnostics"] = json.dumps(
        world.api.call("GET", f"/vpns/{world.openvpn['id']}/diagnostics")
    )
    for log in ("control", "executor", "mcp", "netd"):
        places[f"{log}.log"] = (ROOT / "log" / f"{log}.log").read_text()
    for file in (ROOT / "var").rglob("*"):
        if file.is_file():
            places[str(file)] = file.read_bytes().decode("latin-1")
    places["processes"] = subprocess.run(["ps", "axeww", "-o", "args"], capture_output=True, text=True).stdout
    assert len(places) > 25
    for where, text in places.items():
        for name, secret in secrets.items():
            assert secret not in text, f"{name} found in {where}"


def test_processes_cannot_reach_each_others_secrets(world: World) -> None:
    vault, master = ROOT / "var/executor/vault.db", ROOT / "etc/master.key"
    control_db, tls_key = ROOT / "var/control/control.db", ROOT / "etc/tls/server.key"
    ca_key = ROOT / "etc/tls/ca.key"
    may_not_read = {
        "nestyx-control": (vault, master, ca_key),
        "nestyx-mcp": (vault, master, control_db, ca_key),
        "nestyx-exec": (control_db, tls_key, ca_key),
        harness.OVPN_USER: (vault, master, control_db, tls_key, ca_key),
    }
    for user, files in may_not_read.items():
        for file in files:
            assert file.exists()
            done = as_user(user, "cat", str(file))
            assert "Permission denied" in done.stderr, f"{user} can read {file}"


@pytest.mark.parametrize(
    ("user", "socket"),
    [
        ("nestyx-mcp", "executor"),
        ("nestyx-mcp", "netd"),
        ("nestyx-control", "netd"),
        ("nestyx-exec", "agent"),
        (harness.OVPN_USER, "netd"),
        ("nobody", "agent"),
        ("root", "executor"),
    ],
)
def test_sockets_accept_only_their_one_client(world: World, user: str, socket: str) -> None:
    owner = {"agent": "control"}.get(socket, socket)
    path = ROOT / "run" / f"nestyx-gate-{owner}" / f"{socket}.sock"
    assert path.is_socket()
    script = (
        "import socket,struct,json,sys\n"
        "s=socket.socket(socket.AF_UNIX);s.settimeout(3);s.connect(sys.argv[1])\n"
        "p=json.dumps({'m':'status','p':{}}).encode();s.sendall(struct.pack('>II',len(p),0)+p)\n"
        "d=s.recv(4096);print('ANSWER' if d and b'\"r\"' in d else 'REFUSED')\n"
    )
    done = as_user(user, harness.PYTHON, "-c", script, str(path))
    assert "ANSWER" not in done.stdout, done.stdout + done.stderr


def test_services_run_without_capabilities(world: World) -> None:
    for name in ("control", "mcp", "executor"):
        status = Path(f"/proc/{world.lab.processes[name].pid}/status").read_text()
        assert "CapEff:\t0000000000000000" in status
    executor = world.lab.processes["executor"].pid
    done = as_user("nestyx-exec", "cat", f"/proc/{executor}/environ")
    assert "Permission denied" in done.stderr


# -- web ----------------------------------------------------------------------


def test_cross_site_requests_are_rejected(world: World) -> None:
    http = world.api.http
    token = http.headers["X-CSRF-Token"]
    body = {"name": "csrf"}
    url = "/api/groups"
    evil = {"Origin": "https://evil.example.com"}
    assert http.post(url, json=body, headers=evil).status_code == 403
    assert http.get("/api/servers", headers=evil).status_code == 403
    assert (
        http.post(url, json=body, headers={"X-CSRF-Token": "wrong"}).json()["error"]["code"] == "csrf_failed"
    )
    assert http.post(url, json=body, headers={"Host": "rebind.example.com"}).status_code == 421
    assert "csrf" not in {g["name"] for g in world.api.call("GET", "/groups")}
    assert token == http.headers["X-CSRF-Token"]


def test_mcp_rejects_foreign_origins_and_hosts(full: Agent) -> None:
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    assert full.post(message).status_code == 200
    assert full.post(message, Origin="https://evil.example.com").status_code == 403
    assert full.post(message, Host="rebind.example.com").status_code == 421
    assert full.http.get("/transfer/" + "a" * 43, headers={"Host": "rebind.example.com"}).status_code == 421


def test_security_headers_and_cookie(world: World) -> None:
    response = world.api.http.get("/api/settings")
    policy = response.headers["content-security-policy"]
    assert "default-src 'none'" in policy
    assert "script-src 'self';" in policy
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["cache-control"] == "no-store"
    login = {"username": harness.ADMIN[0], "password": harness.ADMIN[1]}
    cookie = world.api.http.post("/api/auth/login", json=login).headers["set-cookie"].lower()
    assert cookie.startswith("__host-")
    for flag in ("httponly", "secure", "samesite=strict", "path=/"):
        assert flag in cookie
    world.api.login()


def test_roles(world: World) -> None:
    password = "another-long-passphrase-7"
    admin = world.api
    for role in ("viewer", "operator"):
        admin.call("POST", "/users", {"username": role, "password": password, "role": role})
    viewer, operator = harness.Api(), harness.Api()
    viewer.login("viewer", password)
    operator.login("operator", password)
    direct = world.servers["d"]["id"]
    assert viewer.call("GET", "/servers")
    for method, path, body in (
        ("POST", f"/servers/{direct}/test", None),
        ("POST", "/kill-switch", {"active": True}),
        ("DELETE", f"/servers/{direct}", None),
        ("GET", "/users", None),
        ("GET", "/audit/export.csv", None),
    ):
        assert viewer.call(method, path, body, expect=403)["error"]["code"] == "role_required"
    assert operator.call("POST", f"/servers/{direct}/test")["ok"]
    for method, path, body in (
        ("DELETE", f"/servers/{direct}", None),
        ("POST", "/agents", {"name": "x"}),
        ("POST", "/kill-switch", {"active": False}),
    ):
        assert operator.call(method, path, body, expect=403)["error"]["code"] == "role_required"
    me = next(u for u in admin.call("GET", "/users") if u["username"] == "viewer")
    admin.call("PATCH", f"/users/{me['id']}", {"disabled": True})
    viewer.call("GET", "/servers", expect=401)


def test_login_is_throttled(world: World) -> None:
    api = harness.Api()
    codes = [
        api.http.post("/api/auth/login", json={"username": "nobody", "password": "x"}).status_code
        for _ in range(12)
    ]
    assert codes[0] == 401
    assert codes[-1] == 429
    # The administrator signs in from the same address in this lab; start afresh.
    world.lab.stop_process("control")
    world.lab.start_service("control")
    world.lab.wait_http(f"https://127.0.0.1:{harness.CONTROL_PORT}/healthz")
    world.wait(lambda: world.api.call("GET", "/overview")["executor_connected"], 30, "executor link")


def test_setup_is_closed_after_the_first_administrator(world: World) -> None:
    body = {"token": "x", "username": "second", "password": "correct-horse-battery-43"}
    assert harness.Api().call("POST", "/setup", body, expect=409)["error"]["code"] == "setup_done"


def test_validation_errors_do_not_echo_secrets(world: World) -> None:
    secret = "THIS-IS-A-SECRET"
    body = {"name": "", "private_key": secret, "unexpected": secret}
    response = world.api.http.post("/api/credentials/import", json=body)
    assert response.status_code == 422
    assert secret not in response.text


def test_rate_limit(world: World) -> None:
    agent = world.agent("read_only", "d")
    world.settings(requests_per_minute=10)
    try:
        results = [agent.call("list_servers") for _ in range(30)]
        assert "error" not in results[0]
        assert results[-1]["error"]["code"] == "rate_limited"
    finally:
        world.settings(requests_per_minute=6000)


def test_audit_chain_detects_changes(world: World) -> None:
    import sqlite3

    assert world.api.call("GET", "/audit/verify")["ok"]
    path = ROOT / "var/control/control.db"
    with sqlite3.connect(path) as db:
        seq, original = db.execute(
            "SELECT seq, actor_name FROM audit ORDER BY seq LIMIT 1 OFFSET 20"
        ).fetchone()
        db.execute("UPDATE audit SET actor_name='nobody' WHERE seq=?", (seq,))
    try:
        checked = world.api.call("GET", "/audit/verify")
        assert (checked["ok"], checked["broken_at"]) == (False, seq)
    finally:
        with sqlite3.connect(path) as db:
            db.execute("UPDATE audit SET actor_name=? WHERE seq=?", (original, seq))
    assert world.api.call("GET", "/audit/verify")["ok"]


def test_unknown_paths(world: World) -> None:
    http: httpx.Client = world.api.http
    assert http.get("/api/nothing").status_code == 404
    for path in ("/../etc/passwd", "/%2e%2e/%2e%2e/etc/passwd", "/..%2f..%2fetc%2fpasswd"):
        assert "root:" not in http.get(path).text

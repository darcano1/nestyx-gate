"""Integration tests against real sshd, WireGuard and OpenVPN servers.

The whole gateway runs as in production: four processes, four users, HTTPS. Tests
talk to it only through the dashboard API and the MCP endpoint.
"""

from __future__ import annotations

import contextlib
import itertools
import json
import os
import sqlite3
import ssl
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

# The third instance, so the suite can run next to a lab used for manual work.
os.environ.setdefault("NESTYX_LAB_INSTANCE", "2")
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lab"))

import lab as harness

_names = itertools.count(1)


def drop_connections(site: str) -> None:
    """End every open connection of this server. The processes are called sshd-session since OpenSSH 9.8."""
    os.system(f"pkill -KILL -f '^sshd(-session)?: {harness.SITES[site]}[ @]'")


@contextlib.contextmanager
def control_database() -> Iterator[sqlite3.Connection]:
    """Change the gateway's database behind its back.

    The connection is closed at once. One that is only forgotten stays open until the
    garbage collector runs, and loses its locks when a test reads the database files.
    After a restart the gateway would then not see what this process writes.
    """
    path = harness.ROOT / "var/control/control.db"
    with contextlib.closing(sqlite3.connect(path, timeout=10)) as db, db:
        yield db


def host_routes() -> list[str]:
    """Every IPv4 route of the host. IPv6 routes carry a countdown."""
    done = subprocess.run(
        ["ip", "-4", "route", "show", "table", "all"], capture_output=True, text=True, check=True
    )
    return sorted(line.strip() for line in done.stdout.splitlines())


class Agent:
    """An MCP client that speaks plain JSON-RPC."""

    def __init__(self, agent_id: str, token: str, token_id: str) -> None:
        self.id, self.token, self.token_id = agent_id, token, token_id
        context = ssl.create_default_context(cafile=str(harness.ROOT / "etc/tls/ca.crt"))
        self.http = httpx.Client(
            base_url=f"https://127.0.0.1:{harness.MCP_PORT}",
            verify=context,
            timeout=90,
            headers={"Authorization": f"Bearer {token}"},
        )

    def post(self, message: dict[str, Any], **headers: str) -> httpx.Response:
        return self.http.post(
            "/mcp",
            json=message,
            headers={
                "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": "2025-06-18",
                **headers,
            },
        )

    def call(self, tool: str, **arguments: Any) -> dict[str, Any]:
        """The structured result; a refused call has the key 'error'."""
        response = self.post(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": tool, "arguments": arguments},
            }
        )
        assert response.status_code == 200, response.text
        result: dict[str, Any] = response.json()["result"]
        content: dict[str, Any] = result["structuredContent"]
        assert bool(result.get("isError")) == ("error" in content)
        return content

    def ok(self, tool: str, **arguments: Any) -> dict[str, Any]:
        result = self.call(tool, **arguments)
        assert "error" not in result, result
        return result

    def refused(self, tool: str, **arguments: Any) -> str:
        result = self.call(tool, **arguments)
        assert "error" in result, result
        return str(result["error"]["code"])

    def wait_job(self, job_id: str, seconds: float = 60) -> dict[str, Any]:
        deadline = time.time() + seconds
        out, err, text = 0, 0, ""
        while True:
            part = self.ok(
                "get_job_output", job_id=job_id, stdout_offset=out, stderr_offset=err, wait_seconds=5
            )
            text += part["stdout"]
            out, err = part["next_stdout_offset"], part["next_stderr_offset"]
            if part["complete"]:
                return {**part, "stdout": text}
            assert time.time() < deadline, f"job still {part['status']}"


class World:
    """A configured gateway: one server behind each VPN, one without."""

    def __init__(self, lab: harness.Lab) -> None:
        self.lab = lab
        self.routes_before = host_routes()  # no VPN is known to the gateway yet
        self.client_dir = harness.ROOT / "client"
        self.api = harness.Api()
        self.api.setup(lab.cli("setup-token").split("setup token:")[1].split()[0])
        call = self.api.call
        key = (self.client_dir / "id_ed25519").read_text()
        self.key = call("POST", "/credentials/import", {"name": "lab", "private_key": key})
        self.wireguard = call("POST", "/vpns", self.wireguard_body("site-a"))
        self.openvpn = call("POST", "/vpns", self.openvpn_body("site-b"))
        users = harness.SITES
        self.servers = {
            "a": self.api.server("site-a", "app.internal", users["a"], self.key["id"], self.wireguard["id"]),
            "b": self.api.server("site-b", "10.0.0.10", users["b"], self.key["id"], self.openvpn["id"]),
            "d": self.api.server("direct", f"{harness.NET}.30", users["d"], self.key["id"]),
        }
        self.settings(full_access_enabled=True, requests_per_minute=6000, max_parallel_operations=50)

    def wireguard_body(self, name: str, **extra: Any) -> dict[str, Any]:
        return {
            "name": name,
            "kind": "wireguard",
            "text": (self.client_dir / "site-a.conf").read_text(),
            **extra,
        }

    def openvpn_body(self, name: str, **extra: Any) -> dict[str, Any]:
        return {
            "name": name,
            "kind": "openvpn",
            "text": (self.client_dir / "site-b.ovpn").read_text(),
            "username": "labuser",
            "password": 'lab "vpn\\ pass',
            "key_passphrase": "lab-key-passphrase",
            **extra,
        }

    def settings(self, **changes: Any) -> None:
        self.api.call("PUT", "/settings", {**self.api.call("GET", "/settings"), **changes})

    def home(self, site: str) -> str:
        return str(harness.ROOT / "home" / harness.SITES[site])

    def policy(self, mode: str, **rules: Any) -> str:
        body = {"name": f"policy {next(_names)}", "mode": mode, "rules": rules}
        return str(self.api.call("POST", "/policies", body)["id"])

    def agent(self, mode: str = "full", sites: str = "abd", **rules: Any) -> Agent:
        created = self.api.call("POST", "/agents", {"name": f"agent {next(_names)}"})
        policy = self.policy(mode, **rules)
        for site in sites:
            self.api.call(
                "POST",
                "/grants",
                {"agent_id": created["id"], "server_id": self.servers[site]["id"], "policy_id": policy},
            )
        token = self.api.call("POST", f"/agents/{created['id']}/tokens", {"label": "test"})
        return Agent(created["id"], token["token"], token["id"])

    def vpn_state(self, vpn: dict[str, Any]) -> dict[str, Any]:
        state: dict[str, Any] = self.api.call("GET", f"/vpns/{vpn['id']}")["status"]
        return state

    def wait(self, condition: Any, seconds: float, what: str) -> None:
        deadline = time.time() + seconds
        while not condition():
            assert time.time() < deadline, f"timeout: {what}"
            time.sleep(0.3)


@pytest.fixture(scope="session")
def lab() -> Iterator[harness.Lab]:
    if os.geteuid() != 0:
        pytest.skip("the lab needs root")
    instance = harness.Lab()
    try:
        instance.up()
        yield instance
    finally:
        if os.environ.get("NESTYX_LAB_KEEP_LOGS"):
            target = Path(os.environ["NESTYX_LAB_KEEP_LOGS"])
            target.mkdir(parents=True, exist_ok=True)
            for log in (harness.ROOT / "log").glob("*.log"):
                (target / log.name).write_bytes(log.read_bytes())
        instance.down()


@pytest.fixture(scope="session")
def world(lab: harness.Lab) -> World:
    return World(lab)


@pytest.fixture(scope="session")
def full(world: World) -> Agent:
    return world.agent("full")


def dump(value: Any) -> str:
    return json.dumps(value)

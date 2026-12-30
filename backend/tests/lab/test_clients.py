"""The endpoint and the stdio connector with the official MCP client."""

from __future__ import annotations

import json
import os
import ssl
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx2
import pytest
from mcp import Client, StdioServerParameters
from mcp.client.streamable_http import streamable_http_client

import lab as harness
from nestyx_gate.common.tools import TOOLS

from .conftest import Agent, World

CONNECTOR = harness.REPO / "connector" / "src" / "nestyx_gate_connect.py"
CA = harness.ROOT / "etc/tls/ca.crt"
URL = f"https://127.0.0.1:{harness.MCP_PORT}/mcp"


async def exercise(client: Client) -> None:
    listed = await client.list_tools()
    assert {tool.name for tool in listed.tools} == set(TOOLS)
    result = await client.call_tool(
        "execute_command", {"server": "site-a", "command": "cat site; echo é >&2"}
    )
    assert not result.is_error
    content: Any = result.structured_content
    assert (content["stdout"], content["stderr"]) == ("site-a\n", "é\n")
    refused = await client.call_tool("describe_server", {"server": "nope"})
    assert refused.is_error


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_streamable_http(world: World, full: Agent, mode: Any) -> None:
    """'auto' speaks the stateless 2026-07-28 revision, 'legacy' starts with initialize."""
    context = ssl.create_default_context(cafile=str(CA))
    headers = {"Authorization": f"Bearer {full.token}"}
    async with (
        httpx2.AsyncClient(headers=headers, verify=context, timeout=60) as http,
        Client(streamable_http_client(URL, http_client=http), mode=mode) as client,
    ):
        await exercise(client)


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_stdio_connector(world: World, full: Agent, mode: Any) -> None:
    server = StdioServerParameters(
        command=sys.executable,
        args=["-I", str(CONNECTOR), "--url", URL, "--ca-file", str(CA)],
        env={"NESTYX_GATE_TOKEN": full.token},
    )
    async with Client(server, mode=mode) as client:
        await exercise(client)


def connector(lines: list[bytes], ca: Path | None = CA, **env: str) -> list[dict[str, Any]]:
    argv = [sys.executable, "-I", str(CONNECTOR), "--url", URL, *(["--ca-file", str(ca)] if ca else [])]
    done = subprocess.run(
        argv, input=b"\n".join(lines) + b"\n", capture_output=True, env={**os.environ, **env}, timeout=60
    )
    assert b"Traceback" not in done.stderr, done.stderr.decode()
    return [json.loads(line) for line in done.stdout.splitlines()]


def test_connector_answers_every_request(world: World, full: Agent) -> None:
    listing = json.dumps({"jsonrpc": "2.0", "id": "a", "method": "tools/list"}).encode()
    # An untrusted certificate stops the connector before it sends the token.
    [reply] = connector([listing], ca=None, NESTYX_GATE_TOKEN=full.token)
    assert reply["id"] == "a"
    assert "certificate not trusted" in reply["error"]["message"]
    [reply] = connector([listing], NESTYX_GATE_TOKEN="ngt_wrong")
    assert "rejected the agent token" in reply["error"]["message"]
    assert "ngt_wrong" not in str(reply)
    replies = connector([b"not json", b"", b"[1]", listing], NESTYX_GATE_TOKEN=full.token)
    assert [r["id"] for r in replies] == [None, None, "a"]


def test_connector_refuses_an_endless_message(world: World, full: Agent) -> None:
    listing = json.dumps({"jsonrpc": "2.0", "id": "after", "method": "tools/list"}).encode()
    replies = connector([b"x" * (9 * 1024 * 1024), listing], NESTYX_GATE_TOKEN=full.token)
    assert replies[0]["error"]["message"] == "Message too large"
    assert [r["id"] for r in replies] == [None, "after"]


def test_connector_needs_a_token() -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("NESTYX_GATE")}
    argv = [sys.executable, "-I", str(CONNECTOR), "--url", URL]
    done = subprocess.run(argv, capture_output=True, text=True, env=env)
    assert done.returncode == 2
    assert "NESTYX_GATE_TOKEN" in done.stderr

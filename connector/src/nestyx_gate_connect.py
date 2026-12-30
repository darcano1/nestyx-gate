#!/usr/bin/env python3
"""stdio bridge to a Nestyx Gate MCP endpoint.

For MCP clients that can only start a local program. It forwards JSON-RPC
messages between standard input/output and the gateway over HTTPS. Python 3.9+,
standard library only, no state on disk.
"""

from __future__ import annotations

import argparse
import base64
import http.client
import json
import os
import re
import ssl
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

__version__ = "0.1.0"

VERSION_KEY = "io.modelcontextprotocol/protocolVersion"
MAX_LINE = 4 * 1024 * 1024
#: Requests accepted before the client has to wait for answers.
MAX_WAITING = 64
Json = Dict[str, Any]


class Bridge:
    def __init__(self, url: str, token: str, ca_file: Optional[str], timeout: float) -> None:
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname:
            raise ValueError("the URL must start with https://")
        self._host, self._port = parts.hostname, parts.port or 443
        self._path = parts.path or "/mcp"
        self._token = token
        self._timeout = timeout
        self._context = ssl.create_default_context(cafile=ca_file)
        self._output = threading.Lock()
        self._active: Dict[Any, http.client.HTTPSConnection] = {}
        self._version: Optional[str] = None

    def emit(self, message: Json) -> None:
        with self._output:
            sys.stdout.write(json.dumps(message, separators=(",", ":")) + "\n")
            sys.stdout.flush()

    def _headers(self, message: Json) -> Dict[str, str]:
        params = message.get("params") or {}
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": f"nestyx-gate-connect/{__version__}",
        }
        version = (params.get("_meta") or {}).get(VERSION_KEY) or self._version
        if version:
            headers["MCP-Protocol-Version"] = str(version)
        method = message.get("method")
        if method:
            headers["Mcp-Method"] = _header_value(str(method))
            name = params.get("name") or params.get("uri")
            if name and method in ("tools/call", "resources/read", "prompts/get"):
                headers["Mcp-Name"] = _header_value(str(name))
        return headers

    def forward(self, message: Json) -> None:
        identifier = message.get("id")
        try:
            self._exchange(message, identifier)
        except Exception as exc:  # every request must get an answer
            if identifier is not None:
                reason = "certificate not trusted" if isinstance(exc, ssl.SSLCertVerificationError) else type(exc).__name__
                self.fail(identifier, f"Cannot reach Nestyx Gate at {self._host}:{self._port} ({reason})")
        finally:
            self._active.pop(identifier, None)

    def fail(self, identifier: Any, text: str) -> None:
        self.emit({"jsonrpc": "2.0", "id": identifier, "error": {"code": -32000, "message": text}})

    def _exchange(self, message: Json, identifier: Any) -> None:
        connection = http.client.HTTPSConnection(
            self._host, self._port, timeout=self._timeout, context=self._context
        )
        if identifier is not None:
            self._active[identifier] = connection
        try:
            connection.request("POST", self._path, json.dumps(message).encode(), self._headers(message))
            response = connection.getresponse()
            kind = response.getheader("Content-Type", "")
            if kind.startswith("text/event-stream"):
                for event in _events(response):
                    self._deliver(event)
                return
            body = response.read(MAX_LINE * 4)
            if identifier is None:
                return
            try:
                reply = json.loads(body)
            except ValueError:
                reply = None
            if isinstance(reply, dict) and reply.get("jsonrpc") == "2.0":
                if reply.get("id") is None:
                    reply["id"] = identifier
                self._deliver(reply)
            elif response.status == 401:
                self.fail(identifier, "Nestyx Gate rejected the agent token. It may be wrong, expired or revoked.")
            else:
                detail = ((reply or {}).get("error") or {}).get("message", "") if isinstance(reply, dict) else ""
                self.fail(identifier, f"Nestyx Gate answered with HTTP {response.status}. {detail}".strip())
        finally:
            connection.close()

    def _deliver(self, reply: Json) -> None:
        result = reply.get("result")
        if isinstance(result, dict) and isinstance(result.get("protocolVersion"), str):
            # Answer to 'initialize': later requests must name the agreed version.
            self._version = result["protocolVersion"]
        self.emit(reply)

    def cancel(self, message: Json) -> None:
        """Over HTTP a request is cancelled by closing its connection."""
        connection = self._active.get((message.get("params") or {}).get("requestId"))
        if connection and connection.sock:
            try:
                connection.sock.shutdown(2)
            except OSError:
                pass

    def run(self) -> None:
        free = threading.BoundedSemaphore(MAX_WAITING)
        with ThreadPoolExecutor(max_workers=16) as pool:
            while line := sys.stdin.buffer.readline(MAX_LINE + 1):
                if len(line) > MAX_LINE:
                    while line and not line.endswith(b"\n"):
                        line = sys.stdin.buffer.readline(MAX_LINE)
                    self.emit(
                        {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Message too large"}}
                    )
                    continue
                if not line.strip():
                    continue
                try:
                    message = json.loads(line)
                    if not isinstance(message, dict):
                        raise ValueError
                except ValueError:
                    self.emit(
                        {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
                    )
                    continue
                if message.get("method") == "notifications/cancelled":
                    self.cancel(message)
                elif message.get("method") == "initialize":
                    # Everything after it depends on the negotiated version.
                    self.forward(message)
                else:
                    free.acquire()
                    pool.submit(self.forward, message).add_done_callback(lambda _: free.release())


def _header_value(value: str) -> str:
    if re.fullmatch(r"[\x21-\x7e](?:[\x20-\x7e]*[\x21-\x7e])?", value) and not value.startswith("=?base64?"):
        return value
    return "=?base64?" + base64.b64encode(value.encode()).decode() + "?="


def _events(response: http.client.HTTPResponse) -> Any:
    data, size = [], 0
    while raw := response.readline(4 * MAX_LINE):
        size += len(raw)
        if size > 4 * MAX_LINE:
            raise ValueError("event too large")
        line = raw.decode("utf-8").rstrip("\r\n")
        if line.startswith("data:"):
            data.append(line[5:].lstrip(" "))
        elif not line:
            size = 0
            if not data:
                continue
            message = json.loads("\n".join(data))
            data = []
            if isinstance(message, dict):
                yield message


def main() -> None:
    parser = argparse.ArgumentParser(prog="nestyx-gate-connect", description="stdio bridge to Nestyx Gate")
    parser.add_argument("--url", default=os.environ.get("NESTYX_GATE_URL"), help="https://HOST:8444/mcp")
    parser.add_argument("--ca-file", default=os.environ.get("NESTYX_GATE_CA_FILE"), help="CA certificate of the gateway")
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args()
    # Only from the environment: arguments are visible to other local users.
    token = os.environ.get("NESTYX_GATE_TOKEN", "")
    if not args.url or not token:
        parser.exit(2, "Set --url (or NESTYX_GATE_URL) and NESTYX_GATE_TOKEN.\n")
    try:
        bridge = Bridge(args.url, token, args.ca_file, args.timeout)
    except (ValueError, OSError) as exc:
        parser.exit(2, f"nestyx-gate-connect: {exc}\n")
    try:
        bridge.run()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

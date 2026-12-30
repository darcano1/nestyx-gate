"""SSH connections: pinned host keys, pooled, bound to their tunnel lease."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

import asyncssh

from ..common.errors import GateError
from .tunnels import TunnelManager, VpnRef
from .vault import SecretProvider

log = logging.getLogger("nestyx_gate.ssh")
Json = dict[str, Any]

IDLE_SECONDS = 60
# OpenSSH allows 10 channels per connection by default (MaxSessions).
CHANNELS_PER_CONNECTION = 8
HOST_KEY_ALGORITHMS = (
    ("ssh-ed25519",),
    ("ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521"),
    ("rsa-sha2-512", "rsa-sha2-256"),
)


@dataclass(frozen=True)
class Target:
    """One managed server, as described by control. Holds references, not secrets."""

    server_id: str
    host: str
    port: int
    username: str
    auth_kind: str
    secret_id: str
    host_keys: tuple[str, ...]
    platform: str
    login_shell: bool
    vpn: VpnRef | None

    @classmethod
    def from_json(cls, data: Json) -> Target:
        return cls(
            server_id=str(data["server_id"]),
            host=str(data["host"]),
            port=int(data["port"]),
            username=str(data["username"]),
            auth_kind=str(data["auth"]["kind"]),
            secret_id=str(data["auth"]["secret_id"]),
            host_keys=tuple(data["host_keys"]),
            platform=str(data.get("platform", "linux")),
            login_shell=bool(data.get("login_shell", False)),
            vpn=VpnRef.from_json(data["vpn"]) if data.get("vpn") else None,
        )

    @property
    def binding(self) -> str:
        """What a password is valid for. The VPN counts: another one leads to another machine."""
        vpn = self.vpn.secret_id if self.vpn else None
        return json.dumps([self.username, self.host.lower(), self.port, vpn])


def load_private_key(text: str, passphrase: str | None) -> asyncssh.SSHKey:
    try:
        return asyncssh.import_private_key(text, passphrase)
    except asyncssh.KeyEncryptionError:
        raise GateError(
            "key_passphrase_rejected" if passphrase else "key_passphrase_missing",
            "The passphrase of the private key is wrong."
            if passphrase
            else "The private key is encrypted. Enter its passphrase.",
        ) from None
    except asyncssh.KeyImportError:
        raise GateError(
            "invalid_private_key", "This is not a supported private key. Paste an OpenSSH or PEM private key."
        ) from None


def fingerprint(public_key: str) -> Json:
    key = asyncssh.import_public_key(public_key)
    return {
        "algorithm": key.get_algorithm(),
        "fingerprint": key.get_fingerprint(),
        "public_key": key.export_public_key().decode().strip().rsplit(" ", 1)[0]
        if key.get_comment()
        else key.export_public_key().decode().strip(),
    }


class _Entry:
    def __init__(self, target: Target) -> None:
        self.target = target
        self.users = 0
        self.ready: asyncio.Future[asyncssh.SSHClientConnection] = asyncio.get_running_loop().create_future()
        self.close = asyncio.Event()
        self.task: asyncio.Task[None] | None = None
        self.idle: asyncio.TimerHandle | None = None


class SshPool:
    def __init__(self, tunnels: TunnelManager, vault: SecretProvider, emit: Callable[[Json], None]) -> None:
        self._tunnels = tunnels
        self._vault = vault
        self._emit = emit
        self._entries: dict[Target, list[_Entry]] = {}

    # -- credentials ---------------------------------------------------------

    def _credentials(self, target: Target) -> Json:
        if target.auth_kind == "password":
            secret = self._vault.open(target.secret_id, "ssh_password")
            # Control chooses the target, but it cannot send the password anywhere else.
            if secret["binding"] != target.binding or not set(target.host_keys) <= set(secret["host_keys"]):
                raise GateError(
                    "password_not_valid_here",
                    "The stored password was entered for a different user, address, VPN or host key. "
                    "Enter it again.",
                    409,
                )
            return {
                "password": secret["password"],
                "client_keys": None,
                "preferred_auth": "password,keyboard-interactive",
            }
        secret = self._vault.open(target.secret_id, "ssh_key")
        key = load_private_key(secret["private_key"], secret.get("passphrase"))
        return {"client_keys": [key], "password": None, "preferred_auth": "publickey"}

    def redaction_values(self, target: Target) -> list[str]:
        if target.auth_kind == "password":
            return [self._vault.open(target.secret_id, "ssh_password")["password"]]
        secret = self._vault.open(target.secret_id, "ssh_key")
        body = [line for line in secret["private_key"].splitlines() if not line.startswith("-----")]
        return [*body, *([secret["passphrase"]] if secret.get("passphrase") else [])]

    # -- connecting ----------------------------------------------------------

    async def _connect(self, target: Target) -> asyncssh.SSHClientConnection:
        if not target.host_keys:
            raise GateError(
                "host_key_not_trusted",
                "No host key is trusted for this server yet. An administrator must confirm it first.",
                409,
            )
        credentials = self._credentials(target)
        trusted = [asyncssh.import_public_key(k) for k in target.host_keys]
        sock = await self._tunnels.open_tcp(target.vpn, target.host, target.port)
        try:
            async with asyncio.timeout(30):
                return await asyncssh.connect(
                    target.host,
                    target.port,
                    sock=sock,
                    username=target.username,
                    known_hosts=(trusted, [], []),
                    # Nothing from the environment of the gateway may influence a connection.
                    config=None,
                    agent_path=None,
                    agent_forwarding=False,
                    x11_forwarding=False,
                    gss_host=None,
                    # Current ciphers only; AES first because servers have it in hardware.
                    encryption_algs=[
                        "aes256-gcm@openssh.com",
                        "aes128-gcm@openssh.com",
                        "chacha20-poly1305@openssh.com",
                        "aes256-ctr",
                        "aes128-ctr",
                    ],
                    # Only the pinned host keys count, not CAs from a home directory.
                    x509_trusted_certs=None,
                    x509_trusted_cert_paths=[],
                    keepalive_interval=15,
                    keepalive_count_max=4,
                    login_timeout=25,
                    client_version="NestyxGate",
                    **credentials,
                )
        except asyncssh.HostKeyNotVerifiable:
            self._emit({"type": "host_key_mismatch", "server_id": target.server_id})
            raise GateError(
                "host_key_mismatch",
                "The server presented a host key that is not the trusted one. The connection was blocked. "
                "If the server was reinstalled, an administrator must review and trust the new key.",
                409,
            ) from None
        except asyncssh.PermissionDenied:
            raise GateError(
                "ssh_auth_failed",
                f"The server rejected the credential for user '{target.username}'.",
                502,
            ) from None
        except (asyncssh.KeyExchangeFailed, asyncssh.ProtocolNotSupported):
            # With pinned keys this also covers a server that no longer offers the pinned type.
            raise GateError(
                "ssh_negotiation_failed",
                "The server offers no algorithm or host key type that matches the trusted configuration.",
                502,
            ) from None
        except (OSError, asyncssh.Error, TimeoutError) as exc:
            log.warning(
                "ssh handshake with %s failed: %s: %s", target.server_id, type(exc).__name__, str(exc)[:200]
            )
            raise GateError("ssh_failed", "The SSH connection failed during the handshake.", 502) from None

    async def _run(self, entry: _Entry) -> None:
        """Owns the connection. The tunnel lease lives exactly as long as this task."""
        target = entry.target
        try:
            async with contextlib.AsyncExitStack() as stack:
                if target.vpn:
                    await stack.enter_async_context(self._tunnels.lease(target.vpn))
                connection = await self._connect(target)
                if not entry.ready.done():
                    entry.ready.set_result(connection)
                closed = asyncio.ensure_future(connection.wait_closed())
                requested = asyncio.ensure_future(entry.close.wait())
                try:
                    await asyncio.wait({closed, requested}, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    requested.cancel()
                    self._forget(entry)
                    connection.close()
                    try:
                        async with asyncio.timeout(3):
                            await closed
                    except (TimeoutError, asyncssh.Error, OSError):
                        connection.abort()
        except GateError as exc:
            if not entry.ready.done():
                entry.ready.set_exception(exc)
        except Exception:
            log.exception("ssh connection task failed")
            if not entry.ready.done():
                entry.ready.set_exception(GateError("ssh_failed", "The SSH connection failed.", 502))
        finally:
            self._forget(entry)
            if not entry.ready.done():
                entry.ready.set_exception(GateError("ssh_failed", "The SSH connection was cancelled.", 502))
            # Mark as retrieved: there may be no waiter left.
            entry.ready.exception()

    def _forget(self, entry: _Entry) -> None:
        entries = self._entries.get(entry.target, [])
        if entry in entries:
            entries.remove(entry)
        if not entries:
            self._entries.pop(entry.target, None)

    @contextlib.asynccontextmanager
    async def use(self, target: Target) -> AsyncIterator[asyncssh.SSHClientConnection]:
        entries = self._entries.setdefault(target, [])
        entry = next((e for e in entries if e.users < CHANNELS_PER_CONNECTION and not e.close.is_set()), None)
        if entry is None:
            entry = _Entry(target)
            entries.append(entry)
            entry.task = asyncio.create_task(self._run(entry))
        entry.users += 1
        if entry.idle:
            entry.idle.cancel()
            entry.idle = None
        try:
            yield await asyncio.shield(entry.ready)
        finally:
            entry.users -= 1
            if entry.users == 0:
                delay = 0 if self._tunnels.frozen else IDLE_SECONDS
                entry.idle = asyncio.get_running_loop().call_later(delay, entry.close.set)

    async def close(self, server_id: str | None = None) -> None:
        tasks = []
        for entries in list(self._entries.values()):
            for entry in list(entries):
                if server_id in (None, entry.target.server_id):
                    entry.close.set()
                    if entry.task:
                        if not entry.ready.done():
                            entry.task.cancel()
                        tasks.append(entry.task)
        if tasks:
            await asyncio.wait(tasks, timeout=5)

    # -- onboarding ----------------------------------------------------------

    async def scan_host_keys(self, vpn: VpnRef | None, host: str, port: int) -> list[Json]:
        """Fetch host keys without authenticating, for an administrator to confirm."""
        async with contextlib.AsyncExitStack() as stack:
            if vpn:
                await stack.enter_async_context(self._tunnels.lease(vpn))
            found: dict[str, Json] = {}
            for algorithms in HOST_KEY_ALGORITHMS:
                sock = await self._tunnels.open_tcp(vpn, host, port)
                try:
                    async with asyncio.timeout(15):
                        key = await asyncssh.get_server_host_key(
                            host, port, sock=sock, server_host_key_algs=list(algorithms), config=None
                        )
                except asyncssh.KeyExchangeFailed:
                    continue
                except (OSError, asyncssh.Error, TimeoutError):
                    if found:
                        continue
                    raise GateError(
                        "ssh_failed", f"Port {port} answered, but not like an SSH server.", 502
                    ) from None
                if key is not None:
                    item = fingerprint(key.export_public_key().decode())
                    found[item["fingerprint"]] = item
        if not found:
            raise GateError("ssh_negotiation_failed", "The server offers no supported host key.", 502)
        return list(found.values())

    async def test(self, target: Target) -> Json:
        """Connect with a fresh connection and report what was reached."""
        started = time.monotonic()
        async with contextlib.AsyncExitStack() as stack:
            if target.vpn:
                await stack.enter_async_context(self._tunnels.lease(target.vpn))
            connection = await self._connect(target)
            stack.push_async_callback(_close, connection)
            connected = time.monotonic()
            version = str(connection.get_extra_info("server_version", ""))
            platform = "windows" if "for_Windows" in version else "unknown"
            with contextlib.suppress(asyncssh.Error, OSError, TimeoutError):
                async with asyncio.timeout(10):
                    name = b"" if platform == "windows" else (await run_limited(connection, "uname -s"))[0]
                    platform = {b"Linux": "linux", b"Darwin": "macos"}.get(name.strip(), platform)
            return {
                "ok": True,
                "latency_ms": round((connected - started) * 1000),
                "server_version": version[:120],
                "platform": platform,
            }


async def run_limited(
    connection: asyncssh.SSHClientConnection, command: str, data: bytes = b"", limit: int = 4096
) -> tuple[bytes, bytes]:
    """Run a command of the gateway itself and return its output.

    The server may be hostile and answer without end, so size and time are limited.
    Without an exit status the connection broke, and the output proves nothing.
    """

    async def take(reader: asyncssh.SSHReader[bytes]) -> bytes:
        found = bytearray()
        while part := await reader.read(65536):
            found += part
            if len(found) > limit:
                raise OSError("oversized reply")
        return bytes(found)

    async with asyncio.timeout(60):
        process: asyncssh.SSHClientProcess[bytes] = await connection.create_process(command, encoding=None)
        try:
            # A command that is already over does not read its input; that is no failure.
            with contextlib.suppress(BrokenPipeError):
                if data:
                    process.stdin.write(data)
                process.stdin.write_eof()
            result = await take(process.stdout), await take(process.stderr)
            await process.wait_closed()
            if process.exit_status is None:
                raise OSError("no exit status")
            return result
        finally:
            process.close()


async def windows_shell(connection: asyncssh.SSHClientConnection) -> str:
    """What this Windows server passes command lines to: ``cmd`` or ``powershell``."""
    question = "$PSVersionTable.PSVersion.Major"
    answer = (await run_limited(connection, f"echo {question}"))[0].strip()
    if answer == question.encode():
        return "cmd"
    if answer.isdigit():
        return "powershell"
    raise GateError(
        "unsupported_shell", "The default shell of OpenSSH on this server must be cmd or PowerShell.", 409
    )


async def _close(connection: asyncssh.SSHClientConnection) -> None:
    connection.close()
    with contextlib.suppress(TimeoutError, asyncssh.Error, OSError):
        async with asyncio.timeout(3):
            await connection.wait_closed()

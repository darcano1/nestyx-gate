"""Tunnel lifecycle: on demand, reference counted, fail closed."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
import logging
import socket
import struct
import time
from collections.abc import AsyncIterator, Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import dns.exception
import dns.flags
import dns.message
import dns.name
import dns.rdatatype

from ..common.errors import GateError
from .vault import SecretProvider

log = logging.getLogger("nestyx_gate.tunnels")
Json = dict[str, Any]
Emit = Callable[[Json], None]
IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

CONNECT_TIMEOUT = 45.0
POLL_INTERVAL = 5.0
_HEADER = struct.Struct(">II")
#: Set in the task of a job that has to end. It may connect despite the kill switch,
#: because stopping work is what the kill switch is for.
ENDING: ContextVar[bool] = ContextVar("ending", default=False)


class NetdClient:
    """Talks to the privileged helper. The only way to obtain a tunnel socket."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _call(self, method: str, params: Json) -> tuple[Json, socket.socket | None]:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(40)
            try:
                connection.connect(str(self.path))
                payload = json.dumps({"m": method, "p": params}).encode()
                connection.sendall(_HEADER.pack(len(payload), 0) + payload)
                data, fds, _, _ = socket.recv_fds(connection, 65536, 1)
                passed = socket.socket(fileno=fds[0]) if fds else None
                while len(data) < _HEADER.size or len(data) < _HEADER.size + _HEADER.unpack(data[:8])[0]:
                    more = connection.recv(65536)
                    if not more:
                        raise OSError("closed")
                    data += more
            except OSError as exc:
                raise GateError(
                    "component_unavailable", "The network manager (netd) is not running.", 503
                ) from exc
        reply = json.loads(data[_HEADER.size :])
        if "e" in reply:
            error = reply["e"]
            raise GateError(error["code"], error["message"], error.get("status", 502))
        return reply["r"], passed

    async def call(self, method: str, **params: Any) -> Json:
        return (await asyncio.to_thread(self._call, method, params))[0]

    async def open_socket(self, tunnel_id: str, kind: str, family: int) -> socket.socket:
        params = {"id": tunnel_id, "type": kind, "family": family}
        _, passed = await asyncio.to_thread(self._call, "socket.open", params)
        if passed is None:
            raise GateError("tunnel_down", "The network manager returned no socket.", 502)
        passed.setblocking(False)
        return passed


@dataclass(frozen=True)
class VpnRef:
    """What control tells the executor about a VPN. No secrets."""

    id: str
    name: str
    kind: str
    secret_id: str
    idle_timeout: int = 300
    always_on: bool = False
    dns: tuple[str, ...] = ()

    @classmethod
    def from_json(cls, data: Json) -> VpnRef:
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            kind=str(data["kind"]),
            secret_id=str(data["secret_id"]),
            idle_timeout=int(data.get("idle_timeout", 300)),
            always_on=bool(data.get("always_on", False)),
            dns=tuple(data.get("dns") or ()),
        )


@dataclass
class _Tunnel:
    ref: VpnRef
    state: str = "down"
    reason: str | None = None
    leases: int = 0
    dns: tuple[str, ...] = ()
    rx: int = 0
    tx: int = 0
    last_handshake: float | None = None
    connected_at: float | None = None
    idle_since: float | None = None
    degraded_since: float | None = None
    failures: int = 0
    retry_at: float = 0
    endpoints: tuple[str, ...] = ()
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def view(self) -> Json:
        return {
            "id": self.ref.id,
            "state": self.state,
            "reason": self.reason,
            "leases": self.leases,
            "rx_bytes": self.rx,
            "tx_bytes": self.tx,
            "last_handshake": self.last_handshake,
            "connected_at": self.connected_at,
            "idle_since": self.idle_since,
        }


REASONS = {
    "no_handshake": "The VPN server did not answer. Check the endpoint, the keys and the firewall.",
    "no_response": "The VPN server did not answer. Check the address, the port and the firewall.",
    "authentication_failed": "The VPN server rejected the login.",
    "server_certificate_rejected": "The certificate of the VPN server is not trusted by the imported CA.",
    "connection_refused": "The VPN server refused the connection.",
    "cipher_mismatch": "The gateway and the VPN server have no cipher in common.",
    "key_passphrase_missing": "The client key is encrypted, but no passphrase was stored.",
    "key_passphrase_rejected": "The passphrase of the client key is wrong.",
    "endpoint_unresolved": "The name of the VPN server cannot be resolved.",
}


def kill_switch() -> GateError:
    return GateError("kill_switch_active", "The kill switch is active. All access is blocked.", 423)


def forbidden_target(address: IPAddress) -> bool:
    """Addresses that never denote a managed server."""
    mapped = getattr(address, "ipv4_mapped", None)
    if mapped is not None:
        return forbidden_target(mapped)
    return (
        address.is_loopback
        or address.is_unspecified
        or address.is_multicast
        or address.is_link_local
        or address == ipaddress.ip_address("255.255.255.255")
        or address == ipaddress.ip_address("fd00:ec2::254")
    )


class TunnelManager:
    def __init__(self, netd: NetdClient, vault: SecretProvider, emit: Emit) -> None:
        self._netd = netd
        self._vault = vault
        self._emit = emit
        self._tunnels: dict[str, _Tunnel] = {}
        self._monitor: asyncio.Task[None] | None = None
        self.frozen = True

    async def start(self) -> None:
        with contextlib.suppress(GateError):
            for stale in (await self._netd.call("tunnel.status"))["tunnels"]:
                await self._netd.call("tunnel.destroy", id=stale["id"])
        self._monitor = asyncio.create_task(self._watch())

    async def stop(self) -> None:
        if self._monitor:
            self._monitor.cancel()
        await self.close_all()

    # -- state ---------------------------------------------------------------

    def _refuse_if_frozen(self) -> None:
        if self.frozen and not ENDING.get():
            raise kill_switch()

    def _entry(self, ref: VpnRef) -> _Tunnel:
        tunnel = self._tunnels.setdefault(ref.id, _Tunnel(ref))
        tunnel.ref = ref
        return tunnel

    def _set(self, tunnel: _Tunnel, state: str, reason: str | None = None) -> None:
        changed = (tunnel.state, tunnel.reason) != (state, reason)
        tunnel.state, tunnel.reason = state, reason
        if changed:
            log.info("vpn %s is %s%s", tunnel.ref.id, state, f" ({reason})" if reason else "")
            self._emit({"type": "vpn", **tunnel.view()})

    def views(self) -> list[Json]:
        return [t.view() for t in self._tunnels.values()]

    async def sync(self, refs: list[VpnRef]) -> None:
        """Adopt the current list of VPNs; forget deleted ones."""
        known = {ref.id for ref in refs}
        for ref in refs:
            self._entry(ref)
        for vpn_id in [i for i in self._tunnels if i not in known]:
            await self._down(self._tunnels[vpn_id])
            del self._tunnels[vpn_id]

    # -- leases --------------------------------------------------------------

    @contextlib.asynccontextmanager
    async def lease(self, ref: VpnRef) -> AsyncIterator[None]:
        """Keep the tunnel up for the duration of the block."""
        tunnel = self._entry(ref)
        tunnel.leases += 1
        tunnel.idle_since = None
        try:
            await self._ensure_up(tunnel)
            yield
        finally:
            tunnel.leases -= 1
            if tunnel.leases == 0:
                tunnel.idle_since = time.time()

    async def connect(self, ref: VpnRef) -> Json:
        async with self.lease(ref):
            return self._tunnels[ref.id].view()

    async def disconnect(self, vpn_id: str, force: bool) -> None:
        tunnel = self._tunnels.get(vpn_id)
        if tunnel is None:
            return
        if tunnel.leases and not force:
            raise GateError(
                "vpn_in_use",
                f"{tunnel.leases} active connection(s) use this VPN. Stop them first or force the disconnect.",
                409,
            )
        await self._down(tunnel)

    async def close_all(self) -> None:
        await asyncio.gather(*(self._down(t) for t in list(self._tunnels.values())), return_exceptions=True)

    # -- up and down ---------------------------------------------------------

    async def _ensure_up(self, tunnel: _Tunnel) -> None:
        async with tunnel.lock:
            self._refuse_if_frozen()
            if tunnel.state == "up":
                return
            if tunnel.state != "degraded":
                await self._create(tunnel)
            deadline = time.monotonic() + CONNECT_TIMEOUT
            while tunnel.state != "up":
                if tunnel.state in ("failed", "down") or time.monotonic() > deadline:
                    reason = tunnel.reason or "no_response"
                    await self._destroy(tunnel, "failed", reason)
                    self._backoff(tunnel)
                    raise GateError(
                        "vpn_unavailable",
                        f"VPN '{tunnel.ref.name}' is down, so the server was not contacted. "
                        + REASONS.get(reason, "Open the VPN in the dashboard for diagnostics."),
                        502,
                        reason=reason,
                    )
                await asyncio.sleep(0.25)
                await self._refresh(tunnel)

    async def _create(self, tunnel: _Tunnel) -> None:
        self._set(tunnel, "connecting")
        params = dict(self._vault.open(tunnel.ref.secret_id, f"vpn_{tunnel.ref.kind}"))
        config_dns = params.pop("dns", [])
        tunnel.dns = tunnel.ref.dns or tuple(config_dns)
        try:
            await self._resolve_endpoints(tunnel, params)
            with contextlib.suppress(GateError):
                await self._netd.call("tunnel.destroy", id=tunnel.ref.id)
            await self._netd.call("tunnel.create", id=tunnel.ref.id, kind=tunnel.ref.kind, params=params)
        except GateError as exc:
            self._set(tunnel, "failed", str(exc.details.get("reason", exc.code)))
            self._backoff(tunnel)
            raise

    async def _resolve_endpoints(self, tunnel: _Tunnel, params: Json) -> None:
        """Replace endpoint names by addresses. netd accepts addresses only."""

        async def lookup(host: str) -> list[str]:
            loop = asyncio.get_running_loop()
            try:
                infos = await loop.getaddrinfo(host, None, type=socket.SOCK_DGRAM)
            except OSError:
                raise GateError(
                    "vpn_unavailable",
                    f"VPN '{tunnel.ref.name}' is down: the name of the VPN server cannot be resolved.",
                    502,
                    reason="endpoint_unresolved",
                ) from None
            return list(dict.fromkeys(str(info[4][0]) for info in infos))

        if tunnel.ref.kind == "wireguard":
            peers = []
            for peer in params["peers"]:
                host, port = peer["endpoint"]
                peers.append({**peer, "endpoint": [(await lookup(host))[0], port]})
            params["peers"] = peers
            tunnel.endpoints = tuple(p["endpoint"][0] for p in peers)
        else:
            remotes = []
            for host, port, proto in params["remotes"]:
                for address in (await lookup(host))[:4]:
                    v6 = ":" in address
                    name = (
                        ("udp6" if v6 else "udp")
                        if proto == "udp"
                        else ("tcp6-client" if v6 else "tcp-client")
                    )
                    remotes.append([address, port, name])
            params["remotes"] = remotes[:16]
            tunnel.endpoints = tuple(r[0] for r in params["remotes"])

    async def _refresh(self, tunnel: _Tunnel) -> None:
        try:
            status = await self._netd.call("tunnel.status", id=tunnel.ref.id)
        except GateError as exc:
            self._set(tunnel, "failed", exc.code)
            return
        tunnel.rx, tunnel.tx = status["rx_bytes"], status["tx_bytes"]
        tunnel.last_handshake = status["last_handshake"]
        if not tunnel.dns and status["dns"]:
            tunnel.dns = tuple(status["dns"])
        if status["state"] == "up":
            if tunnel.state != "up":
                tunnel.connected_at = tunnel.connected_at or time.time()
            tunnel.failures = 0
            tunnel.degraded_since = None
        elif status["state"] == "degraded":
            tunnel.degraded_since = tunnel.degraded_since or time.time()
        self._set(tunnel, status["state"], status["reason"])

    async def _destroy(self, tunnel: _Tunnel, state: str, reason: str | None) -> None:
        with contextlib.suppress(GateError):
            await self._netd.call("tunnel.destroy", id=tunnel.ref.id)
        tunnel.connected_at = tunnel.degraded_since = None
        self._set(tunnel, state, reason)

    async def _down(self, tunnel: _Tunnel) -> None:
        async with tunnel.lock:
            await self._destroy(tunnel, "down", None)

    @staticmethod
    def _backoff(tunnel: _Tunnel) -> None:
        tunnel.failures += 1
        tunnel.retry_at = time.monotonic() + min(300, 5 * 2 ** min(tunnel.failures, 6))

    # -- supervision ---------------------------------------------------------

    async def _watch(self) -> None:
        while True:
            await asyncio.sleep(POLL_INTERVAL)
            for tunnel in list(self._tunnels.values()):
                if not tunnel.lock.locked():
                    try:
                        await self._supervise(tunnel)
                    except GateError as exc:
                        log.debug("vpn %s: %s", tunnel.ref.id, exc.code)
                    except Exception:
                        log.exception("supervision of vpn %s failed", tunnel.ref.id)

    async def _supervise(self, tunnel: _Tunnel) -> None:
        needed = tunnel.leases > 0 or (tunnel.ref.always_on and not self.frozen)
        if tunnel.state in ("up", "degraded", "connecting"):
            await self._refresh(tunnel)
            if not needed:
                idle = time.time() - (tunnel.idle_since or time.time())
                if tunnel.idle_since is None:
                    tunnel.idle_since = time.time()
                elif idle >= (0 if self.frozen else tunnel.ref.idle_timeout) and tunnel.leases == 0:
                    log.info("vpn %s idle for %ds, closing", tunnel.ref.id, idle)
                    await self._down(tunnel)
                return
            stale = tunnel.degraded_since and time.time() - tunnel.degraded_since > 60
            if stale and tunnel.state == "degraded":
                await self._rebuild(tunnel)
        elif needed and not self.frozen and time.monotonic() >= tunnel.retry_at:
            await self._ensure_up(tunnel)

    async def _rebuild(self, tunnel: _Tunnel) -> None:
        async with tunnel.lock:
            await self._destroy(tunnel, "down", None)
        await self._ensure_up(tunnel)

    # -- sockets and names ---------------------------------------------------

    async def diagnostics(self, vpn_id: str) -> Json:
        return await self._netd.call("tunnel.diagnostics", id=vpn_id)

    async def _query(
        self, vpn_id: str, server: str, name: dns.name.Name, record: dns.rdatatype.RdataType
    ) -> list[str]:
        loop = asyncio.get_running_loop()
        family = 6 if ":" in server else 4
        query = dns.message.make_query(name, record)
        with await self._netd.open_socket(vpn_id, "udp", family) as sock:
            await loop.sock_connect(sock, (server, 53))
            await loop.sock_sendall(sock, query.to_wire())
            while True:
                try:
                    answer = dns.message.from_wire(await loop.sock_recv(sock, 4096), ignore_trailing=True)
                except dns.exception.DNSException:
                    continue
                if query.is_response(answer):
                    break
        if answer.flags & dns.flags.TC:
            with await self._netd.open_socket(vpn_id, "tcp", family) as sock:
                await loop.sock_connect(sock, (server, 53))
                wire = query.to_wire()
                await loop.sock_sendall(sock, struct.pack(">H", len(wire)) + wire)
                data = b""
                while len(data) < 2 or len(data) < 2 + struct.unpack(">H", data[:2])[0]:
                    part = await loop.sock_recv(sock, 4096)
                    if not part:
                        return []
                    data += part
                answer = dns.message.from_wire(data[2:])
        return [str(item) for rrset in answer.answer if rrset.rdtype == record for item in rrset][:8]

    async def resolve(self, ref: VpnRef, host: str) -> list[str]:
        """Resolve a name with the resolvers of this tunnel, never with the host's."""
        try:
            return [str(ipaddress.ip_address(host))]
        except ValueError:
            pass
        servers = self._tunnels[ref.id].dns
        if not servers:
            raise GateError(
                "vpn_dns_missing",
                f"VPN '{ref.name}' has no DNS server, so '{host}' cannot be resolved. "
                "Use an IP address or set a DNS server on the VPN.",
                502,
            )
        name = dns.name.from_text(host)
        for server in servers:
            for record in (dns.rdatatype.A, dns.rdatatype.AAAA):
                try:
                    async with asyncio.timeout(5):
                        found = await self._query(ref.id, server, name, record)
                except (TimeoutError, OSError, dns.exception.DNSException):
                    break
                if found:
                    return found
        raise GateError("name_not_resolved", f"'{host}' cannot be resolved through VPN '{ref.name}'.", 502)

    async def open_tcp(self, ref: VpnRef | None, host: str, port: int, wait: float = 15) -> socket.socket:
        """Connect to a managed server, inside its tunnel or directly. Never both."""
        self._refuse_if_frozen()
        loop = asyncio.get_running_loop()
        if ref is None:
            try:
                infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            except OSError:
                raise GateError("name_not_resolved", f"'{host}' cannot be resolved.", 502) from None
            addresses = list(dict.fromkeys(str(info[4][0]) for info in infos))
        else:
            addresses = await self.resolve(ref, host)
        last: OSError | None = None
        for text in addresses[:4]:
            address = ipaddress.ip_address(text.split("%")[0])
            if forbidden_target(address):
                raise GateError(
                    "target_forbidden",
                    "The server address is a loopback, link-local or multicast address and is blocked.",
                    403,
                )
            family = socket.AF_INET6 if address.version == 6 else socket.AF_INET
            if ref is None:
                sock = socket.socket(family, socket.SOCK_STREAM)
                sock.setblocking(False)
            else:
                sock = await self._netd.open_socket(ref.id, "tcp", address.version)
            try:
                async with asyncio.timeout(wait):
                    await loop.sock_connect(sock, (str(address), port))
                return sock
            except TimeoutError:
                sock.close()
                last = OSError("timeout")
            except OSError as exc:
                sock.close()
                last = exc
            except BaseException:
                sock.close()
                raise
        refused = isinstance(last, ConnectionRefusedError)
        raise GateError(
            "connection_refused" if refused else "server_unreachable",
            f"The server refused the connection on port {port}."
            if refused
            else f"The server did not answer on port {port}. Check the address, the network and the firewall.",
            502,
        )

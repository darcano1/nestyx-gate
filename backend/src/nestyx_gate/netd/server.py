"""The privileged helper's interface: five methods for exactly one local user."""

from __future__ import annotations

import contextlib
import json
import logging
import pwd
import signal
import socket
import struct
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import validate
from .egress import Egress
from .tunnels import OpenVPNTunnel, Tunnel, WireGuardTunnel, remove_stale_devices
from .validate import NetdError

log = logging.getLogger("nestyx_gate.netd")

MAX_REQUEST = 1024 * 1024
MAX_TUNNELS = 64
_HEADER = struct.Struct(">II")
Json = dict[str, Any]


class Netd:
    def __init__(self, path: Path, allowed_uid: int, openvpn_user: str) -> None:
        self.path = path
        self._allowed_uid = allowed_uid
        self._openvpn_user = openvpn_user
        self._egress = Egress(pwd.getpwnam(openvpn_user).pw_uid)
        self._tunnels: dict[str, Tunnel] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._methods: dict[str, Callable[[Json], tuple[Json, socket.socket | None]]] = {
            "tunnel.create": self._create,
            "tunnel.destroy": self._destroy,
            "tunnel.status": self._status,
            "tunnel.diagnostics": self._diagnostics,
            "socket.open": self._socket,
        }

    # -- methods -------------------------------------------------------------

    def _create(self, p: Json) -> tuple[Json, None]:
        tunnel_id = validate.tunnel_id(p.get("id"))
        kind = p.get("kind")
        spec: validate.WireGuard | validate.OpenVPN
        if kind == "wireguard":
            spec = validate.wireguard(p.get("params"))
        elif kind == "openvpn":
            spec = validate.openvpn(p.get("params"))
        else:
            raise NetdError("invalid_tunnel_parameters", "Unknown tunnel kind.")
        with self._lock:
            if tunnel_id in self._tunnels:
                raise NetdError("tunnel_exists", "The tunnel already exists.")
            if len(self._tunnels) >= MAX_TUNNELS:
                raise NetdError("too_many_tunnels", "Too many tunnels are active.")
            tunnel: Tunnel
            if isinstance(spec, validate.WireGuard):
                tunnel = WireGuardTunnel(tunnel_id, spec)
            else:
                tunnel = OpenVPNTunnel(tunnel_id, spec, self.path.parent, self._openvpn_user, self._egress)
            self._tunnels[tunnel_id] = tunnel
        log.info("tunnel %s (%s) created", tunnel_id, kind)
        return tunnel.status(), None

    def _destroy(self, p: Json) -> tuple[Json, None]:
        tunnel_id = validate.tunnel_id(p.get("id"))
        with self._lock:
            tunnel = self._tunnels.pop(tunnel_id, None)
        if tunnel:
            tunnel.close()
            log.info("tunnel %s destroyed", tunnel_id)
        return {"existed": tunnel is not None}, None

    def _get(self, p: Json) -> Tunnel:
        tunnel = self._tunnels.get(validate.tunnel_id(p.get("id")))
        if tunnel is None:
            raise NetdError("tunnel_down", "The tunnel is not active.")
        return tunnel

    def _status(self, p: Json) -> tuple[Json, None]:
        if p.get("id") is not None:
            return self._get(p).status(), None
        return {"tunnels": [t.status() for t in list(self._tunnels.values())]}, None

    def _diagnostics(self, p: Json) -> tuple[Json, None]:
        tunnel = self._get(p)
        ns = tunnel.ns
        return {
            "status": tunnel.status(),
            "device": tunnel.device,
            "addresses": json.loads(ns.run("ip", "-j", "address", "show") or "[]"),
            "routes": json.loads(ns.run("ip", "-j", "-4", "route", "show") or "[]")
            + json.loads(ns.run("ip", "-j", "-6", "route", "show") or "[]"),
            "firewall": ns.run("nft", "list", "ruleset"),
            "log": tunnel.log_tail() if isinstance(tunnel, OpenVPNTunnel) else [],
        }, None

    def _socket(self, p: Json) -> tuple[Json, socket.socket]:
        tunnel = self._get(p)
        family = {4: socket.AF_INET, 6: socket.AF_INET6}.get(p.get("family", 4))
        kind = {"tcp": socket.SOCK_STREAM, "udp": socket.SOCK_DGRAM}.get(str(p.get("type")))
        if family is None or kind is None:
            raise NetdError("invalid_tunnel_parameters", "Unknown socket type.")
        return {}, tunnel.ns.socket(family, kind)

    # -- transport -----------------------------------------------------------

    @staticmethod
    def _receive(connection: socket.socket) -> Json:
        def exactly(size: int) -> bytes:
            data = b""
            while len(data) < size:
                part = connection.recv(size - len(data))
                if not part:
                    raise ConnectionError
                data += part
            return data

        json_len, bin_len = _HEADER.unpack(exactly(_HEADER.size))
        if json_len > MAX_REQUEST or bin_len:
            raise ConnectionError
        message = json.loads(exactly(json_len))
        if not isinstance(message, dict) or not isinstance(message.get("p"), dict):
            raise ConnectionError
        return message

    def _handle(self, connection: socket.socket) -> None:
        with connection:
            passed: socket.socket | None = None
            try:
                raw = connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
                uid = struct.unpack("3i", raw)[1]
                if uid != self._allowed_uid:
                    log.warning("rejected peer uid=%d", uid)
                    return
                connection.settimeout(30)
                message = self._receive(connection)
                method = self._methods.get(str(message.get("m")))
                reply: Json
                if method is None:
                    reply = {"e": {"code": "ipc_unknown_method", "message": "Unknown method.", "status": 400}}
                else:
                    try:
                        result, passed = method(message["p"])
                        reply = {"r": result}
                    except NetdError as exc:
                        reply = {"e": {"code": exc.code, "message": exc.message, "status": 502}}
                    except Exception:
                        log.exception("unhandled error")
                        reply = {
                            "e": {
                                "code": "internal_error",
                                "message": "Internal error in netd.",
                                "status": 500,
                            }
                        }
                payload = json.dumps(reply).encode()
                data = _HEADER.pack(len(payload), 0) + payload
                if passed is not None:
                    sent = socket.send_fds(connection, [data], [passed.fileno()])
                    data = data[sent:]
                connection.sendall(data)
            except (OSError, ValueError, ConnectionError):
                pass
            finally:
                if passed is not None:
                    passed.close()

    def serve(self) -> None:
        remove_stale_devices()
        self._egress.remove()
        self.path.unlink(missing_ok=True)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(str(self.path))
            # Access is decided by SO_PEERCRED, see _handle.
            self.path.chmod(0o666)
            listener.listen(64)
            listener.settimeout(1)
            log.info("netd ready")
            while not self._stop.is_set():
                with contextlib.suppress(TimeoutError):
                    connection, _ = listener.accept()
                    threading.Thread(target=self._handle, args=(connection,), daemon=True).start()
        self.path.unlink(missing_ok=True)
        for tunnel in list(self._tunnels.values()):
            with contextlib.suppress(Exception):
                tunnel.close()
        self._egress.remove()

    def stop(self, *_: object) -> None:
        self._stop.set()


def main(path: Path, allowed_uid: int, openvpn_user: str) -> None:
    daemon = Netd(path, allowed_uid, openvpn_user)
    signal.signal(signal.SIGTERM, daemon.stop)
    signal.signal(signal.SIGINT, daemon.stop)
    daemon.serve()

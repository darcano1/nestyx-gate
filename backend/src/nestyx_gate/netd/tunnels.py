"""WireGuard and OpenVPN tunnels, each confined to its own namespace."""

from __future__ import annotations

import collections
import contextlib
import hashlib
import ipaddress
import logging
import pwd
import re
import select
import socket
import struct
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from . import validate
from .egress import Egress
from .netns import Namespace, run
from .validate import NetdError

log = logging.getLogger("nestyx_gate.netd")

PREFIX = "ngt"
#: Longest management message accepted from openvpn.
MAX_LINE = 64 * 1024
Json = dict[str, Any]


def device_name(tunnel: str) -> str:
    return PREFIX + hashlib.sha256(tunnel.encode()).hexdigest()[:11]


def _add_routes(ns: Namespace, device: str, networks: list[str]) -> None:
    for network in networks:
        ns.run("ip", "-6" if ":" in network else "-4", "route", "replace", network, "dev", device)


def _add_address(ns: Namespace, device: str, address: str) -> None:
    extra = ["nodad"] if ":" in address else []
    ns.run("ip", "address", "replace", address, "dev", device, *extra)


class WireGuardTunnel:
    kind = "wireguard"

    def __init__(self, tunnel: str, params: validate.WireGuard) -> None:
        self.id = tunnel
        self.device = device_name(tunnel)
        self.started = time.time()
        self.ns = Namespace()
        try:
            self._setup(params)
        except BaseException:
            self.close()
            raise

    def _setup(self, params: validate.WireGuard) -> None:
        run(["ip", "link", "add", "dev", self.device, "type", "wireguard"])
        # The encrypted UDP socket stays in the namespace the interface was
        # created in; everything else happens in the tunnel namespace.
        try:
            self.ns.adopt(self.device)
        except BaseException:
            run(["ip", "link", "del", "dev", self.device], check=False)
            raise
        lines = ["[Interface]", f"PrivateKey = {params.private_key}"]
        for peer in params.peers:
            host, port = peer.endpoint
            lines += ["[Peer]", f"PublicKey = {peer.public_key}"]
            if peer.preshared_key:
                lines.append(f"PresharedKey = {peer.preshared_key}")
            lines += [
                f"Endpoint = {f'[{host}]' if ':' in host else host}:{port}",
                f"AllowedIPs = {', '.join(peer.allowed_ips)}",
                f"PersistentKeepalive = {peer.keepalive}",
            ]
        self.ns.run("wg", "setconf", self.device, "/dev/stdin", stdin="\n".join(lines) + "\n")
        self.ns.firewall(self.device)
        for address in params.addresses:
            _add_address(self.ns, self.device, address)
        self.ns.run("ip", "link", "set", "dev", self.device, "mtu", str(params.mtu), "up")
        _add_routes(self.ns, self.device, [n for p in params.peers for n in p.allowed_ips])

    def status(self) -> Json:
        def table(what: str) -> list[list[str]]:
            output = self.ns.run("wg", "show", self.device, what)
            return [line.split("\t") for line in output.splitlines()]

        handshake = max((int(row[1]) for row in table("latest-handshakes")), default=0)
        transfer = table("transfer")
        fresh = handshake > 0 and time.time() - handshake < 185
        return {
            "id": self.id,
            "kind": self.kind,
            "state": "up" if fresh else "connecting" if handshake == 0 else "degraded",
            "reason": None if fresh else "no_handshake",
            "last_handshake": handshake or None,
            "rx_bytes": sum(int(row[1]) for row in transfer),
            "tx_bytes": sum(int(row[2]) for row in transfer),
            "started_at": self.started,
            "dns": [],
        }

    def close(self) -> None:
        self.ns.run("ip", "link", "del", "dev", self.device, check=False)
        self.ns.close()


_PUSHED_DNS = re.compile(r"dhcp-option DNS6? ([0-9a-fA-F:.]{2,45})(?=[,'])")
_PUSHED_MTU = re.compile(r"tun-mtu (\d{3,4})(?=[,'])")
# Log fragments that explain a failure, mapped to stable reasons.
_REASONS = (
    ("AUTH_FAILED", "authentication_failed"),
    ("VERIFY ERROR", "server_certificate_rejected"),
    ("VERIFY EKU ERROR", "server_certificate_rejected"),
    ("VERIFY X509NAME ERROR", "server_certificate_rejected"),
    ("certificate verify failed", "server_certificate_rejected"),
    ("TLS key negotiation failed", "no_response"),
    ("Connection refused", "connection_refused"),
    ("failed to negotiate cipher", "cipher_mismatch"),
    ("private key password verification failed", "key_passphrase_rejected"),
    ("Authenticate/Decrypt packet error", "packet_authentication_failed"),
)


class OpenVPNTunnel:
    """Runs openvpn without privileges and hands its device to the namespace."""

    kind = "openvpn"

    def __init__(
        self, tunnel: str, params: validate.OpenVPN, run_dir: Path, user: str, egress: Egress
    ) -> None:
        self.id = tunnel
        self.device = device_name(tunnel)
        self.started = time.time()
        self._params = params
        self._account = pwd.getpwnam(user)
        self._socket_path = run_dir / f"{self.device}.sock"
        self._state = "connecting"
        self._reason: str | None = None
        self._addresses: list[str] = []
        self._dns: list[str] = []
        self._mtu = params.mtu
        self._rx = self._tx = 0
        self._connected_at: float | None = None
        self._log: collections.deque[str] = collections.deque(maxlen=40)
        self._adopted = False
        self._closing = False
        self._lock = threading.Lock()
        self._process: subprocess.Popen[bytes] | None = None
        self._egress = egress
        self._gid: int | None = None
        self.ns = Namespace()
        try:
            self._start()
        except BaseException:
            self.close()
            raise

    def _config(self) -> str:
        p = self._params
        lines = [
            "client",
            f"dev {self.device}",
            "dev-type tun",
            "disable-dco",
            "ifconfig-noexec",
            "route-noexec",
            "script-security 0",
            "persist-tun",
            "persist-key",
            "nobind",
            "allow-compression no",
            "connect-retry 2 30",
            "connect-timeout 15",
            "verb 3",
            f"management {self._socket_path} unix",
            "management-client",
            "management-hold",
            "management-query-passwords",
            "auth-retry none",
        ]
        if p.username is not None:
            lines += ["auth-user-pass", "auth-nocache"]
        lines += [f"remote {host} {port} {proto}" for host, port, proto in p.remotes]
        lines += [name if value is None else f"{name} {value}" for name, value in p.options]
        if p.verify_x509_name:
            lines.append(f'verify-x509-name "{p.verify_x509_name[0]}" {p.verify_x509_name[1]}')
        for name, body in p.blocks:
            lines += [f"<{name}>", body, f"</{name}>"]
        return "\n".join(lines) + "\n"

    def _start(self) -> None:
        # The group id is unique to this tunnel; the firewall ties it to these servers.
        uid, gid = self._account.pw_uid, self._egress.admit(self._params.remotes)
        self._gid = gid
        # Persistent device owned by the unprivileged user: openvpn can attach to
        # it without any capability.
        run(["ip", "tuntap", "add", "dev", self.device, "mode", "tun", "user", str(uid), "group", str(gid)])
        self._socket_path.unlink(missing_ok=True)
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            listener.bind(str(self._socket_path))
            self._socket_path.chmod(0o666)
            listener.listen(4)
            try:
                self._process = subprocess.Popen(
                    ["openvpn", "--config", "stdin"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"},
                    user=uid,
                    group=gid,
                    extra_groups=[],
                    cwd="/",
                )
            except FileNotFoundError:
                raise NetdError("tool_missing", "'openvpn' is not installed on the gateway.") from None
            assert self._process.stdin
            with contextlib.suppress(BrokenPipeError):
                self._process.stdin.write(self._config().encode())
                self._process.stdin.close()
            control = self._accept(listener, self._process.pid)
        finally:
            listener.close()
            self._socket_path.unlink(missing_ok=True)
        threading.Thread(target=self._supervise, args=(control,), daemon=True).start()

    @staticmethod
    def _accept(listener: socket.socket, pid: int) -> socket.socket:
        """Wait for exactly the process we started: all tunnels share one user."""
        deadline = time.monotonic() + 10
        while (left := deadline - time.monotonic()) > 0:
            listener.settimeout(left)
            try:
                control, _ = listener.accept()
            except TimeoutError:
                break
            raw = control.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
            if struct.unpack("3i", raw)[0] == pid:
                control.settimeout(None)
                return control
            log.warning("rejected an unexpected process on a management socket")
            control.close()
        raise NetdError("vpn_configuration_rejected", "OpenVPN did not accept the generated configuration.")

    def _supervise(self, control: socket.socket) -> None:
        buffer = b""
        try:
            with control:
                control.sendall(b"state on\nlog on\nbytecount 5\nhold release\n")
                while True:
                    ready, _, _ = select.select([control], [], [], 30)
                    if not ready:
                        continue
                    data = control.recv(65536)
                    if not data:
                        break
                    buffer += data
                    *lines, buffer = buffer.split(b"\n")
                    if len(buffer) > MAX_LINE:
                        raise NetdError("network_setup_failed", "OpenVPN sent an oversized message.")
                    for line in lines:
                        self._event(control, line.decode("utf-8", "replace").strip())
        except (OSError, NetdError) as exc:
            log.error("openvpn supervision of %s ended: %s", self.id, type(exc).__name__)
            self._reason = self._reason or "network_setup_failed"
        if self._process:
            with contextlib.suppress(subprocess.TimeoutExpired):
                self._process.wait(5)
        if not self._closing:
            self._state = "failed"
            self._reason = self._reason or "process_exited"

    @staticmethod
    def _quote(value: str) -> str:
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'

    def _event(self, control: socket.socket, line: str) -> None:
        kind, _, body = line.partition(":")
        if kind == ">HOLD":
            control.sendall(b"hold release\n")
        elif kind == ">BYTECOUNT":
            rx, _, tx = body.partition(",")
            if rx.isdigit() and tx.isdigit():
                self._rx, self._tx = int(rx), int(tx)
        elif kind == ">PASSWORD":
            self._credentials(control, body)
        elif kind == ">LOG":
            message = body.split(",", 2)[-1]
            self._log.append(message[:300])
            for fragment, reason in _REASONS:
                if fragment in message:
                    self._reason = reason
            if "PUSH_REPLY" in message:
                self._dns = [a for a in _PUSHED_DNS.findall(message) if _is_address(a)][:4]
                mtu = _PUSHED_MTU.search(message)
                if mtu and 576 <= int(mtu[1]) <= 1500:
                    self._mtu = int(mtu[1])
        elif kind == ">STATE":
            fields = body.split(",")
            if len(fields) > 3 and fields[1] == "CONNECTED" and fields[2] == "SUCCESS":
                self._up([a for a in (fields[3], fields[8] if len(fields) > 8 else "") if _is_address(a)])
            elif len(fields) > 1 and fields[1] in ("RECONNECTING", "EXITING", "TCP_CONNECT", "WAIT"):
                self._state = "connecting" if self._connected_at is None else "degraded"

    def _credentials(self, control: socket.socket, body: str) -> None:
        p = self._params
        if body.startswith("Verification Failed"):
            self._reason = "authentication_failed"
        elif body.startswith("Need 'Private Key'"):
            if p.key_passphrase is None:
                self._reason = "key_passphrase_missing"
                control.sendall(b"signal SIGTERM\n")
                return
            control.sendall(f'password "Private Key" {self._quote(p.key_passphrase)}\n'.encode())
        elif body.startswith("Need 'Auth'") and p.username is not None and p.password is not None:
            control.sendall(
                f'username "Auth" {self._quote(p.username)}\npassword "Auth" {self._quote(p.password)}\n'.encode()
            )
        elif body.startswith("Need"):
            self._reason = "credentials_missing"
            control.sendall(b"signal SIGTERM\n")

    def _up(self, addresses: list[str]) -> None:
        with self._lock:
            if self._closing or not addresses:
                return
            if not self._adopted:
                self.ns.adopt(self.device)
                self._adopted = True
                self.ns.firewall(self.device)
            if addresses != self._addresses:
                self.ns.run("ip", "address", "flush", "dev", self.device)
                for address in addresses:
                    _add_address(self.ns, self.device, f"{address}/{128 if ':' in address else 32}")
                self.ns.run("ip", "link", "set", "dev", self.device, "mtu", str(self._mtu), "up")
                _add_routes(self.ns, self.device, ["::/0" if ":" in a else "0.0.0.0/0" for a in addresses])
                self._addresses = addresses
            self._state, self._reason, self._connected_at = "up", None, time.time()

    def status(self) -> Json:
        return {
            "id": self.id,
            "kind": self.kind,
            "state": self._state,
            "reason": None if self._state == "up" else self._reason,
            "last_handshake": self._connected_at,
            "rx_bytes": self._rx,
            "tx_bytes": self._tx,
            "started_at": self.started,
            "dns": list(self._dns),
        }

    def log_tail(self) -> list[str]:
        return list(self._log)

    def close(self) -> None:
        self._closing = True
        if self._process and self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(5)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait(5)
        with self._lock:
            self.ns.run("ip", "link", "del", "dev", self.device, check=False)
            if not self._adopted:
                run(["ip", "link", "del", "dev", self.device], check=False)
            self.ns.close()
            if self._gid is not None:
                self._egress.release(self._gid)
                self._gid = None


def _is_address(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


Tunnel = WireGuardTunnel | OpenVPNTunnel


def remove_stale_devices() -> None:
    """Remove devices left in the host namespace by a crash mid-setup."""
    for line in run(["ip", "-o", "link", "show"]).splitlines():
        name = line.split(":", 2)[1].strip().split("@")[0]
        if re.fullmatch(PREFIX + r"[0-9a-f]{11}", name):
            run(["ip", "link", "del", "dev", name], check=False)

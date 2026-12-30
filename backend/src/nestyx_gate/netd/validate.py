"""Strict validation of tunnel parameters.

The executor has already validated the same data. netd is privileged, so it
trusts nothing: every value is parsed into a canonical form here, and only the
canonical form is used to generate commands and configuration.
"""

from __future__ import annotations

import base64
import binascii
import ipaddress
import re
from dataclasses import dataclass
from typing import Any


class NetdError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _bad(what: str) -> NetdError:
    return NetdError("invalid_tunnel_parameters", f"Invalid tunnel parameter: {what}.")


def _list(value: Any, what: str, maximum: int, minimum: int = 0) -> list[Any]:
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        raise _bad(what)
    return value


def _int(value: Any, what: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise _bad(what)
    return value


def _match(value: Any, pattern: str, what: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise _bad(what)
    return value


def tunnel_id(value: Any) -> str:
    return _match(value, r"[a-z]{2,8}_[0-9a-f]{8,32}", "id")


def _address(value: Any, what: str) -> str:
    try:
        address = ipaddress.ip_address(value if isinstance(value, str) else "")
    except ValueError:
        raise _bad(what) from None
    if address.is_unspecified or address.is_loopback or address.is_multicast or address.is_link_local:
        raise _bad(what)
    if isinstance(address, ipaddress.IPv6Address) and (address.scope_id or address.ipv4_mapped):
        raise _bad(what)
    return str(address)


def _interface(value: Any) -> str:
    try:
        return str(ipaddress.ip_interface(value if isinstance(value, str) else ""))
    except ValueError:
        raise _bad("address") from None


def _network(value: Any) -> str:
    try:
        return str(ipaddress.ip_network(value if isinstance(value, str) else "", strict=False))
    except ValueError:
        raise _bad("allowed_ips") from None


def _wg_key(value: Any, what: str) -> str:
    try:
        raw = base64.b64decode(value if isinstance(value, str) else "", validate=True)
    except (binascii.Error, ValueError):
        raise _bad(what) from None
    if len(raw) != 32:
        raise _bad(what)
    return base64.b64encode(raw).decode()


@dataclass(frozen=True, repr=False)
class WireGuardPeer:
    public_key: str
    preshared_key: str | None
    endpoint: tuple[str, int]
    allowed_ips: tuple[str, ...]
    keepalive: int


@dataclass(frozen=True, repr=False)
class WireGuard:
    private_key: str
    addresses: tuple[str, ...]
    mtu: int
    peers: tuple[WireGuardPeer, ...]


def wireguard(params: Any) -> WireGuard:
    if not isinstance(params, dict):
        raise _bad("params")
    peers = []
    for item in _list(params.get("peers"), "peers", 32, 1):
        if not isinstance(item, dict):
            raise _bad("peer")
        endpoint = _list(item.get("endpoint"), "endpoint", 2, 2)
        psk = item.get("preshared_key")
        peers.append(
            WireGuardPeer(
                public_key=_wg_key(item.get("public_key"), "public_key"),
                preshared_key=None if psk is None else _wg_key(psk, "preshared_key"),
                endpoint=(_address(endpoint[0], "endpoint"), _int(endpoint[1], "endpoint port", 1, 65535)),
                allowed_ips=tuple(_network(n) for n in _list(item.get("allowed_ips"), "allowed_ips", 256, 1)),
                keepalive=_int(item.get("keepalive", 25), "keepalive", 0, 65535),
            )
        )
    return WireGuard(
        private_key=_wg_key(params.get("private_key"), "private_key"),
        addresses=tuple(_interface(a) for a in _list(params.get("addresses"), "addresses", 16, 1)),
        mtu=_int(params.get("mtu", 1420), "mtu", 576, 9000),
        peers=tuple(peers),
    )


_CIPHER = r"[A-Z0-9][A-Z0-9-]{2,31}"
_PEM_BODY = r"[A-Za-z0-9+/=\r\n -]+"
_BLOCKS = {
    "ca": rf"(?:-----BEGIN CERTIFICATE-----{_PEM_BODY}-----END CERTIFICATE-----\s*)+",
    "cert": rf"(?:-----BEGIN CERTIFICATE-----{_PEM_BODY}-----END CERTIFICATE-----\s*)+",
    "key": r"-----BEGIN (?:RSA |EC |ENCRYPTED )?PRIVATE KEY-----[A-Za-z0-9+/=\r\n:, -]+"
    r"-----END (?:RSA |EC |ENCRYPTED )?PRIVATE KEY-----\s*",
    "tls-auth": r"-----BEGIN OpenVPN Static key V1-----[0-9a-fA-F\s]+-----END OpenVPN Static key V1-----\s*",
    "tls-crypt": r"-----BEGIN OpenVPN Static key V1-----[0-9a-fA-F\s]+-----END OpenVPN Static key V1-----\s*",
    "tls-crypt-v2": r"-----BEGIN OpenVPN tls-crypt-v2 client key-----[A-Za-z0-9+/=\s]+"
    r"-----END OpenVPN tls-crypt-v2 client key-----\s*",
}
# option -> validator for its single argument; None means a flag without argument
_OPTIONS: dict[str, str | None] = {
    "cipher": _CIPHER,
    "data-ciphers": rf"{_CIPHER}(?::{_CIPHER}){{0,9}}",
    "data-ciphers-fallback": _CIPHER,
    "auth": r"[A-Za-z0-9][A-Za-z0-9-]{1,31}",
    "tls-version-min": r"1\.[23]",
    "tls-cipher": r"[A-Za-z0-9:+!@=_-]{1,1024}",
    "tls-ciphersuites": r"[A-Za-z0-9:_-]{1,512}",
    "tls-groups": r"[A-Za-z0-9:_-]{1,256}",
    "remote-cert-tls": r"server",
    "key-direction": r"[01]",
    "reneg-sec": r"\d{1,6}",
    "tun-mtu": r"\d{3,4}",
    "mssfix": r"\d{1,4}",
    "fragment": r"\d{3,4}",
    "ping": r"\d{1,4}",
    "ping-restart": r"\d{1,5}",
    "explicit-exit-notify": r"[1-5]",
    "remote-random": None,
    "float": None,
}


@dataclass(frozen=True, repr=False)
class OpenVPN:
    remotes: tuple[tuple[str, int, str], ...]
    options: tuple[tuple[str, str | None], ...]
    verify_x509_name: tuple[str, str] | None
    blocks: tuple[tuple[str, str], ...]
    username: str | None
    password: str | None
    key_passphrase: str | None
    mtu: int


def _secret_line(value: Any, what: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not 0 < len(value) <= 1024 or re.search(r"[\x00-\x1f\x7f]", value):
        raise _bad(what)
    return value


def openvpn(params: Any) -> OpenVPN:
    if not isinstance(params, dict):
        raise _bad("params")
    remotes = []
    for item in _list(params.get("remotes"), "remotes", 16, 1):
        host, port, proto = _list(item, "remote", 3, 3)
        remotes.append(
            (
                _address(host, "remote"),
                _int(port, "remote port", 1, 65535),
                _match(proto, r"udp|tcp-client|udp6|tcp6-client", "remote protocol"),
            )
        )
    options: list[tuple[str, str | None]] = []
    raw_options = params.get("options", {})
    if not isinstance(raw_options, dict):
        raise _bad("options")
    for name, value in raw_options.items():
        if name not in _OPTIONS:
            raise _bad("option name")
        pattern = _OPTIONS[name]
        if pattern is None:
            if value is not True:
                raise _bad(name)
            options.append((name, None))
        else:
            options.append((name, _match(value, pattern, name)))
    blocks = []
    raw_blocks = params.get("blocks", {})
    if not isinstance(raw_blocks, dict) or "ca" not in raw_blocks:
        raise _bad("blocks")
    for name, value in raw_blocks.items():
        if name not in _BLOCKS or not isinstance(value, str) or len(value) > 256 * 1024:
            raise _bad("block")
        blocks.append((name, _match(value, _BLOCKS[name], name).replace("\r", "").strip()))
    x509 = params.get("verify_x509_name")
    verify = None
    if x509 is not None:
        name, kind = _list(x509, "verify-x509-name", 2, 2)
        verify = (
            _match(name, r"[A-Za-z0-9 _.,:=@/*-]{1,256}", "verify-x509-name"),
            _match(kind, r"name|name-prefix|subject", "verify-x509-name type"),
        )
    if "remote-cert-tls" not in dict(options) and (verify is None or verify[1] == "name-prefix"):
        # Otherwise any client certificate of the same CA could pose as the server.
        raise _bad("no check of the server certificate")
    username = _secret_line(params.get("username"), "username")
    password = _secret_line(params.get("password"), "password")
    if (username is None) != (password is None):
        raise _bad("username and password must be given together")
    return OpenVPN(
        remotes=tuple(remotes),
        options=tuple(options),
        verify_x509_name=verify,
        blocks=tuple(blocks),
        username=username,
        password=password,
        key_passphrase=_secret_line(params.get("key_passphrase"), "key passphrase"),
        mtu=int(dict(options).get("tun-mtu") or 1500),
    )

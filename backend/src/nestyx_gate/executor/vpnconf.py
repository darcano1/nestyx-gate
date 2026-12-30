"""Import of WireGuard and OpenVPN client files.

An uploaded file is hostile until proven otherwise. It is parsed into a typed
structure and discarded; what later runs is generated from that structure. Any
directive this module does not know is an error, so new OpenVPN features cannot
slip through unnoticed.
"""

from __future__ import annotations

import base64
import binascii
import ipaddress
import re
from dataclasses import dataclass, field
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

Json = dict[str, Any]

MAX_SIZE = 512 * 1024
_HOST = re.compile(
    r"(?=.{1,253}$)[A-Za-z0-9_](?:[A-Za-z0-9_-]{0,62})(?:\.[A-Za-z0-9_](?:[A-Za-z0-9_-]{0,62}))*\.?"
)


@dataclass
class Parsed:
    kind: str
    params: Json = field(default_factory=dict)  # contains secrets
    public: Json = field(default_factory=dict)
    findings: list[Json] = field(default_factory=list)

    def add(self, level: str, code: str, message: str, line: int | None = None) -> None:
        self.findings.append({"level": level, "code": code, "message": message, "line": line})

    @property
    def ok(self) -> bool:
        return not any(f["level"] == "error" for f in self.findings)


def _valid_host(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return bool(_HOST.fullmatch(value))
    return True


def _port(value: str) -> int | None:
    return int(value) if value.isdigit() and 1 <= int(value) <= 65535 else None


def _split_endpoint(value: str) -> tuple[str, int] | None:
    match = re.fullmatch(r"(?:\[([0-9A-Fa-f:.]+)\]|([^\[\]:\s]+)):(\d{1,5})", value)
    if not match:
        return None
    host, port = match[1] or match[2], _port(match[3])
    return (host, port) if port and _valid_host(host) else None


def _wg_key(value: str) -> str | None:
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        return None
    return base64.b64encode(raw).decode() if len(raw) == 32 else None


# -- WireGuard ---------------------------------------------------------------

_WG_HOOKS = {"preup", "postup", "predown", "postdown"}
_WG_IGNORED = {"listenport", "table", "fwmark", "saveconfig"}


def parse_wireguard(text: str) -> Parsed:
    result = Parsed("wireguard")
    if len(text) > MAX_SIZE:
        result.add("error", "too_large", "The file is too large.")
        return result
    interface: Json = {"addresses": [], "dns": [], "mtu": 1420, "private_key": None}
    peers: list[Json] = []
    section: str | None = None
    seen_interface = False
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("["):
            section = line.lower()
            if section == "[interface]" and not seen_interface:
                seen_interface = True
            elif section == "[peer]":
                peers.append({"allowed_ips": [], "keepalive": 25, "line": number})
            else:
                result.add("error", "unknown_section", f"Unexpected section {line[:40]!r}.", number)
                section = None
            continue
        key, separator, value = (part.strip() for part in line.partition("="))
        name = key.lower()
        if not separator or section is None:
            result.add("error", "syntax", "Expected 'Key = Value' inside a section.", number)
        elif section == "[interface]":
            _wg_interface(result, interface, name, key, value, number)
        else:
            _wg_peer(result, peers[-1], name, key, value, number)
    if not interface["private_key"]:
        result.add("error", "missing_private_key", "The [Interface] section has no PrivateKey.")
    if not interface["addresses"]:
        result.add("error", "missing_address", "The [Interface] section has no Address.")
    if not peers:
        result.add("error", "missing_peer", "The file has no [Peer] section.")
    for peer in peers:
        line_number = peer.pop("line")
        if "public_key" not in peer:
            result.add("error", "missing_public_key", "A peer has no PublicKey.", line_number)
        if "endpoint" not in peer:
            result.add(
                "error",
                "missing_endpoint",
                "A peer has no Endpoint. The gateway acts as a client and must be able to dial out.",
                line_number,
            )
        if not peer["allowed_ips"]:
            result.add("error", "missing_allowed_ips", "A peer has no AllowedIPs.", line_number)
    if not result.ok:
        return result
    private = X25519PrivateKey.from_private_bytes(base64.b64decode(interface["private_key"]))
    public_key = base64.b64encode(private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()
    result.params = {
        "private_key": interface["private_key"],
        "addresses": interface["addresses"],
        "mtu": interface["mtu"],
        "dns": interface["dns"],
        "peers": peers,
    }
    result.public = {
        "endpoints": [f"{p['endpoint'][0]}:{p['endpoint'][1]}" for p in peers],
        "addresses": interface["addresses"],
        "networks": sorted({n for p in peers for n in p["allowed_ips"]}),
        "dns": interface["dns"],
        "mtu": interface["mtu"],
        "public_key": public_key,
        "peers": [
            {
                "public_key": p["public_key"],
                "preshared_key": "preshared_key" in p,
                "keepalive": p["keepalive"],
            }
            for p in peers
        ],
    }
    return result


def _wg_interface(result: Parsed, target: Json, name: str, key: str, value: str, line: int) -> None:
    if name in _WG_HOOKS:
        result.add(
            "error",
            "code_execution",
            f"{key} runs a command on the gateway and is not allowed. Remove the line and import again.",
            line,
        )
    elif name in _WG_IGNORED:
        result.add("info", "ignored", f"{key} is not needed: the gateway isolates routing by itself.", line)
    elif name == "privatekey":
        target["private_key"] = _wg_key(value)
        if not target["private_key"]:
            result.add("error", "invalid_key", "PrivateKey is not a valid WireGuard key.", line)
    elif name == "address":
        for item in filter(None, (v.strip() for v in value.split(","))):
            try:
                target["addresses"].append(str(ipaddress.ip_interface(item)))
            except ValueError:
                result.add("error", "invalid_address", "Address is not a valid IP address.", line)
    elif name == "dns":
        for item in filter(None, (v.strip() for v in value.split(","))):
            try:
                target["dns"].append(str(ipaddress.ip_address(item)))
            except ValueError:
                result.add("info", "ignored", "DNS search domains are ignored; use full host names.", line)
    elif name == "mtu":
        if value.isdigit() and 576 <= int(value) <= 9000:
            target["mtu"] = int(value)
        else:
            result.add("error", "invalid_mtu", "MTU must be between 576 and 9000.", line)
    else:
        result.add("error", "unknown_directive", f"Unknown directive {key[:40]!r} in [Interface].", line)


def _wg_peer(result: Parsed, peer: Json, name: str, key: str, value: str, line: int) -> None:
    if name in ("publickey", "presharedkey"):
        parsed = _wg_key(value)
        if parsed:
            peer["public_key" if name == "publickey" else "preshared_key"] = parsed
        else:
            result.add("error", "invalid_key", f"{key} is not a valid WireGuard key.", line)
    elif name == "endpoint":
        endpoint = _split_endpoint(value)
        if endpoint:
            peer["endpoint"] = list(endpoint)
        else:
            result.add("error", "invalid_endpoint", "Endpoint must be host:port.", line)
    elif name == "allowedips":
        for item in filter(None, (v.strip() for v in value.split(","))):
            try:
                peer["allowed_ips"].append(str(ipaddress.ip_network(item, strict=False)))
            except ValueError:
                result.add("error", "invalid_network", "AllowedIPs contains an invalid network.", line)
    elif name == "persistentkeepalive":
        if value.lower() == "off":
            peer["keepalive"] = 25
        elif value.isdigit() and int(value) <= 65535:
            # The gateway needs keepalives to tell a healthy tunnel from a dead one.
            peer["keepalive"] = int(value) or 25
        else:
            result.add("error", "invalid_keepalive", "PersistentKeepalive must be 0-65535.", line)
    else:
        result.add("error", "unknown_directive", f"Unknown directive {key[:40]!r} in [Peer].", line)


# -- OpenVPN -----------------------------------------------------------------

_CIPHER = r"[A-Za-z0-9][A-Za-z0-9-]{2,31}"
_CIPHER_LIST = rf"{_CIPHER}(?::{_CIPHER}){{0,9}}"
# directive -> pattern of its single argument, passed on in canonical form
_OVPN_VALUES = {
    "cipher": _CIPHER,
    "data-ciphers": _CIPHER_LIST,
    "ncp-ciphers": _CIPHER_LIST,
    "data-ciphers-fallback": _CIPHER,
    "auth": r"[A-Za-z0-9][A-Za-z0-9-]{1,31}",
    "tls-version-min": r"1\.[0-3]",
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
    "explicit-exit-notify": r"[1-5]?",
}
_OVPN_FLAGS = {"remote-random", "float"}
_OVPN_BLOCKS = {"ca", "cert", "key", "tls-auth", "tls-crypt", "tls-crypt-v2"}
# Would run code, load code, open local files or change the host.
_OVPN_FORBIDDEN = {
    "up", "down", "up-restart", "down-pre", "route-up", "route-pre-down", "ipchange", "tls-verify",
    "auth-user-pass-verify", "client-connect", "client-disconnect", "learn-address", "plugin", "config",
    "cd", "chroot", "daemon", "log", "log-append", "status", "writepid", "syslog", "iproute", "engine",
    "providers", "pkcs11-providers", "pkcs11-id", "cryptoapicert", "askpass", "dev-node", "management",
    "management-client", "management-hold", "management-query-passwords", "management-external-key",
    "management-external-cert", "management-up-down", "tmp-dir", "replay-persist", "crl-verify", "capath",
    "http-proxy", "socks-proxy", "http-proxy-option", "secret", "server", "mode", "ifconfig-push",
    "client-config-dir", "tls-export-cert", "machine-readable-output", "setcon", "mlock", "nice", "lladdr",
}  # fmt: skip
# Harmless here: the generated configuration or the namespace already covers them.
_OVPN_IGNORED = {
    "client", "tls-client", "pull", "nobind", "persist-key", "persist-tun", "persist-remote-ip",
    "persist-local-ip", "resolv-retry", "verb", "mute", "mute-replay-warnings", "auth-nocache",
    "auth-retry", "redirect-gateway", "redirect-private", "route", "route-ipv6", "route-method",
    "route-delay", "route-metric", "route-nopull", "block-outside-dns", "block-ipv6", "register-dns",
    "script-security", "user", "group", "connect-retry", "connect-retry-max", "connect-timeout",
    "server-poll-timeout", "sndbuf", "rcvbuf", "txqueuelen", "tls-timeout", "hand-window", "topology",
    "dev-type", "pull-filter", "ignore-unknown-option", "setenv", "setenv-safe", "opt-verify", "passtos",
    "fast-io", "ping-timer-rem", "inactive", "ping-exit", "remote-random-hostname", "replay-window",
    "tun-mtu-extra", "link-mtu", "mtu-disc", "ncp-disable", "disable-dco", "push-peer-info", "ifconfig",
    "ifconfig-ipv6", "ifconfig-nowarn", "windows-driver", "lport", "bind", "compat-mode", "tls-exit",
    "allow-recursive-routing", "remap-usr1", "suppress-timestamps", "auth-token", "tls-cert-profile",
}  # fmt: skip


def _tokens(line: str) -> list[str] | None:
    """Split a line the way OpenVPN does; None on unbalanced quotes."""
    tokens: list[str] = []
    current: str | None = None
    quote = ""
    index = 0
    while index < len(line):
        char = line[index]
        if quote:
            if char == quote:
                quote = ""
            elif char == "\\" and quote == '"' and index + 1 < len(line):
                index += 1
                current = (current or "") + line[index]
            else:
                current = (current or "") + char
        elif char in "\"'":
            quote, current = char, current or ""
        elif char.isspace():
            if current is not None:
                tokens.append(current)
                current = None
        elif char in "#;" and current is None:
            break
        elif char == "\\" and index + 1 < len(line):
            index += 1
            current = (current or "") + line[index]
        else:
            current = (current or "") + char
        index += 1
    if quote:
        return None
    if current is not None:
        tokens.append(current)
    return tokens


class _OpenVPN:
    def __init__(self, attachments: dict[str, str]) -> None:
        self.out = Parsed("openvpn")
        self.attachments = attachments
        self.remotes: list[tuple[str, int | None, str | None]] = []
        self.port = 1194
        self.proto = "udp"
        self.options: Json = {}
        self.blocks: dict[str, str] = {}
        self.dns: list[str] = []
        self.x509: list[str] | None = None
        self.needs_login = False
        self.dev: str | None = None

    def parse(self, text: str) -> Parsed:
        lines = text.splitlines()
        index = 0
        while index < len(lines):
            number = index + 1
            stripped = lines[index].strip()
            index += 1
            opening = re.fullmatch(r"<([a-z0-9-]+)>", stripped)
            if opening:
                name = opening[1]
                body: list[str] = []
                while index < len(lines) and lines[index].strip() != f"</{name}>":
                    body.append(lines[index].strip())
                    index += 1
                if index >= len(lines):
                    self.out.add("error", "syntax", f"<{name}> is never closed.", number)
                    break
                index += 1
                self._block(name, "\n".join(body), number)
                continue
            tokens = _tokens(stripped)
            if tokens is None:
                self.out.add("error", "syntax", "Unbalanced quotes.", number)
            elif tokens:
                self._directive(tokens[0].removeprefix("--").lower(), tokens[1:], number)
        self._finish()
        return self.out

    def _block(self, name: str, body: str, line: int) -> None:
        if name == "connection":
            for entry in body.splitlines():
                tokens = _tokens(entry) or []
                if tokens and tokens[0] in ("remote", "proto", "port"):
                    self._directive(tokens[0], tokens[1:], line)
                elif tokens:
                    self.out.add("error", "unknown_directive", f"{tokens[0][:40]!r} in <connection>.", line)
        elif name == "auth-user-pass":
            self.needs_login = True
            self.out.add("warning", "inline_login", "Enter the user name and password in the form.", line)
        elif name in _OVPN_BLOCKS:
            self.blocks[name] = body
        elif name in ("dh", "extra-certs", "peer-fingerprint", "pkcs12", "secret", "crl-verify"):
            self.out.add("error", "unsupported_block", f"<{name}> is not supported.", line)
        else:
            self.out.add("error", "unknown_directive", f"Unknown block <{name[:40]}>.", line)

    def _directive(self, name: str, args: list[str], line: int) -> None:
        add = self.out.add
        if name in _OVPN_FORBIDDEN:
            add(
                "error",
                "code_execution",
                f"'{name}' can run code or touch files on the gateway and is not allowed. "
                "Remove the line and import again.",
                line,
            )
        elif name in _OVPN_IGNORED:
            if name in (
                "redirect-gateway",
                "route",
                "route-ipv6",
                "script-security",
                "setenv",
                "user",
                "group",
            ):
                add(
                    "info",
                    "ignored",
                    f"'{name}' is not needed: the gateway isolates the tunnel by itself.",
                    line,
                )
        elif name == "remote":
            self._remote(args, line)
        elif name in ("port", "rport"):
            port = _port(args[0]) if args else None
            if port:
                self.port = port
            else:
                add("error", "invalid_port", "The port is not valid.", line)
        elif name == "proto":
            self.proto = args[0].lower() if args else ""
            if not self._proto(self.proto):
                add("error", "invalid_protocol", "The protocol must be udp or tcp.", line)
        elif name == "dev":
            self.dev = args[0] if args else ""
            if not self.dev.startswith("tun"):
                add("error", "tap_unsupported", "Only routed tunnels (dev tun) are supported.", line)
        elif name in ("comp-lzo", "compress", "allow-compression"):
            if args and args[0] in ("no", "stub", "stub-v2", "migrate", "asym"):
                return
            add(
                "warning",
                "compression",
                "Compression is disabled because it weakens VPN encryption. "
                "If the tunnel fails, turn it off on the server too.",
                line,
            )
        elif name == "dhcp-option":
            if len(args) == 2 and args[0].upper() in ("DNS", "DNS6"):
                try:
                    self.dns.append(str(ipaddress.ip_address(args[1])))
                except ValueError:
                    add("error", "invalid_dns", "The DNS server is not a valid address.", line)
        elif name == "auth-user-pass":
            self.needs_login = True
            if args:
                add("warning", "login_file", "The login file is not read. Enter the login in the form.", line)
        elif name == "keepalive":
            if len(args) == 2 and all(re.fullmatch(r"\d{1,5}", a) for a in args):
                self.options["ping"], self.options["ping-restart"] = args
            else:
                add("error", "invalid_value", "'keepalive' needs two numbers.", line)
        elif name == "verify-x509-name":
            kind = args[1] if len(args) > 1 else "subject"
            if args and re.fullmatch(r"[A-Za-z0-9 _.,:=@/*-]{1,256}", args[0]) and kind in (
                "name", "name-prefix", "subject",
            ):  # fmt: skip
                self.x509 = [args[0], kind]
            else:
                add("error", "invalid_value", "'verify-x509-name' has an unsupported value.", line)
        elif name == "ns-cert-type":
            self.options["remote-cert-tls"] = "server"
        elif name in _OVPN_BLOCKS:
            self._file(name, args, line)
        elif name in _OVPN_FLAGS:
            self.options[name] = True
        elif name in _OVPN_VALUES:
            value = args[0] if args else ""
            if not re.fullmatch(_OVPN_VALUES[name], value):
                add("error", "invalid_value", f"'{name}' has an unsupported value.", line)
            elif name in ("cipher", "data-ciphers", "ncp-ciphers", "data-ciphers-fallback"):
                self.options["data-ciphers" if name == "ncp-ciphers" else name] = value.upper()
            elif name == "tls-version-min":
                self.options[name] = max(value, "1.2")
            else:
                self.options[name] = value or "1"
        else:
            add("error", "unknown_directive", f"Unknown or unsupported directive '{name[:40]}'.", line)

    @staticmethod
    def _proto(value: str) -> str | None:
        base = value.removesuffix("-client")
        return {"udp": "udp", "udp4": "udp", "udp6": "udp", "tcp": "tcp", "tcp4": "tcp", "tcp6": "tcp"}.get(
            base
        )

    def _remote(self, args: list[str], line: int) -> None:
        host = args[0] if args else ""
        port = _port(args[1]) if len(args) > 1 else None
        proto = args[2].lower() if len(args) > 2 else None
        if (
            not _valid_host(host)
            or (len(args) > 1 and port is None)
            or (proto is not None and not self._proto(proto))
        ):
            self.out.add("error", "invalid_remote", "'remote' must be: host [port] [udp|tcp].", line)
            return
        self.remotes.append((host, port, proto))

    def _file(self, name: str, args: list[str], line: int) -> None:
        if args and args[0] == "[inline]":
            return
        file_name = re.split(r"[/\\]", args[0])[-1] if args else ""
        if name == "tls-auth" and len(args) > 1 and args[1] in ("0", "1"):
            self.options["key-direction"] = args[1]
        content = self.attachments.get(file_name)
        if content is None:
            self.out.add(
                "error",
                "missing_file",
                f"'{name}' refers to the file '{file_name[:80]}'. Add that file to the import.",
                line,
            )
        else:
            self.blocks[name] = content

    def _finish(self) -> None:
        out = self.out
        if not self.remotes:
            out.add("error", "missing_remote", "The file has no 'remote' server.")
        if "ca" not in self.blocks:
            out.add(
                "error", "missing_ca", "The file has no CA certificate, so the server cannot be verified."
            )
        if ("cert" in self.blocks) != ("key" in self.blocks):
            out.add("error", "missing_client_key", "A client certificate and its key must be given together.")
        if "cert" not in self.blocks and not self.needs_login:
            out.add("error", "missing_client_auth", "The file has neither a client certificate nor a login.")
        if "tls-auth" in self.blocks and "key-direction" not in self.options:
            out.add("info", "key_direction", "No key-direction given; the tls-auth key is used both ways.")
        for name, body in self.blocks.items():
            cleaned = _pem(name, body)
            if cleaned is None:
                out.add("error", "invalid_block", f"The content of <{name}> is not valid.")
            else:
                self.blocks[name] = cleaned
        # A name prefix alone may also match the certificate of another client.
        if "remote-cert-tls" not in self.options and (not self.x509 or self.x509[1] == "name-prefix"):
            out.add(
                "warning",
                "server_not_verified",
                "The file does not check that the peer is a server certificate. "
                "The gateway enforces 'remote-cert-tls server'.",
            )
            self.options["remote-cert-tls"] = "server"
        if self.options.get("cipher", "").startswith(("BF-", "DES-", "RC2-", "CAST5-")):
            out.add("warning", "weak_cipher", "The configured cipher is obsolete and is negotiated away.")
            del self.options["cipher"]
        elif "cipher" in self.options:
            # 'cipher' alone is ignored for negotiation since OpenVPN 2.6.
            cipher = self.options.pop("cipher")
            self.options.setdefault("data-ciphers-fallback", cipher)
            ciphers = self.options.get("data-ciphers", "AES-256-GCM:AES-128-GCM:CHACHA20-POLY1305").split(":")
            self.options["data-ciphers"] = ":".join(dict.fromkeys([*ciphers, cipher]))
        if not out.ok:
            return
        remotes = [[h, p or self.port, self._proto(proto or self.proto)] for h, p, proto in self.remotes]
        out.params = {
            "remotes": remotes,
            "options": self.options,
            "blocks": self.blocks,
            "verify_x509_name": self.x509,
            "dns": self.dns,
        }
        encrypted = "ENCRYPTED" in self.blocks.get("key", "")
        out.public = {
            "endpoints": [f"{h}:{p}/{proto}" for h, p, proto in remotes],
            "dns": self.dns,
            "networks": [],
            "addresses": [],
            "needs_login": self.needs_login,
            "needs_key_passphrase": encrypted,
            "client_certificate": _certificate(self.blocks.get("cert")),
            "ca_certificate": _certificate(self.blocks.get("ca")),
            "control_channel": next(
                (n for n in ("tls-crypt-v2", "tls-crypt", "tls-auth") if n in self.blocks), None
            ),
        }


def _pem(name: str, body: str) -> str | None:
    """Keep only the PEM objects a block may contain."""
    labels = {
        "ca": r"CERTIFICATE",
        "cert": r"CERTIFICATE",
        "key": r"(?:RSA |EC |ENCRYPTED )?PRIVATE KEY",
        "tls-auth": r"OpenVPN Static key V1",
        "tls-crypt": r"OpenVPN Static key V1",
        "tls-crypt-v2": r"OpenVPN tls-crypt-v2 client key",
    }[name]
    found = [
        m[0] for m in re.finditer(rf"-----BEGIN ({labels})-----[A-Za-z0-9+/=\s:,-]+?-----END \1-----", body)
    ]
    if not found or (len(found) > 1 and name not in ("ca", "cert")):
        return None
    if name in ("ca", "cert"):
        try:
            for item in found:
                x509.load_pem_x509_certificate(item.encode())
        except ValueError:
            return None
    lines = [line.strip() for item in found for line in item.splitlines() if line.strip()]
    return "\n".join(lines)


def _certificate(pem: str | None) -> Json | None:
    if not pem:
        return None
    certificate = x509.load_pem_x509_certificate(pem.encode())
    return {
        "subject": certificate.subject.rfc4514_string()[:200],
        "expires_at": certificate.not_valid_after_utc.timestamp(),
    }


def parse_openvpn(text: str, attachments: dict[str, str] | None = None) -> Parsed:
    if len(text) > MAX_SIZE or sum(map(len, (attachments or {}).values())) > MAX_SIZE:
        result = Parsed("openvpn")
        result.add("error", "too_large", "The file is too large.")
        return result
    return _OpenVPN(attachments or {}).parse(text)


def parse(kind: str, text: str, attachments: dict[str, str] | None = None) -> Parsed:
    if kind == "wireguard":
        return parse_wireguard(text)
    if kind == "openvpn":
        return parse_openvpn(text, attachments)
    result = Parsed(kind)
    result.add("error", "unknown_kind", "The VPN type must be wireguard or openvpn.")
    return result

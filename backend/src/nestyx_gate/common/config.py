"""Configuration shared by all processes. Contains no secrets."""

from __future__ import annotations

import os
import pwd
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_CONFIG = Path("/etc/nestyx-gate/gate.toml")


@dataclass(frozen=True)
class Users:
    control: str = "nestyx-control"
    mcp: str = "nestyx-mcp"
    executor: str = "nestyx-exec"
    openvpn: str = "nestyx-ovpn"

    def uid(self, role: str) -> int:
        return pwd.getpwnam(getattr(self, role)).pw_uid


@dataclass(frozen=True)
class Listener:
    host: str
    port: int


@dataclass(frozen=True)
class Config:
    #: Host names and addresses clients use to reach the gateway. Requests with
    #: any other Host header are refused, which defeats DNS rebinding.
    public_hosts: tuple[str, ...] = ("localhost", "127.0.0.1")
    control: Listener = Listener("0.0.0.0", 8443)  # noqa: S104 - a gateway has to listen
    mcp: Listener = Listener("0.0.0.0", 8444)  # noqa: S104
    config_dir: Path = Path("/etc/nestyx-gate")
    state_dir: Path = Path("/var/lib/nestyx-gate")
    run_dir: Path = Path("/run")
    web_dir: Path = Path("/opt/nestyx-gate/current/web")
    tls_cert: Path | None = None
    tls_key: Path | None = None
    #: Extra origins allowed to call the dashboard API, e.g. a reverse proxy.
    extra_origins: tuple[str, ...] = ()
    #: Addresses of reverse proxies whose X-Forwarded-For header is believed.
    trusted_proxies: tuple[str, ...] = ()
    users: Users = field(default_factory=Users)

    @property
    def control_db(self) -> Path:
        return self.state_dir / "control" / "control.db"

    @property
    def vault_db(self) -> Path:
        return self.state_dir / "executor" / "vault.db"

    @property
    def spool_dir(self) -> Path:
        return self.state_dir / "executor" / "spool"

    @property
    def master_key(self) -> Path:
        return self.config_dir / "master.key"

    @property
    def cert(self) -> Path:
        return self.tls_cert or self.config_dir / "tls" / "server.crt"

    @property
    def key(self) -> Path:
        return self.tls_key or self.config_dir / "tls" / "server.key"

    @property
    def ca_cert(self) -> Path:
        return self.config_dir / "tls" / "ca.crt"

    def socket(self, name: str) -> Path:
        directory = {"agent": "control", "executor": "executor", "netd": "netd"}[name]
        return self.run_dir / f"nestyx-gate-{directory}" / f"{name}.sock"

    def origins(self) -> frozenset[str]:
        hosts = [f"[{h}]" if ":" in h else h for h in self.public_hosts]
        own = {f"https://{h}:{self.control.port}" for h in hosts}
        if self.control.port == 443:
            own |= {f"https://{h}" for h in hosts}
        return frozenset(own | set(self.extra_origins))


def load(path: Path | None = None) -> Config:
    source = path or Path(os.environ.get("NESTYX_GATE_CONFIG", DEFAULT_CONFIG))
    raw: dict[str, Any] = tomllib.loads(source.read_text()) if source.exists() else {}
    known = {"public_hosts", "extra_origins", "trusted_proxies", "control", "mcp", "paths", "tls", "users"}
    unknown = set(raw) - known
    if unknown:
        raise ValueError(f"unknown settings in {source}: {', '.join(sorted(unknown))}")

    def listener(name: str, port: int) -> Listener:
        section = raw.get(name, {})
        return Listener(str(section.get("host", "0.0.0.0")), int(section.get("port", port)))  # noqa: S104

    paths = {f"{k}_dir": Path(v) for k, v in raw.get("paths", {}).items()}
    tls = raw.get("tls", {})
    return Config(
        public_hosts=tuple(raw.get("public_hosts", Config.public_hosts)),
        extra_origins=tuple(raw.get("extra_origins", ())),
        trusted_proxies=tuple(raw.get("trusted_proxies", ())),
        control=listener("control", 8443),
        mcp=listener("mcp", 8444),
        tls_cert=Path(tls["cert"]) if "cert" in tls else None,
        tls_key=Path(tls["key"]) if "key" in tls else None,
        users=Users(**raw.get("users", {})),
        **paths,
    )

#!/usr/bin/env python3
"""An isolated integration lab on one Linux machine.

Everything runs in network namespaces with synthetic keys and documentation
addresses. Nothing leaves the machine.

    gateway (this host) 203.0.113.1 ── bridge "internet" 203.0.113.0/24
                                        ├─ 203.0.113.10  WireGuard server ── site A 10.0.0.0/24
                                        ├─ 203.0.113.20  OpenVPN server   ── site B 10.0.0.0/24
                                        └─ 203.0.113.30  server without VPN

Sites A and B deliberately use the same subnet, and in both the managed server is
10.0.0.10 with the internal name app.internal.

    sudo python lab/lab.py up            run until Ctrl+C
    sudo python lab/lab.py up --seed     also create an administrator, servers and an agent

NESTYX_LAB_SYSTEMD=1 runs the services under the units from deploy/systemd.
"""

from __future__ import annotations

import argparse
import json
import os
import pwd
import shutil
import signal
import ssl
import subprocess
import sys
import textwrap
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

# A second instance can run next to the first one, for example tests next to a
# lab used for dashboard work: NESTYX_LAB_INSTANCE=1.
INSTANCE = int(os.environ.get("NESTYX_LAB_INSTANCE", "0"))
SUFFIX = str(INSTANCE or "")
PREFIX = f"ngl{SUFFIX}"
NET = ("203.0.113", "198.51.100", "192.0.2")[INSTANCE]
CONTROL_PORT, MCP_PORT = 8443 + 1000 * INSTANCE, 8444 + 1000 * INSTANCE
# Not below /tmp: the production units have a private one.
ROOT = Path(f"/srv/nestyx-lab{SUFFIX}")
# Run the services with the units from deploy/systemd, sandbox included.
SYSTEMD = os.environ.get("NESTYX_LAB_SYSTEMD") == "1"
REPO = Path(__file__).resolve().parent.parent
PYTHON = sys.executable
# The firewall for openvpn belongs to its account, so every instance has its own.
OVPN_USER = f"nestyx-ovpn{SUFFIX}"
SERVICE_USERS = ("nestyx-control", "nestyx-mcp", "nestyx-exec", OVPN_USER)
SITES = {site: f"lab{site}{SUFFIX}" for site in "abd"}
ADMIN = ("admin", "correct-horse-battery-42")
SERVER_PASSWORD = "synthetic-Passw0rd-lab"


def sh(*argv: str, stdin: str | None = None, check: bool = True, **kwargs: Any) -> str:
    done = subprocess.run(argv, input=stdin, capture_output=True, text=True, check=False, **kwargs)
    if check and done.returncode:
        raise RuntimeError(f"{' '.join(argv)}\n{done.stdout}{done.stderr}")
    return done.stdout


def ns(name: str, *argv: str, **kwargs: Any) -> str:
    return sh("ip", "netns", "exec", name, *argv, **kwargs)


class Unit:
    """One service under its production unit. Only paths and the start command differ."""

    def __init__(self, name: str, command: list[str]) -> None:
        self.unit = f"{PREFIX}-{name}.service"
        skipped = ("PartOf=", "After=", "Wants=", "ExecStart=", "Restart", "RuntimeDirectory", "StateDirectory")
        source = (REPO / "deploy" / "systemd" / f"nestyx-gate-{name}.service").read_text()
        lines = [line for line in source.split("[Install]")[0].splitlines() if not line.startswith(skipped)]
        if REPO.is_relative_to("/home") or REPO.is_relative_to("/root"):
            # A checkout in a home directory, as on a CI runner, has to stay readable.
            lines.append("ProtectHome=read-only")
        lines += [
            f"ExecStart={' '.join(command)}",
            f"ReadWritePaths={ROOT}/run {ROOT}/var",
            f"StandardOutput=append:{ROOT}/log/{name}.log",
            "StandardError=inherit",
        ]
        Path("/run/systemd/system", self.unit).write_text("\n".join(lines) + "\n")
        sh("systemctl", "daemon-reload")
        sh("systemctl", "reset-failed", self.unit, check=False)
        sh("systemctl", "start", self.unit)
        self.pid = int(sh("systemctl", "show", "-P", "MainPID", self.unit))

    def stop(self, how: int) -> None:
        if how == signal.SIGKILL:
            sh("systemctl", "kill", "--signal=KILL", self.unit, check=False)
        sh("systemctl", "stop", self.unit, check=False)
        Path("/run/systemd/system", self.unit).unlink(missing_ok=True)


class Lab:
    def __init__(self) -> None:
        self.processes: dict[str, Any] = {}
        self.keys: dict[str, str] = {}

    # -- network and servers -------------------------------------------------

    def _namespace(self, name: str) -> None:
        sh("ip", "netns", "add", name)
        ns(name, "ip", "link", "set", "lo", "up")

    def _wire(self, left: tuple[str, str], right: tuple[str, str]) -> None:
        """Connect two namespaces; an empty name is this host."""
        a, b = f"{PREFIX}{len(self.keys)}a", f"{PREFIX}{len(self.keys)}b"
        self.keys[a] = b
        sh("ip", "link", "add", a, "type", "veth", "peer", "name", b)
        for (space, device), temporary in ((left, a), (right, b)):
            if space:
                sh("ip", "link", "set", temporary, "netns", space)
                ns(space, "ip", "link", "set", temporary, "name", device, "up")
            else:
                sh("ip", "link", "set", temporary, "name", device, "up")

    def network(self) -> None:
        for name in ("net", "vpna", "vpnb", "srva", "srvb", "srvd"):
            self._namespace(f"{PREFIX}-{name}")
        ns(f"{PREFIX}-net", "ip", "link", "add", "br0", "type", "bridge")
        ns(f"{PREFIX}-net", "ip", "link", "set", "br0", "up")
        members = {"": f"{PREFIX}-host", f"{PREFIX}-vpna": "wan", f"{PREFIX}-vpnb": "wan", f"{PREFIX}-srvd": "wan"}
        for index, (space, device) in enumerate(members.items()):
            self._wire((space, device), (f"{PREFIX}-net", f"port{index}"))
            ns(f"{PREFIX}-net", "ip", "link", "set", f"port{index}", "master", "br0")
        sh("ip", "address", "add", f"{NET}.1/24", "dev", f"{PREFIX}-host")
        ns(f"{PREFIX}-vpna", "ip", "address", "add", f"{NET}.10/24", "dev", "wan")
        ns(f"{PREFIX}-vpnb", "ip", "address", "add", f"{NET}.20/24", "dev", "wan")
        ns(f"{PREFIX}-srvd", "ip", "address", "add", f"{NET}.30/24", "dev", "wan")
        for site in "ab":
            self._wire((f"{PREFIX}-vpn{site}", "lan"), (f"{PREFIX}-srv{site}", "lan"))
            ns(f"{PREFIX}-vpn{site}", "ip", "address", "add", "10.0.0.1/24", "dev", "lan")
            ns(f"{PREFIX}-srv{site}", "ip", "address", "add", "10.0.0.10/24", "dev", "lan")
            ns(f"{PREFIX}-srv{site}", "ip", "route", "add", "default", "via", "10.0.0.1")
            ns(f"{PREFIX}-vpn{site}", "sysctl", "-qw", "net.ipv4.ip_forward=1")

    def _spawn(self, name: str, argv: list[str], **kwargs: Any) -> None:
        log = (ROOT / "log" / f"{name}.log").open("ab")
        self.processes[name] = subprocess.Popen(
            argv, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True, **kwargs
        )

    def wireguard(self) -> None:
        def pair() -> tuple[str, str]:
            private = sh("wg", "genkey").strip()
            return private, sh("wg", "pubkey", stdin=private).strip()

        server_private, server_public = pair()
        client_private, client_public = pair()
        psk = sh("wg", "genpsk").strip()
        ns(f"{PREFIX}-vpna", "ip", "link", "add", "wg0", "type", "wireguard")
        config = (
            f"[Interface]\nPrivateKey = {server_private}\nListenPort = 51820\n"
            f"[Peer]\nPublicKey = {client_public}\nPresharedKey = {psk}\nAllowedIPs = 10.99.1.2/32\n"
        )
        ns(f"{PREFIX}-vpna", "wg", "setconf", "wg0", "/dev/stdin", stdin=config)
        ns(f"{PREFIX}-vpna", "ip", "address", "add", "10.99.1.1/24", "dev", "wg0")
        ns(f"{PREFIX}-vpna", "ip", "link", "set", "wg0", "up")
        (ROOT / "client" / "site-a.conf").write_text(
            textwrap.dedent(f"""\
            [Interface]
            PrivateKey = {client_private}
            Address = 10.99.1.2/32
            DNS = 10.0.0.10

            [Peer]
            PublicKey = {server_public}
            PresharedKey = {psk}
            Endpoint = {NET}.10:51820
            AllowedIPs = 10.0.0.0/24
            """)
        )

    def openvpn(self) -> None:
        pki = ROOT / "pki"
        pki.mkdir()

        def ssl_(*argv: str) -> None:
            sh("openssl", *argv, cwd=pki)

        ssl_("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out", "ca.crt",
             "-subj", "/CN=Lab CA", "-days", "30")  # fmt: skip
        for name, usage in (("server", "serverAuth"), ("client", "clientAuth")):
            (pki / f"{name}.ext").write_text(
                f"basicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\nextendedKeyUsage={usage}\n"
            )
            ssl_("req", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{name}.key", "-out", f"{name}.csr",
                 "-subj", f"/CN=lab-{name}")  # fmt: skip
            ssl_("x509", "-req", "-in", f"{name}.csr", "-CA", "ca.crt", "-CAkey", "ca.key", "-CAcreateserial",
                 "-out", f"{name}.crt", "-days", "30", "-extfile", f"{name}.ext")  # fmt: skip
        ssl_("pkcs8", "-topk8", "-in", "client.key", "-out", "client.enc.key", "-passout", "pass:lab-key-passphrase")
        sh("openvpn", "--genkey", "tls-crypt", str(pki / "tc.key"))
        check = pki / "login.sh"
        check.write_text(
            '#!/bin/sh\n[ "$(sed -n 1p "$1")" = labuser ] && [ "$(sed -n 2p "$1")" = \'lab "vpn\\ pass\' ]\n'
        )
        check.chmod(0o755)
        (pki / "server.conf").write_text(
            textwrap.dedent(f"""\
            port 1194
            proto udp
            dev tun0
            topology subnet
            server 10.99.2.0 255.255.255.0
            ca {pki}/ca.crt
            cert {pki}/server.crt
            key {pki}/server.key
            dh none
            tls-crypt {pki}/tc.key
            data-ciphers AES-256-GCM:CHACHA20-POLY1305
            keepalive 2 10
            push "route 10.0.0.0 255.255.255.0"
            push "dhcp-option DNS 10.0.0.10"
            script-security 2
            auth-user-pass-verify {check} via-file
            disable-dco
            verb 3
            """)
        )
        self._spawn("openvpn-server", ["ip", "netns", "exec", f"{PREFIX}-vpnb", "openvpn", "--config", str(pki / "server.conf")])

        def body(name: str) -> str:
            text = (pki / name).read_text()
            return text[text.index("-----BEGIN") :].strip() if "BEGIN" in text else text

        (ROOT / "client" / "site-b.ovpn").write_text(
            f"client\ndev tun\nproto udp\nremote {NET}.20 1194\nnobind\npersist-key\npersist-tun\n"
            "remote-cert-tls server\nauth-user-pass\nverb 3\n"
            f"<ca>\n{body('ca.crt')}\n</ca>\n<cert>\n{body('client.crt')}\n</cert>\n"
            f"<key>\n{body('client.enc.key')}\n</key>\n<tls-crypt>\n{body('tc.key')}\n</tls-crypt>\n"
        )

    def servers(self) -> None:
        sh("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "lab", "-f", str(ROOT / "client" / "id_ed25519"))
        sh("ssh-keygen", "-q", "-t", "ed25519", "-N", "lab-ssh-passphrase", "-C", "lab", "-f", str(ROOT / "client" / "id_encrypted"))
        public = (ROOT / "client" / "id_ed25519.pub").read_text() + (ROOT / "client" / "id_encrypted.pub").read_text()
        for site, user in SITES.items():
            sh("userdel", "-rf", user, check=False)
            home = ROOT / "home" / user
            sh("useradd", "-m", "-d", str(home), "-s", "/bin/bash", user)
            sh("chpasswd", stdin=f"{user}:{SERVER_PASSWORD}\n")
            (home / ".ssh").mkdir(mode=0o700)
            (home / ".ssh" / "authorized_keys").write_text(public)
            (home / "site").write_text(f"site-{site}\n")
            sh("chown", "-R", f"{user}:{user}", str(home))
            self.start_sshd(site)
            if site != "d":
                self._spawn(
                    f"dns-{site}",
                    ["ip", "netns", "exec", f"{PREFIX}-srv{site}", PYTHON, str(REPO / "lab" / "dns_server.py"), "10.0.0.10"],
                )

    def start_sshd(self, site: str, fresh_key: bool = False) -> None:
        directory = ROOT / "sshd" / site
        directory.mkdir(parents=True, exist_ok=True)
        Path("/run/sshd").mkdir(exist_ok=True)
        self.stop_process(f"sshd-{site}")
        for kind in ("ed25519", "rsa"):
            key = directory / f"host_{kind}"
            if fresh_key or not key.exists():
                key.unlink(missing_ok=True)
                sh("ssh-keygen", "-q", "-t", kind, "-N", "", "-f", str(key))
        (directory / "config").write_text(
            f"Port 22\nHostKey {directory}/host_ed25519\nHostKey {directory}/host_rsa\nPidFile none\n"
            "PasswordAuthentication yes\nPubkeyAuthentication yes\nUsePAM no\nStrictModes no\n"
            f"SetEnv LAB_SITE={site}\nSubsystem sftp internal-sftp\nLogLevel VERBOSE\n"
            # Several tests connect in quick succession.
            "MaxStartups 100\n"
        )
        penalties = ["-o", "PerSourcePenalties=no"]  # since OpenSSH 9.8
        probe = subprocess.run(["/usr/sbin/sshd", "-t", *penalties], capture_output=True, text=True)
        if "Bad configuration option" in probe.stderr:
            penalties = []
        self._spawn(
            f"sshd-{site}",
            ["ip", "netns", "exec", f"{PREFIX}-srv{site}", "/usr/sbin/sshd", "-D", "-e", "-f", str(directory / "config"), *penalties],
        )

    # -- the product ---------------------------------------------------------

    @property
    def config(self) -> Path:
        return ROOT / "etc" / "gate.toml"

    def cli(self, *argv: str, **kwargs: Any) -> str:
        return sh(PYTHON, "-m", "nestyx_gate.cli", "--config", str(self.config), *argv, **kwargs)

    def prepare_gateway(self) -> None:
        for user in SERVICE_USERS:
            sh("useradd", "--system", "--user-group", "--no-create-home", "--shell", "/usr/sbin/nologin", user, check=False)
        sh("groupadd", "--system", "nestyx-tls", check=False)
        for user in ("nestyx-control", "nestyx-mcp"):
            sh("usermod", "-aG", "nestyx-tls", user)
        for path in ("etc", "var", "run", "web"):
            (ROOT / path).mkdir()
        web = REPO / "frontend" / "dist"
        self.config.write_text(
            f'public_hosts = ["localhost", "127.0.0.1", "{NET}.1"]\n'
            'extra_origins = ["https://localhost:5173"]\n'
            f'[users]\nopenvpn = "{OVPN_USER}"\n[control]\nport = {CONTROL_PORT}\n[mcp]\nport = {MCP_PORT}\n[paths]\nconfig = "{ROOT}/etc"\nstate = "{ROOT}/var"\nrun = "{ROOT}/run"\n'
            f'web = "{web if web.exists() else ROOT / "web"}"\n'
        )
        self.cli("init")
        self.cli("migrate")
        owners = {"control": "nestyx-control", "executor": "nestyx-exec", "netd": "root"}
        for name, owner in owners.items():
            path = ROOT / "run" / f"nestyx-gate-{name}"
            path.mkdir(mode=0o755)
            shutil.chown(path, owner, owner)

    def start_service(self, name: str) -> None:
        user = {"control": "nestyx-control", "mcp": "nestyx-mcp", "executor": "nestyx-exec", "netd": "root"}[name]
        account = pwd.getpwnam(user)
        command = [PYTHON, "-m", "nestyx_gate.cli", "--config", str(self.config), "serve", name]
        if SYSTEMD:
            self.processes[name] = Unit(name, command)
            return
        self._spawn(
            name,
            command,
            user=account.pw_uid,
            group=account.pw_gid,
            extra_groups=os.getgrouplist(user, account.pw_gid),
            cwd="/",
            env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "PYTHONDONTWRITEBYTECODE": "1", "NESTYX_GATE_LOG_LEVEL": "INFO"},
        )

    def stop_process(self, name: str, how: int = signal.SIGTERM) -> None:
        process = self.processes.pop(name, None)
        if isinstance(process, Unit):
            process.stop(how)
        elif process and process.poll() is None:
            os.killpg(process.pid, how)
            try:
                process.wait(15)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(5)

    def start_gateway(self) -> None:
        for name in ("netd", "executor", "control", "mcp"):
            self.start_service(name)
        for port in (CONTROL_PORT, MCP_PORT):
            self.wait_http(f"https://127.0.0.1:{port}/healthz")

    @staticmethod
    def wait_http(url: str, seconds: float = 40) -> None:
        context = ssl._create_unverified_context()  # noqa: S323 - only a liveness probe
        deadline = time.time() + seconds
        while True:
            try:
                with urllib.request.urlopen(url, context=context, timeout=2):
                    return
            except (urllib.error.URLError, OSError):
                if time.time() > deadline:
                    raise RuntimeError(f"{url} did not come up; see {ROOT}/log") from None
                time.sleep(0.2)

    # -- lifecycle -----------------------------------------------------------

    def up(self) -> None:
        self.down()
        ROOT.mkdir(mode=0o755)
        for name in ("log", "client", "home", "sshd"):
            (ROOT / name).mkdir()
        self.network()
        self.wireguard()
        self.openvpn()
        self.servers()
        self.prepare_gateway()
        self.start_gateway()

    def down(self) -> None:
        for name in list(self.processes):
            self.stop_process(name)
        if SYSTEMD:
            for unit in Path("/run/systemd/system").glob(f"{PREFIX}-*.service"):
                sh("systemctl", "stop", unit.name, check=False)
                unit.unlink()
        for line in sh("ip", "netns", "list").splitlines():
            name = line.split()[0]
            if name.startswith(f"{PREFIX}-"):
                for pid in sh("ip", "netns", "pids", name, check=False).split():
                    subprocess.run(["kill", "-KILL", pid], check=False, capture_output=True)
                sh("ip", "netns", "del", name)
        sh("ip", "link", "del", f"{PREFIX}-host", check=False)
        for user in SITES.values():
            sh("userdel", "-f", user, check=False)
        shutil.rmtree(ROOT, ignore_errors=True)
        self.keys.clear()


class Api:
    """Minimal dashboard client used by tests and the seed command."""

    def __init__(self, base: str = f"https://127.0.0.1:{CONTROL_PORT}") -> None:
        import httpx

        context = ssl.create_default_context(cafile=str(ROOT / "etc" / "tls" / "ca.crt"))
        self.http = httpx.Client(base_url=base, verify=context, timeout=90, headers={"Origin": base})

    def call(self, method: str, path: str, body: Any = None, expect: int | None = None) -> Any:
        response = self.http.request(method, f"/api{path}", json=body)
        if expect is not None:
            assert response.status_code == expect, f"{method} {path}: {response.status_code} {response.text}"
        elif response.status_code >= 400:
            raise RuntimeError(f"{method} {path}: {response.status_code} {response.text}")
        return response.json() if "json" in response.headers.get("content-type", "") else response.text

    def sign_in(self, me: Any) -> None:
        self.http.headers["X-CSRF-Token"] = me["csrf_token"]

    def setup(self, token: str) -> None:
        self.sign_in(self.call("POST", "/setup", {"token": token, "username": ADMIN[0], "password": ADMIN[1]}))

    def login(self, username: str = ADMIN[0], password: str = ADMIN[1]) -> None:
        self.sign_in(self.call("POST", "/auth/login", {"username": username, "password": password}))

    def server(self, alias: str, host: str, username: str, credential_id: str, vpn_id: str | None = None, **extra: Any) -> Any:
        keys = self.call("POST", "/servers/scan", {"host": host, "port": 22, "vpn_id": vpn_id})["host_keys"]
        body = {
            "alias": alias, "name": alias, "host": host, "username": username, "auth_kind": "key",
            "credential_id": credential_id, "vpn_id": vpn_id, "host_keys": keys, **extra,
        }  # fmt: skip
        return self.call("POST", "/servers", body)


def seed(lab: Lab) -> dict[str, Any]:
    """Realistic but synthetic content, created through the public API."""
    token = lab.cli("setup-token").split("setup token:")[1].split()[0]
    api = Api()
    api.setup(token)
    client = ROOT / "client"
    key = api.call("POST", "/credentials/import", {"name": "Deploy key", "private_key": (client / "id_ed25519").read_text()})
    api.call("POST", "/credentials/generate", {"name": "Backup operator"})
    wg = api.call("POST", "/vpns", {
        "name": "Milan office", "description": "Site-to-site access for the Milan rack", "kind": "wireguard",
        "text": (client / "site-a.conf").read_text(), "idle_timeout": 120,
    })  # fmt: skip
    ovpn = api.call("POST", "/vpns", {
        "name": "Customer Aurora", "description": "Remote access granted by the customer", "kind": "openvpn",
        "text": (client / "site-b.ovpn").read_text(), "username": "labuser", "password": 'lab "vpn\\ pass',
        "key_passphrase": "lab-key-passphrase", "idle_timeout": 300,
    })  # fmt: skip
    production = api.call("POST", "/groups", {"name": "Production", "description": "Customer-facing systems"})
    staging = api.call("POST", "/groups", {"name": "Staging", "description": ""})
    home = ROOT / "home"
    web = api.server(
        "web-01", f"{NET}.30", SITES["d"], key["id"], name="Storefront web", environment="production",
        description="Public storefront behind the CDN. Runs the frontend container and nginx.",
        tags=["docker", "nginx"], group_ids=[production["id"]],
        directories=[{"path": f"{home}/{SITES['d']}", "description": "Application home"}],
        repositories=[{"path": f"{home}/{SITES['d']}/app", "url": "https://git.example.com/shop/storefront.git", "branch": "main", "description": "Storefront"}],
        deployment_notes="Deploy with the workflow 'Release storefront'. Never restart nginx during business hours.",
    )  # fmt: skip
    milan = api.server(
        "milan-db", "app.internal", SITES["a"], key["id"], wg["id"], name="Milan database host", environment="production",
        description="PostgreSQL primary for the Milan office.", tags=["postgresql"], group_ids=[production["id"]],
        directories=[{"path": f"{home}/{SITES['a']}", "description": "Operator home"}],
    )  # fmt: skip
    aurora = api.server(
        "aurora-app", "10.0.0.10", SITES["b"], key["id"], ovpn["id"], name="Aurora staging", environment="staging",
        description="Customer staging environment. Same address range as Milan, different VPN.",
        tags=["customer"], group_ids=[staging["id"]],
        directories=[{"path": f"{home}/{SITES['b']}", "description": "Operator home"}],
    )  # fmt: skip
    for server in (web, milan, aurora):
        tested = api.call("POST", f"/servers/{server['id']}/test")
        assert tested["ok"], tested
    settings = api.call("GET", "/settings")
    api.call("PUT", "/settings", {**settings, "full_access_enabled": True})
    observer = api.call("POST", "/policies", {
        "name": "Observer", "description": "Look, do not touch", "mode": "read_only",
        "rules": {"allowed_paths": [str(home)]},
    })  # fmt: skip
    api.call("POST", "/policies", {
        "name": "Service operator", "description": "Restart and inspect the application", "mode": "restricted",
        "rules": {"allowed_commands": ["docker compose ps", "docker compose restart {word}", "systemctl status {word}", "journalctl -u {word} -n {int}"],
                  "allowed_paths": [str(home)], "require_approval": ["command"]},
    })  # fmt: skip
    deployer = api.call("POST", "/policies", {
        "name": "Deployer", "description": "Release through reviewed workflows", "mode": "workflows",
        "rules": {"allowed_paths": [str(home)], "require_approval": ["workflow"]},
    })  # fmt: skip
    full = api.call("POST", "/policies", {"name": "Full SSH access", "description": "Staging only", "mode": "full", "rules": {}})
    api.call("POST", "/workflows", {
        "name": "Release storefront", "description": "Pull a tag, build and restart the storefront",
        "directory": f"{home}/{SITES['d']}", "parameters": [{"name": "tag", "description": "Version tag, for example v2.4.1", "pattern": "v[0-9]+(\\.[0-9]+){2}"}],
        "steps": [
            {"name": "Fetch tag", "command": 'echo "fetching $PARAM_TAG"; sleep 1'},
            {"name": "Build image", "command": "for i in 1 2 3 4 5; do echo \"layer $i/5\"; sleep 1; done"},
            {"name": "Restart", "command": "echo restarted; cat site"},
        ],
        "server_ids": [web["id"]],
    })  # fmt: skip
    claude = api.call("POST", "/agents", {"name": "claude-code", "description": "Workstation of the platform team"})
    codex = api.call("POST", "/agents", {"name": "codex-ci", "description": "Release pipeline", "allowed_networks": [f"{NET}.0/24", "127.0.0.0/8"]})
    api.call("POST", "/grants", {"agent_id": claude["id"], "group_id": production["id"], "policy_id": observer["id"]})
    api.call("POST", "/grants", {"agent_id": claude["id"], "server_id": aurora["id"], "policy_id": full["id"]})
    api.call("POST", "/grants", {"agent_id": codex["id"], "server_id": web["id"], "policy_id": deployer["id"]})
    tokens = {
        name: api.call("POST", f"/agents/{agent['id']}/tokens", {"label": "lab", "expires_in_days": 30})["token"]
        for name, agent in (("claude-code", claude), ("codex-ci", codex))
    }
    result = {"admin": {"username": ADMIN[0], "password": ADMIN[1]}, "tokens": tokens}
    (ROOT / "seed.json").write_text(json.dumps(result, indent=2))
    return result


def describe(content: dict[str, Any] | None, setup_token: str | None) -> None:
    """Everything a browser test needs to know about this lab. All of it is synthetic."""
    client = ROOT / "client"
    data = {
        "dashboard": f"https://localhost:{CONTROL_PORT}",
        "mcp": f"https://localhost:{MCP_PORT}",
        "admin": {"username": ADMIN[0], "password": ADMIN[1]},
        "setup_token": setup_token,
        "tokens": content["tokens"] if content else {},
        "network": NET,
        "home": str(ROOT / "home"),
        "users": SITES,
        "server_password": SERVER_PASSWORD,
        "vpn_login": {"username": "labuser", "password": 'lab "vpn\\ pass', "key_passphrase": "lab-key-passphrase"},
        "files": {name: (client / name).read_text() for name in ("site-a.conf", "site-b.ovpn", "id_ed25519")},
    }
    path = ROOT / "lab.json"
    path.write_text(json.dumps(data, indent=2))
    path.chmod(0o644)


def main() -> None:
    parser = argparse.ArgumentParser(description="Nestyx Gate integration lab")
    parser.add_argument("action", choices=("up", "down"))
    parser.add_argument("--seed", action="store_true")
    args = parser.parse_args()
    if os.geteuid() != 0:
        sys.exit("The lab needs root to create network namespaces.")
    lab = Lab()
    if args.action == "down":
        lab.down()
        return
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        lab.up()
        print(f"lab is up: https://localhost:{CONTROL_PORT} (dashboard), https://localhost:{MCP_PORT}/mcp (MCP)", flush=True)
        if args.seed:
            content = seed(lab)
            print(json.dumps(content, indent=2), flush=True)
            describe(content, None)
        else:
            printed = lab.cli("setup-token")
            print(printed, flush=True)
            describe(None, printed.split("setup token:")[1].split()[0])
        signal.pause()
    except KeyboardInterrupt:
        pass
    finally:
        lab.down()


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Install, use, upgrade, break, roll back, restore and remove a real gateway.

    sudo python3 -I deploy/tests/lifecycle.py RELEASES

Run it only on a throwaway machine with systemd and sshd: it installs system
packages, creates accounts and removes /etc/nestyx-gate, /var/lib/nestyx-gate and
/opt/nestyx-gate. RELEASES comes from lifecycle-releases.sh. After every step an
agent runs a command over SSH on a server in its own network namespace, because a
service that is only "active" proves little.
"""

from __future__ import annotations

import contextlib
import http.cookiejar
import json
import os
import re
import shutil
import sqlite3
import ssl
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ETC, VAR, OPT = Path("/etc/nestyx-gate"), Path("/var/lib/nestyx-gate"), Path("/opt/nestyx-gate")
WORK = Path("/var/tmp/nestyx-gate-lifecycle")  # noqa: S108
AUTHORIZED = Path("/etc/nglifecycle_authorized_keys")
SERVER, USER, PASSWORD = "198.51.100.2", "nglifecycle", "correct-horse-battery-42"
UNITS = "nestyx-gate-{netd,executor,control,mcp}"
failures: list[str] = []


def step(title: str) -> None:
    print(f"\n### {title}", flush=True)


def check(ok: object, what: str) -> None:
    print(("  ok    " if ok else "  FAIL  ") + what, flush=True)
    if not ok:
        failures.append(what)


def sh(command: str, fails: bool | None = False) -> str:
    """Output of a shell command. fails=True expects an error, None accepts both."""
    done = subprocess.run(["bash", "-c", command], capture_output=True, text=True, check=False)
    text = done.stdout + done.stderr
    if fails is not None and (done.returncode != 0) != fails:
        print(text[-3000:])
        check(False, f"exit code {done.returncode} of: {command}")
    return text


class Client:
    def __init__(self, port: int, **headers: str) -> None:
        self.base = f"https://127.0.0.1:{port}"
        self.headers = {"Content-Type": "application/json", **headers}
        self.jar = http.cookiejar.CookieJar()

    def call(self, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=str(ETC / "tls/ca.crt"))),
            urllib.request.HTTPCookieProcessor(self.jar),
        )
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.base + path, data, self.headers, method=method)  # noqa: S310
        try:
            with opener.open(request, timeout=60) as response:
                status, raw = response.status, response.read()
        except urllib.error.HTTPError as exc:
            status, raw = exc.code, exc.read()
        try:
            return status, json.loads(raw)
        except ValueError:
            return status, raw.decode()


class Dashboard(Client):
    def __init__(self) -> None:
        super().__init__(8443, Origin="https://127.0.0.1:8443")

    def api(self, method: str, path: str, body: Any = None) -> Any:
        status, answer = self.call(method, f"/api{path}", body)
        if status >= 400:
            raise RuntimeError(f"{method} {path}: {status} {answer}")
        return answer

    def login(self) -> None:
        me = self.api("POST", "/auth/login", {"username": "admin", "password": PASSWORD})
        self.headers["X-CSRF-Token"] = me["csrf_token"]


def tool(token: str, name: str, **arguments: Any) -> dict[str, Any]:
    client = Client(
        8444,
        Authorization=f"Bearer {token}",
        Accept="application/json, text/event-stream",
        **{"MCP-Protocol-Version": "2025-06-18"},
    )
    params = {"name": name, "arguments": arguments}
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
    status, answer = client.call("POST", "/mcp", message)
    result: dict[str, Any] = answer["result"]["structuredContent"] if status == 200 else {"error": answer}
    return result


def works(token: str, when: str) -> None:
    """The whole path: MCP, policy, vault, SSH. Right after a start it may take a moment."""
    started, answer = time.time(), {}
    while time.time() < started + 20:
        try:
            answer = tool(token, "execute_command", server="app", command="id -un")
        except OSError as exc:
            answer = {"error": str(exc)}
        if "error" not in answer:
            break
        time.sleep(0.5)
    seconds = f"{time.time() - started:.1f} s"
    check(answer.get("stdout") == f"{USER}\n", f"an agent works {when} ({seconds}) {answer.get('error', '')}")


def start_server() -> str:
    """One Linux server to manage. Returns the private key of its account."""
    sh(f"id {USER} || useradd -m -s /bin/bash {USER}; usermod -p '*' {USER}")
    sh(
        "ip netns add nglifecycle && ip link add nglc0 type veth peer name eth0 netns nglifecycle"
        " && ip addr add 198.51.100.1/24 dev nglc0 && ip link set nglc0 up"
        f" && ip -n nglifecycle addr add {SERVER}/24 dev eth0"
        " && ip -n nglifecycle link set eth0 up && ip -n nglifecycle link set lo up"
    )
    sh(f"ssh-keygen -q -t ed25519 -N '' -f {WORK}/host; ssh-keygen -q -t ed25519 -N '' -f {WORK}/client")
    shutil.copy(WORK / "client.pub", AUTHORIZED)
    (WORK / "sshd.conf").write_text(
        f"ListenAddress {SERVER}\nHostKey {WORK}/host\nPidFile {WORK}/sshd.pid\nUsePAM no\n"
        f"PasswordAuthentication no\nAuthorizedKeysFile {AUTHORIZED}\nSubsystem sftp internal-sftp\n"
    )
    sh(f"mkdir -p /run/sshd; ip netns exec nglifecycle /usr/sbin/sshd -f {WORK}/sshd.conf")
    return (WORK / "client").read_text()


def clean_up() -> None:
    if (OPT / "current/install.sh").exists():
        sh(f"{OPT}/current/install.sh uninstall --purge --yes")
    sh(f"kill $(cat {WORK}/sshd.pid); ip netns del nglifecycle; userdel -r {USER}; rm -f {AUTHORIZED}", None)
    shutil.rmtree(WORK, ignore_errors=True)


class Lifecycle:
    def __init__(self, releases: Path) -> None:
        self.releases = releases
        self.arch = sh("dpkg --print-architecture").strip()
        names = [p.name for p in releases.glob(f"nestyx-gate-*-linux-{self.arch}.tar.gz")]
        versions = [n.split("-")[2] for n in names]
        self.first = min(versions, key=len)
        self.web = Dashboard()
        self.token = ""
        self.phrase = WORK / "phrase"
        self.backup = WORK / "gate.ngbak"

    def installer(self, version: str) -> str:
        name = f"nestyx-gate-{version}-linux-{self.arch}"
        if not (WORK / name).exists():
            with tarfile.open(self.releases / f"{name}.tar.gz") as tar:
                tar.extractall(WORK, filter="tar")
        return f"{WORK / name}/install.sh"

    def active(self) -> str:
        return (OPT / "current").readlink().name

    def restore(self) -> None:
        sh("systemctl stop nestyx-gate-mcp nestyx-gate-control nestyx-gate-executor")
        print(sh(f"nestyx-gate restore {self.backup} --passphrase-file {self.phrase}").splitlines()[0])
        sh("systemctl start nestyx-gate-executor nestyx-gate-control nestyx-gate-mcp")

    def install(self) -> None:
        step(f"install {self.first}")
        check(
            ": OK" in sh(f"cd {self.releases} && sha256sum --check --ignore-missing SHA256SUMS"), "checksums"
        )
        started = time.time()
        text = sh(f"{self.installer(self.first)} install --host gate.example.com --host 203.0.113.5")
        check("https://gate.example.com:8443" in text, f"installed in {time.time() - started:.0f} s")
        check("Everything looks good" in sh("nestyx-gate doctor"), "doctor")
        names = sh(f"openssl x509 -noout -ext subjectAltName -in {ETC}/tls/server.crt")
        check("gate.example.com" in names and "203.0.113.5" in names, "the certificate covers the names")
        check(
            "already installed" in sh(f"{self.installer(self.first)} install"),
            "installing again changes nothing",
        )
        for account, path in (("nestyx-control", "master.key"), ("nestyx-mcp", "tls/ca.key")):
            check(sh(f"runuser -u {account} -- cat {ETC}/{path}", True), f"{account} cannot read {path}")

    def first_use(self, key: str) -> None:
        step("first use")
        found = re.search(r"setup token:\s+(\S+)", sh("nestyx-gate setup-token"))
        assert found
        api = self.web.api
        me = api("POST", "/setup", {"token": found[1], "username": "admin", "password": PASSWORD})
        self.web.headers["X-CSRF-Token"] = me["csrf_token"]
        api("PUT", "/settings", {**api("GET", "/settings"), "full_access_enabled": True})
        credential = api("POST", "/credentials/import", {"name": "key", "private_key": key})
        server = {
            "alias": "app",
            "name": "App",
            "host": SERVER,
            "username": USER,
            "auth_kind": "key",
            "credential_id": credential["id"],
            "host_keys": api("POST", "/servers/scan", {"host": SERVER, "port": 22})["host_keys"],
        }
        server_id = api("POST", "/servers", server)["id"]
        policy_id = api("POST", "/policies", {"name": "full", "mode": "full", "rules": {}})["id"]
        agent_id = api("POST", "/agents", {"name": "agent-one"})["id"]
        api("POST", "/grants", {"agent_id": agent_id, "server_id": server_id, "policy_id": policy_id})
        self.token = api("POST", f"/agents/{agent_id}/tokens", {"label": "test"})["token"]
        works(self.token, "after the installation")
        check("already exists" in sh("nestyx-gate setup-token", True), "no second setup token")
        check('id="root"' in self.web.call("GET", "/")[1], "the dashboard is served")

    def restart(self) -> None:
        step("a job during a restart of all services")
        command = "for i in $(seq 1 15); do echo line $i; sleep 1; done"
        job = tool(self.token, "start_job", server="app", command=command)["job_id"]
        time.sleep(3)
        sh("systemctl restart nestyx-gate.target")
        works(self.token, "after the restart")
        out: dict[str, Any] = {}
        for _ in range(30):
            out = tool(self.token, "get_job_output", job_id=job)
            if out.get("complete"):
                break
            time.sleep(1)
        lines = [f"line {i}" for i in range(1, 16)]
        check(
            out.get("status") == "succeeded" and out["stdout"].splitlines() == lines,
            "no line is lost or repeated",
        )

    def make_backup(self) -> None:
        step("backup")
        self.phrase.write_text("a long synthetic phrase\n")
        sh(f"nestyx-gate backup create {self.backup} --passphrase-file {self.phrase}")
        check(self.backup.stat().st_mode & 0o077 == 0, "the file is private")

    def upgrade(self) -> None:
        good = f"{self.first}.1"
        step(f"upgrade to {good}, with a schema change")
        started = time.time()
        sh(f"{self.installer(good)} upgrade")
        check(self.active() == good, f"active after {time.time() - started:.0f} s")
        works(self.token, "after the upgrade")
        for suffix, why in ((2, "a migration that fails"), (3, "a service that does not start")):
            bad = f"{self.first}.{suffix}"
            step(f"upgrade to {bad}, with {why}")
            text = sh(f"NESTYX_HEALTH_TIMEOUT=25 {self.installer(bad)} upgrade", True)
            check(f"Release {good} is running again" in text, "the previous release is restored")
            check(
                self.active() == good and not (OPT / "releases" / bad).exists(), "the failed release is gone"
            )
            with contextlib.closing(
                sqlite3.connect(f"file:{VAR}/control/control.db?mode=ro", uri=True)
            ) as db:
                tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master")}
            check(
                "upgrade_probe" in tables and not {"half_done", "after_probe"} & tables,
                "the schema fits again",
            )
            works(self.token, "after the failed upgrade")

    def rollback(self) -> None:
        step("rollback")
        self.web.login()
        self.web.api("POST", "/agents", {"name": "made-after-the-upgrade"})
        sh(f"{OPT}/current/install.sh rollback --yes")
        check(self.active() == self.first, f"{self.first} is active")
        works(self.token, "after the rollback")
        self.web.login()
        check(
            [a["name"] for a in self.web.api("GET", "/agents")] == ["agent-one"], "with the data of that time"
        )
        verified = self.web.api("GET", "/audit/verify")
        check(verified["ok"] and verified["checked"] > 5, "the audit log is intact")

        step("replace the master key, then a rollback that must be refused")
        sh(f"{self.installer(f'{self.first}.1')} upgrade")
        sh("systemctl stop nestyx-gate-executor && nestyx-gate vault rotate-key")
        sh("systemctl start nestyx-gate-executor")
        works(self.token, "with the new key")
        check("master key was replaced" in sh(f"{OPT}/current/install.sh rollback --yes", True), "refused")
        works(self.token, "after the refusal")

        step("renew the certificate")
        sh("nestyx-gate tls renew --host other.example.com")
        sh("systemctl restart nestyx-gate-control nestyx-gate-mcp")
        works(self.token, "with the same certificate authority")

    def restore_backup(self) -> None:
        step("restore")
        command = f"nestyx-gate restore {self.backup} --passphrase-file"
        check("Stop the gateway" in sh(f"{command} {self.phrase}", True), "refused while the gateway runs")
        self.restore()
        works(self.token, "after the restore")
        check("Everything looks good" in sh("nestyx-gate doctor"), "doctor")

    def reinstall(self) -> None:
        step("uninstall and install again")
        sh(f"{OPT}/current/install.sh uninstall")
        check(not OPT.exists() and (ETC / "master.key").exists(), "the program is gone, the data is kept")
        check(sh(f"systemctl is-active {UNITS}", None).split() == ["inactive"] * 4, "the services are gone")
        check(not sh("pgrep -f /opt/nestyx-gate", None).strip(), "no process is left")
        sh(f"{self.installer(f'{self.first}.1')} install")
        works(self.token, "with the kept data")
        kept = [p for p in (ETC / "tls").iterdir() if p.name.startswith("ca.key")]
        check(
            len(kept) > 1 and all(p.stat().st_mode & 0o077 == 0 for p in kept),
            "every copy of the CA key is private",
        )

        step("move to a new machine")
        sh(f"{OPT}/current/install.sh uninstall --purge --yes")
        check(not ETC.exists() and not VAR.exists(), "keys and data are removed")
        accounts = sh(
            "getent passwd nestyx-control nestyx-mcp nestyx-exec nestyx-ovpn; getent group nestyx-tls", None
        )
        check(not accounts.strip(), "the accounts are removed")
        left = sh(
            "nft list tables | grep nestyx; ip netns list | grep -v nglifecycle; ls -d /run/nestyx-gate-*/",
            None,
        )
        check("nestyx_gate" not in left and "/run/nestyx-gate-control" not in left, "nothing is left behind")
        # Without --host: the names and addresses of the machine.
        sh(f"{self.installer(self.first)} install")
        self.restore()
        works(self.token, "on the new machine with its old token")

    def journal(self, since: float) -> None:
        step("journal")
        log = sh(f"journalctl -u 'nestyx-gate-*' --no-pager -o cat --since @{int(since)}")
        check(len(log) > 1000, "there is a journal")
        check(self.token not in log and PASSWORD not in log and "PRIVATE KEY" not in log, "without secrets")


def main() -> None:
    if len(sys.argv) != 2 or os.geteuid() != 0:
        sys.exit(__doc__)
    if any(path.exists() for path in (ETC, VAR, OPT)):
        sys.exit("There already is a gateway on this machine. This test would delete it.")
    # Not every way into a container sets this, 'pct exec' of Proxmox does not.
    os.environ["PATH"] = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(mode=0o755)
    started = time.time()
    try:
        run = Lifecycle(Path(sys.argv[1]).resolve())
        key = start_server()
        run.install()
        run.first_use(key)
        run.restart()
        run.make_backup()
        run.upgrade()
        run.rollback()
        run.restore_backup()
        run.reinstall()
        run.journal(started)
    finally:
        step("clean up")
        clean_up()
    print(f"\n{len(failures)} failed", *failures, sep="\n")
    sys.exit(bool(failures))


if __name__ == "__main__":
    main()

"""Administrative commands. Run as root on the gateway host."""

from __future__ import annotations

import contextlib
import dataclasses
import datetime
import getpass
import io
import ipaddress
import json
import os
import pwd
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import tarfile
import time
from collections.abc import Callable, Iterator
from pathlib import Path

from cryptography import x509
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    load_pem_private_key,
)
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from . import __version__
from .common.config import DEFAULT_CONFIG, Config

MAGIC = b"NGBAK1\n"


class AdminError(Exception):
    pass


@contextlib.contextmanager
def acting_as(user: str) -> Iterator[None]:
    """Create files as the service user, so the service can use them later."""
    if os.geteuid() != 0:
        yield
        return
    account = pwd.getpwnam(user)
    os.setegid(account.pw_gid)
    os.seteuid(account.pw_uid)
    try:
        yield
    finally:
        os.seteuid(0)
        os.setegid(0)


def _write(path: Path, data: bytes, mode: int, owner: str | None = None, group: str | None = None) -> None:
    """Atomic write with final permissions from the start, on the disk when it returns."""
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(4)}")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    if os.geteuid() == 0 and (owner or group):
        shutil.chown(temporary, owner or "root", group or "root")
    temporary.chmod(mode)
    temporary.replace(path)
    # The new name too: the vault may be on another file system and already need this key.
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def _running(config: Config, name: str) -> bool:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
        try:
            probe.connect(str(config.socket(name)))
        except OSError:
            return False
    return True


# -- init and TLS -------------------------------------------------------------


def default_hosts() -> list[str]:
    """Names and addresses of this machine that other machines could use."""
    hosts: list[str | None] = [socket.gethostname(), socket.getfqdn()]
    with contextlib.suppress(OSError, ValueError, FileNotFoundError):
        listing = subprocess.run(
            ["ip", "-j", "address", "show", "scope", "global"], capture_output=True, check=True, timeout=10
        )
        for link in json.loads(listing.stdout or b"[]"):
            # Addresses that the filter leaves out appear as empty objects.
            hosts += [a.get("local") for a in link.get("addr_info", []) if not a.get("temporary")]
    return list(dict.fromkeys(h for h in hosts if h and h != "localhost.localdomain"))


def _certificate_names(hosts: tuple[str, ...]) -> list[x509.GeneralName]:
    names: list[x509.GeneralName] = []
    for host in hosts:
        try:
            names.append(x509.IPAddress(ipaddress.ip_address(host)))
        except ValueError:
            names.append(x509.DNSName(host))
    return names


def issue_certificate(config: Config) -> None:
    directory = config.config_dir / "tls"
    directory.mkdir(mode=0o755, exist_ok=True)
    now = datetime.datetime.now(datetime.UTC)
    day = datetime.timedelta(days=1)
    ca_key_path, ca_path = directory / "ca.key", directory / "ca.crt"
    if ca_key_path.exists() and ca_path.exists():
        loaded = load_pem_private_key(ca_key_path.read_bytes(), None)
        assert isinstance(loaded, ec.EllipticCurvePrivateKey)
        ca_key, ca = loaded, x509.load_pem_x509_certificate(ca_path.read_bytes())
    else:
        ca_key = ec.generate_private_key(ec.SECP256R1())
        subject = x509.Name(
            [x509.NameAttribute(NameOID.COMMON_NAME, f"Nestyx Gate CA {secrets.token_hex(4)}")]
        )
        ca = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(subject)
            .public_key(ca_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - day)
            .not_valid_after(now + 3650 * day)
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(
                x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True
            )
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, SHA256())
        )
        _write(
            ca_key_path,
            ca_key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()),
            0o400,
        )
        _write(ca_path, ca.public_bytes(Encoding.PEM), 0o644)
    key = ec.generate_private_key(ec.SECP256R1())
    certificate = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, config.public_hosts[0][:64])]))
        .issuer_name(ca.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - day)
        .not_valid_after(now + 820 * day)
        .add_extension(x509.SubjectAlternativeName(_certificate_names(config.public_hosts)), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False
        )
        .sign(ca_key, SHA256())
    )
    chain = certificate.public_bytes(Encoding.PEM) + ca.public_bytes(Encoding.PEM)
    _write(directory / "server.crt", chain, 0o644)
    group = "nestyx-tls" if os.geteuid() == 0 else None
    _write(
        directory / "server.key",
        key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()),
        0o440,
        group=group,
    )


def init(config: Config, hosts: list[str]) -> None:
    """Create whatever is missing; never overwrite."""
    from .executor.vault import Keyring

    config.config_dir.mkdir(mode=0o755, parents=True, exist_ok=True)
    settings = Path(os.environ.get("NESTYX_GATE_CONFIG", DEFAULT_CONFIG))
    if not settings.exists():
        names = list(dict.fromkeys([*(hosts or default_hosts()), "localhost", "127.0.0.1"]))
        quoted = ", ".join(json.dumps(n) for n in names)
        text = (
            "# Nestyx Gate configuration. This file contains no secrets.\n"
            "# Restart nestyx-gate.target after a change.\n\n"
            "# Names and addresses under which clients reach the gateway. The first one is\n"
            "# used in generated client configuration. After adding a name run:\n"
            "#   nestyx-gate tls renew\n"
            f"public_hosts = [{quoted}]\n\n"
            "# Reverse proxies whose X-Forwarded-For header is trusted.\n"
            '# trusted_proxies = ["192.0.2.10"]\n\n'
            "# Additional browser origins, for example that of a reverse proxy.\n"
            '# extra_origins = ["https://gate.example.com"]\n\n'
            f'[control]\nhost = "{config.control.host}"\nport = {config.control.port}\n\n'
            f'[mcp]\nhost = "{config.mcp.host}"\nport = {config.mcp.port}\n\n'
            "# Use your own certificate instead of the generated one.\n"
            '# [tls]\n# cert = "/etc/nestyx-gate/tls/custom.crt"\n# key = "/etc/nestyx-gate/tls/custom.key"\n'
        )
        _write(settings, text.encode(), 0o644)
        print(f"created {settings}")
        config = dataclasses.replace(config, public_hosts=tuple(names))
    root = os.geteuid() == 0
    config.state_dir.mkdir(mode=0o755, parents=True, exist_ok=True)
    for role, path in (("control", config.control_db.parent), ("executor", config.vault_db.parent)):
        path.mkdir(mode=0o700, exist_ok=True)
        if root:
            shutil.chown(path, getattr(config.users, role), getattr(config.users, role))
        path.chmod(0o700)
    if not config.master_key.exists():
        if config.vault_db.exists():
            raise AdminError(
                f"{config.master_key} is missing but the vault exists. Restore the key from a backup; "
                "a new key cannot decrypt the existing credentials."
            )
        _write(config.master_key, (Keyring.new_line() + "\n").encode(), 0o400, owner=config.users.executor)
        print(f"created {config.master_key}")
    if not config.tls_cert and not config.cert.exists():
        issue_certificate(config)
        print(f"created {config.cert}")


def _set_public_hosts(hosts: list[str]) -> tuple[str, ...]:
    """Replace the names in gate.toml and keep the rest of the file as it is."""
    settings = Path(os.environ.get("NESTYX_GATE_CONFIG", DEFAULT_CONFIG))
    names = tuple(dict.fromkeys([*hosts, "localhost", "127.0.0.1"]))
    line = f"public_hosts = [{', '.join(json.dumps(n) for n in names)}]"
    text, count = re.subn(
        r"^public_hosts\s*=\s*\[[^\]]*\]", lambda _: line, settings.read_text(), count=1, flags=re.MULTILINE
    )
    _write(settings, (text if count else f"{line}\n\n{text}").encode(), 0o644)
    print(f"updated public_hosts in {settings}")
    return names


def renew_tls(config: Config, hosts: list[str] | None = None) -> None:
    if config.tls_cert:
        raise AdminError("gate.toml points to your own certificate; renew that one instead.")
    if hosts:
        config = dataclasses.replace(config, public_hosts=_set_public_hosts(hosts))
    issue_certificate(config)
    print("New certificate issued by the same CA. Restart nestyx-gate.target to use it.")


# -- databases ----------------------------------------------------------------


def migrate(config: Config) -> None:
    from .control.db import migrate as run

    with acting_as(config.users.control):
        before, after = run(config.control_db)
    print(f"database version {after}" + (f" (was {before})" if before != after else ", nothing to do"))


def setup_token(config: Config) -> None:
    from .control.db import Database
    from .control.security import digest

    with acting_as(config.users.control):
        db = Database(config.control_db)
        try:
            if db.value("SELECT count(*) FROM users"):
                raise AdminError(
                    "An administrator already exists. Use: nestyx-gate admin reset-password USER"
                )
            token = secrets.token_urlsafe(24)
            db.set_setting("setup_token_hash", digest(token))
        finally:
            db.close()
    print(
        f"Open https://{config.public_hosts[0]}:{config.control.port} and enter this one-time setup token:\n"
    )
    print(f"    {token}\n")


def reset_password(config: Config, username: str) -> None:
    from .common.errors import GateError
    from .control.audit import Actor, Audit
    from .control.db import Database
    from .control.security import check_password_strength, hash_password_now

    password = _secret("New password: ", confirm=True)
    try:
        check_password_strength(password, username)
    except GateError as exc:
        raise AdminError(exc.message) from None
    with acting_as(config.users.control):
        db = Database(config.control_db)
        try:
            user = db.one("SELECT * FROM users WHERE username=?", username)
            if user is None:
                raise AdminError(f"No user named {username!r}.")
            db.update("users", user["id"], {"password_hash": hash_password_now(password), "disabled": 0})
            db.run("DELETE FROM web_sessions WHERE user_id=?", user["id"])
            Audit(db, lambda _: None).record(
                Actor("system", None, "command line"),
                "user.password_reset",
                target=("user", user["id"], username),
            )
        finally:
            db.close()
    print("Password changed; all sessions of this user were signed out.")


def rotate_key(config: Config) -> None:
    from .executor.vault import Keyring, LocalVault

    if _running(config, "executor"):
        raise AdminError("Stop the executor first: systemctl stop nestyx-gate-executor")
    owner = config.users.executor
    old_lines = [line for line in config.master_key.read_text().splitlines() if line.strip()]
    new_line = Keyring.new_line()
    # Both keys are on disk until every secret is wrapped with the new one, so an
    # interruption at any point leaves a readable vault.
    _write(config.master_key, "\n".join([new_line, *old_lines, ""]).encode(), 0o400, owner=owner)
    with acting_as(owner):
        vault = LocalVault(config.vault_db, Keyring.load(config.master_key))
        try:
            count = vault.rewrap()
            vault.verify()
        finally:
            vault.close()
    _write(config.master_key, f"{new_line}\n".encode(), 0o400, owner=owner)
    print(f"Master key rotated, {count} credential(s) re-wrapped. Create a new backup now.")


# -- backup -------------------------------------------------------------------


def _secret(prompt: str, confirm: bool = False, file: Path | None = None) -> str:
    if file:
        return file.read_text().rstrip("\n")
    if not sys.stdin.isatty():
        return sys.stdin.readline().rstrip("\n")
    value = getpass.getpass(prompt)
    if confirm and getpass.getpass("Repeat: ") != value:
        raise AdminError("The entries do not match.")
    return value


def _derive(passphrase: str, salt: bytes) -> AESGCM:
    return AESGCM(Scrypt(salt=salt, length=32, n=2**17, r=8, p=1).derive(passphrase.encode()))


def _snapshot(path: Path) -> bytes:
    with (
        contextlib.closing(sqlite3.connect(path)) as source,
        contextlib.closing(sqlite3.connect(":memory:")) as copy,
    ):
        source.backup(copy)
        # The copy must open without a write-ahead log next to it.
        copy.execute("PRAGMA journal_mode=DELETE")
        return copy.serialize()


def _backup_files(config: Config) -> dict[str, tuple[Path, int, str | None]]:
    """Archive name -> (path, mode, owner)."""
    tls = config.config_dir / "tls"
    return {
        "gate.toml": (Path(os.environ.get("NESTYX_GATE_CONFIG", DEFAULT_CONFIG)), 0o644, None),
        "master.key": (config.master_key, 0o400, config.users.executor),
        "tls/ca.crt": (tls / "ca.crt", 0o644, None),
        "tls/ca.key": (tls / "ca.key", 0o400, None),
        "tls/server.crt": (tls / "server.crt", 0o644, None),
        "tls/server.key": (tls / "server.key", 0o440, None),
    }


def create_backup(config: Config, destination: Path, passphrase_file: Path | None) -> None:
    if destination.exists():
        raise AdminError(f"{destination} already exists.")
    passphrase = _secret("Backup passphrase: ", confirm=True, file=passphrase_file)
    if len(passphrase) < 12:
        raise AdminError("Use a passphrase of at least 12 characters. It protects every credential.")
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:

        def add(name: str, data: bytes) -> None:
            info = tarfile.TarInfo(name)
            info.size, info.mtime, info.mode = len(data), int(time.time()), 0o600
            tar.addfile(info, io.BytesIO(data))

        manifest = {"version": __version__, "created_at": time.time(), "host": config.public_hosts[0]}
        add("manifest.json", json.dumps(manifest).encode())
        with acting_as(config.users.control):
            control = _snapshot(config.control_db)
        with acting_as(config.users.executor):
            vault = _snapshot(config.vault_db)
        add("control.db", control)
        add("vault.db", vault)
        for name, (path, _, _) in _backup_files(config).items():
            if path.exists():
                add(name, path.read_bytes())
    salt, nonce = os.urandom(16), os.urandom(12)
    sealed = _derive(passphrase, salt).encrypt(nonce, buffer.getvalue(), MAGIC + salt)
    _write(destination, MAGIC + salt + nonce + sealed, 0o600)
    print(f"Backup written to {destination}. Without the passphrase it cannot be restored.")


def open_backup(source: Path, passphrase: str) -> dict[str, bytes]:
    data = source.read_bytes()
    if not data.startswith(MAGIC):
        raise AdminError("This is not a Nestyx Gate backup.")
    offset = len(MAGIC)
    salt, nonce, sealed = data[offset : offset + 16], data[offset + 16 : offset + 28], data[offset + 28 :]
    try:
        plain = _derive(passphrase, salt).decrypt(nonce, sealed, MAGIC + salt)
    except InvalidTag:
        raise AdminError("The passphrase is wrong or the file is damaged.") from None
    files: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(plain), mode="r:gz") as tar:
        for member in tar:
            handle = tar.extractfile(member)
            if handle and member.isreg():
                files[member.name] = handle.read()
    return files


def restore_backup(config: Config, source: Path, passphrase_file: Path | None, keep_config: bool) -> None:
    from .control.db import migrate as run
    from .executor.vault import Keyring, LocalVault

    if any(_running(config, name) for name in ("agent", "executor")):
        raise AdminError("Stop the gateway first: systemctl stop nestyx-gate.target")
    files = open_backup(source, _secret("Backup passphrase: ", file=passphrase_file))
    missing = {"manifest.json", "control.db", "vault.db", "master.key"} - set(files)
    if missing:
        raise AdminError(f"The backup is incomplete: {', '.join(sorted(missing))}.")
    stamp = int(time.time())
    kept: list[tuple[Path, Path]] = []
    written: list[Path] = []

    def replace(path: Path, data: bytes, mode: int, owner: str | None, group: str | None = None) -> None:
        # After a crash the latest changes are only in the -wal file. SQLite finds
        # it by name, so all parts keep the same relation under the new name.
        for suffix in ("", "-wal", "-shm"):
            part = path.with_name(path.name + suffix)
            if part.exists():
                previous = path.with_name(f"{path.name}.before-restore-{stamp}{suffix}")
                part.replace(previous)
                kept.append((part, previous))
        written.append(path)
        _write(path, data, mode, owner=owner, group=group or owner)

    try:
        replace(config.control_db, files["control.db"], 0o600, config.users.control)
        replace(config.vault_db, files["vault.db"], 0o600, config.users.executor)
        for name, (path, mode, owner) in _backup_files(config).items():
            if name not in files or (keep_config and name != "master.key"):
                continue
            path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
            group = "nestyx-tls" if name == "tls/server.key" and os.geteuid() == 0 else None
            replace(path, files[name], mode, owner, group)
        with acting_as(config.users.control):
            run(config.control_db)
        with acting_as(config.users.executor):
            vault = LocalVault(config.vault_db, Keyring.load(config.master_key))
            try:
                count = vault.verify()
            finally:
                vault.close()
    except BaseException:
        for path in written:
            for suffix in ("", "-wal", "-shm"):
                path.with_name(path.name + suffix).unlink(missing_ok=True)
        for path, previous in reversed(kept):
            previous.replace(path)
        raise
    print(
        f"Restored. {count} credential(s) decrypted successfully. Start with: systemctl start nestyx-gate.target"
    )
    if kept:
        print(f"The previous files were kept with the suffix .before-restore-{stamp}; delete them when done.")


# -- doctor -------------------------------------------------------------------


def doctor(config: Config) -> int:
    failures = 0

    def check(title: str, test: Callable[[], str | None], remedy: str) -> None:
        nonlocal failures
        try:
            problem = test()
        except Exception as exc:
            problem = f"{type(exc).__name__}: {exc}"
        if problem:
            failures += 1
            print(f"FAIL  {title}: {problem}\n      {remedy}")
        else:
            print(f"ok    {title}")

    def private(path: Path, owner: str) -> Callable[[], str | None]:
        def test() -> str | None:
            info = path.stat()
            if info.st_mode & 0o077:
                return f"{path} is accessible to other users"
            expected = pwd.getpwnam(owner).pw_uid if os.geteuid() == 0 else info.st_uid
            return None if info.st_uid == expected else f"{path} belongs to the wrong user"

        return test

    def tool(name: str) -> Callable[[], str | None]:
        return lambda: None if shutil.which(name, path="/usr/sbin:/usr/bin:/sbin:/bin") else "not installed"

    def certificate() -> str | None:
        loaded = x509.load_pem_x509_certificate(config.cert.read_bytes())
        left = loaded.not_valid_after_utc - datetime.datetime.now(datetime.UTC)
        return None if left.days > 14 else f"expires in {left.days} days"

    def tunnel_support(kind: str) -> Callable[[], str | None]:
        def test() -> str | None:
            if os.geteuid() != 0:
                return "run doctor as root to test this"
            name = f"ngtdoc{secrets.token_hex(3)}"
            add = ["ip", "link", "add", "dev", name, "type", "wireguard"]
            if kind == "tun":
                add = ["ip", "tuntap", "add", "dev", name, "mode", "tun"]
            done = subprocess.run(add, capture_output=True, text=True, check=False)
            subprocess.run(["ip", "link", "del", "dev", name], capture_output=True, check=False)
            return None if done.returncode == 0 else done.stderr.strip()[:200]

        return test

    print(f"Nestyx Gate {__version__}\n")
    check(
        "master key permissions",
        private(config.master_key, config.users.executor),
        "chmod 0400, chown nestyx-exec",
    )
    check(
        "control database permissions",
        private(config.control_db, config.users.control),
        "Run: nestyx-gate migrate",
    )
    check(
        "vault permissions",
        private(config.vault_db, config.users.executor),
        "Start nestyx-gate-executor once.",
    )
    check("certificate", certificate, "Run: nestyx-gate tls renew")
    for name in ("ip", "wg", "nft", "nsenter", "openvpn"):
        check(
            f"tool {name}", tool(name), "Install wireguard-tools, openvpn, nftables, iproute2 and util-linux."
        )
    check("WireGuard support", tunnel_support("wireguard"), "Load the 'wireguard' kernel module on the host.")
    check("TUN support", tunnel_support("tun"), "Make /dev/net/tun available, see docs/proxmox.md for LXC.")
    for name in ("netd", "executor", "agent"):
        socket_name = name
        check(
            f"service socket {name}",
            lambda socket_name=socket_name: None if _running(config, socket_name) else "not listening",  # type: ignore[misc]
            "See: journalctl -u 'nestyx-gate-*' -n 50",
        )
    print(f"\n{failures} problem(s) found." if failures else "\nEverything looks good.")
    return 1 if failures else 0

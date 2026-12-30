"""Vault, database, backup and administrative commands."""

from __future__ import annotations

import json
import os
import pwd
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from nestyx_gate import admin
from nestyx_gate.common.config import Config, Users, load
from nestyx_gate.common.errors import GateError
from nestyx_gate.control import db as control_db
from nestyx_gate.control.audit import SYSTEM, Audit
from nestyx_gate.control.db import Database
from nestyx_gate.control.security import (
    check_password_strength,
    hash_password_now,
    new_agent_token,
    verify_password,
)
from nestyx_gate.executor.vault import Keyring, KeyringError, LocalVault

SECRET = {"password": "synthetic-secret-value"}


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Config:
    me = pwd.getpwuid(os.geteuid()).pw_name
    monkeypatch.setenv("NESTYX_GATE_CONFIG", str(tmp_path / "etc" / "gate.toml"))
    if os.geteuid() == 0:
        pytest.importorskip("grp").getgrnam("nestyx-tls")
    return Config(
        public_hosts=("gate.example.com", "192.0.2.10"),
        config_dir=tmp_path / "etc",
        state_dir=tmp_path / "var",
        run_dir=tmp_path / "run",
        users=Users(me, me, me, me),
    )


@pytest.fixture
def ready(config: Config, capsys: pytest.CaptureFixture[str]) -> Config:
    admin.init(config, ["gate.example.com"])
    admin.migrate(config)
    capsys.readouterr()
    return config


def vault(config: Config) -> LocalVault:
    return LocalVault(config.vault_db, Keyring.load(config.master_key))


# -- vault --------------------------------------------------------------------


def test_vault_round_trip_and_ciphertext_only_on_disk(ready: Config) -> None:
    store = vault(ready)
    secret_id = store.put("ssh_password", SECRET, {"note": "public"})
    assert store.open(secret_id, "ssh_password") == SECRET
    store.close()
    for file in ready.vault_db.parent.iterdir():
        assert b"synthetic-secret-value" not in file.read_bytes()
        assert file.stat().st_mode & 0o077 == 0


def test_vault_rejects_tampering(ready: Config) -> None:
    store = vault(ready)
    first, second = (
        store.put("ssh_password", SECRET, {}),
        store.put("ssh_password", {"password": "other"}, {}),
    )
    with pytest.raises(GateError):
        store.open(first, "ssh_key")
    with sqlite3.connect(ready.vault_db) as raw:
        # Give the first entry the ciphertext and key of the second.
        raw.execute(
            "UPDATE secrets SET wrapped_key=(SELECT wrapped_key FROM secrets WHERE id=?),"
            " ciphertext=(SELECT ciphertext FROM secrets WHERE id=?) WHERE id=?",
            (second, second, first),
        )
    with pytest.raises(GateError) as caught:
        store.open(first, "ssh_password")
    assert caught.value.code == "vault_unreadable"


def test_vault_needs_the_right_key(ready: Config, tmp_path: Path) -> None:
    store = vault(ready)
    secret_id = store.put("ssh_password", SECRET, {})
    store.close()
    other = tmp_path / "other.key"
    other.write_text(Keyring.new_line())
    other.chmod(0o400)
    with pytest.raises(GateError):
        LocalVault(ready.vault_db, Keyring.load(other)).open(secret_id, "ssh_password")
    other.chmod(0o440)
    with pytest.raises(KeyringError):
        Keyring.load(other)


def test_master_key_rotation(ready: Config) -> None:
    store = vault(ready)
    secret_id = store.put("ssh_password", SECRET, {})
    store.close()
    old = ready.master_key.read_text()
    admin.rotate_key(ready)
    new = ready.master_key.read_text()
    assert old.strip() not in new
    assert len(new.splitlines()) == 1
    store = vault(ready)
    assert store.open(secret_id, "ssh_password") == SECRET
    assert store.status()["awaiting_rotation"] == 0


def test_new_master_key_is_on_the_disk_before_it_is_used(
    ready: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """File and directory: the vault may be on another file system, which orders nothing."""
    synced: list[Path] = []
    before: list[Path] = []
    fsync, rewrap = os.fsync, LocalVault.rewrap

    def recording_fsync(descriptor: int) -> None:
        synced.append(Path(f"/proc/self/fd/{descriptor}").readlink())
        fsync(descriptor)

    def recording_rewrap(self: LocalVault) -> int:
        before.extend(synced)
        return rewrap(self)

    monkeypatch.setattr(os, "fsync", recording_fsync)
    monkeypatch.setattr(LocalVault, "rewrap", recording_rewrap)
    admin.rotate_key(ready)
    assert before[-2].name.startswith(".master.key.")
    assert before[-1] == ready.master_key.parent


def test_interrupted_rotation_stays_readable(ready: Config) -> None:
    """The new key is stored next to the old one before anything is re-wrapped."""
    store = vault(ready)
    secret_id = store.put("ssh_password", SECRET, {})
    store.close()
    both = f"{Keyring.new_line()}\n{ready.master_key.read_text()}"
    ready.master_key.chmod(0o600)
    ready.master_key.write_text(both)
    store = vault(ready)
    assert store.open(secret_id, "ssh_password") == SECRET
    store.close()
    admin.rotate_key(ready)
    assert vault(ready).open(secret_id, "ssh_password") == SECRET


# -- init and backup ----------------------------------------------------------


def test_init_is_repeatable(ready: Config) -> None:
    files = {p: p.read_bytes() for p in ready.config_dir.rglob("*") if p.is_file()}
    assert {p.name for p in files} >= {
        "gate.toml",
        "master.key",
        "ca.crt",
        "ca.key",
        "server.crt",
        "server.key",
    }
    admin.init(ready, ["changed.example.com"])
    assert files == {p: p.read_bytes() for p in ready.config_dir.rglob("*") if p.is_file()}


def test_init_never_replaces_a_lost_master_key(ready: Config) -> None:
    vault(ready).close()
    ready.master_key.unlink()
    with pytest.raises(admin.AdminError, match="Restore the key"):
        admin.init(ready, [])
    assert not ready.master_key.exists()


def test_default_names_of_this_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    # What ip prints with a filter: links and addresses that do not match are empty objects.
    listing = [
        {},
        {
            "ifname": "eth0",
            "addr_info": [{"local": "192.0.2.10"}, {}, {"local": "2001:db8::a", "temporary": True}],
        },
    ]
    done = subprocess.CompletedProcess([], 0, stdout=json.dumps(listing).encode())
    monkeypatch.setattr(admin.subprocess, "run", lambda *_, **__: done)
    names = admin.default_hosts()
    assert "192.0.2.10" in names
    assert None not in names
    assert "2001:db8::a" not in names


def test_certificate_covers_all_hosts(ready: Config) -> None:
    from cryptography import x509

    chain = x509.load_pem_x509_certificates(ready.cert.read_bytes())
    names = chain[0].extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert names.get_values_for_type(x509.DNSName) == ["gate.example.com", "localhost"]
    chain[0].verify_directly_issued_by(chain[1])
    before = ready.ca_cert.read_bytes()
    settings = ready.config_dir / "gate.toml"
    settings.write_text(settings.read_text() + "\n# my note\n")
    admin.renew_tls(ready, ["new.example.com"])
    assert load(settings).public_hosts == ("new.example.com", "localhost", "127.0.0.1")
    assert settings.read_text().endswith("# my note\n")
    renewed = x509.load_pem_x509_certificate(ready.cert.read_bytes())
    names = renewed.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert "new.example.com" in names.get_values_for_type(x509.DNSName)
    assert ready.ca_cert.read_bytes() == before


def test_backup_and_restore(ready: Config, tmp_path: Path) -> None:
    store = vault(ready)
    secret_id = store.put("ssh_password", SECRET, {})
    store.close()
    database = Database(ready.control_db)
    database.set_setting("marker", "before")
    database.close()
    phrase = tmp_path / "phrase"
    phrase.write_text("a long enough passphrase\n")
    file = tmp_path / "gate.backup"
    admin.create_backup(ready, file, phrase)
    data = file.read_bytes()
    assert file.stat().st_mode & 0o077 == 0
    assert b"synthetic" not in data and b"PRIVATE KEY" not in data and b"SQLite" not in data
    with pytest.raises(admin.AdminError, match="already exists"):
        admin.create_backup(ready, file, phrase)

    database = Database(ready.control_db)
    database.set_setting("marker", "after")
    database.close()
    for path in ready.vault_db.parent.glob("vault.db*"):
        path.unlink()
    ready.master_key.unlink()
    admin.restore_backup(ready, file, phrase, keep_config=False)
    database = Database(ready.control_db)
    assert database.setting("marker") == "before"
    database.close()
    assert vault(ready).open(secret_id, "ssh_password") == SECRET


def test_failed_restore_keeps_changes_that_only_the_wal_has(
    ready: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vault(ready).close()
    phrase = tmp_path / "phrase"
    phrase.write_text("a long enough passphrase\n")
    file = tmp_path / "gate.backup"
    admin.create_backup(ready, file, phrase)
    # A process that dies leaves its last changes in the -wal file.
    script = (
        "import os, sys; from pathlib import Path; from nestyx_gate.control.db import Database;"
        "Database(Path(sys.argv[1])).set_setting('marker', 'latest'); os._exit(0)"
    )
    subprocess.run([sys.executable, "-c", script, str(ready.control_db)], check=True)
    assert ready.control_db.with_name("control.db-wal").stat().st_size

    def broken(_: Path) -> None:
        raise RuntimeError("synthetic failure")

    with monkeypatch.context() as patch:
        patch.setattr(control_db, "migrate", broken)
        with pytest.raises(RuntimeError, match="synthetic"):
            admin.restore_backup(ready, file, phrase, keep_config=False)
    database = Database(ready.control_db)
    assert database.setting("marker") == "latest"
    database.close()


def test_restore_refuses_and_changes_nothing(ready: Config, tmp_path: Path) -> None:
    vault(ready).close()
    phrase, wrong = tmp_path / "phrase", tmp_path / "wrong"
    phrase.write_text("a long enough passphrase\n")
    wrong.write_text("another long passphrase\n")
    file = tmp_path / "gate.backup"
    admin.create_backup(ready, file, phrase)
    state = {p: p.read_bytes() for p in ready.config_dir.rglob("*") if p.is_file()}
    with pytest.raises(admin.AdminError, match="passphrase is wrong"):
        admin.restore_backup(ready, file, wrong, keep_config=False)
    data = bytearray(file.read_bytes())
    data[-50] ^= 1
    damaged = tmp_path / "damaged"
    damaged.write_bytes(data)
    with pytest.raises(admin.AdminError):
        admin.restore_backup(ready, damaged, phrase, keep_config=False)
    assert state == {p: p.read_bytes() for p in ready.config_dir.rglob("*") if p.is_file()}


# -- control database ---------------------------------------------------------


def test_migration_keeps_a_copy_and_refuses_newer_databases(
    ready: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert control_db.migrate(ready.control_db) == (1, 1)
    steps = control_db.migrations()
    monkeypatch.setattr(
        control_db, "migrations", lambda: [*steps, (2, "x", "CREATE TABLE extra (a) STRICT;")]
    )
    with pytest.raises(sqlite3.Error):
        # STRICT tables need column types: the step fails as a whole.
        control_db.migrate(ready.control_db)
    with sqlite3.connect(ready.control_db) as raw:
        assert raw.execute("PRAGMA user_version").fetchone() == (1,)
    monkeypatch.setattr(control_db, "migrations", lambda: [*steps, (2, "x", "CREATE TABLE extra (a TEXT);")])
    assert control_db.migrate(ready.control_db) == (1, 2)
    assert list(ready.control_db.parent.glob("*.bak"))
    monkeypatch.setattr(control_db, "migrations", lambda: steps)
    with pytest.raises(RuntimeError, match="newer release"):
        control_db.migrate(ready.control_db)


def test_audit_chain(ready: Config) -> None:
    database = Database(ready.control_db)
    audit = Audit(database, lambda _: None)
    for number in range(5):
        audit.record(SYSTEM, "test.event", number=number)
    assert audit.verify()["ok"]
    database.run("DELETE FROM audit WHERE seq=3")
    checked = audit.verify()
    assert not checked["ok"]
    assert checked["broken_at"] == 4


async def test_passwords() -> None:
    hashed = hash_password_now("correct-horse-battery-42")
    assert hashed.startswith("$argon2id$")
    assert await verify_password(hashed, "correct-horse-battery-42")
    assert not await verify_password(hashed, "correct-horse-battery-43")
    assert not await verify_password(None, "x")
    for weak in ("short", "aaaaaaaaaaaaaaaa", "administrator"):
        with pytest.raises(GateError):
            check_password_strength(weak, "administrator")


def test_agent_tokens_are_random_and_stored_as_hash() -> None:
    first, second = new_agent_token(), new_agent_token()
    assert first[1] != second[1]
    assert first[1].startswith(f"ngt_{first[0]}_")
    assert first[1] not in first[2]
    assert len(first[1].split("_", 2)[2]) >= 43

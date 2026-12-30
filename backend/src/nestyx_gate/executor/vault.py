"""Encrypted secret storage with envelope encryption.

master key -> HKDF -> key-encryption key -> wraps one data key per secret.
Everything is AES-256-GCM from pyca/cryptography. The secret id, kind and key id
are authenticated, so rows cannot be swapped or relabelled.
"""

from __future__ import annotations

import base64
import json
import os
import re
import secrets
import sqlite3
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from ..common.errors import GateError, not_found

Json = dict[str, Any]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS secrets (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  key_id TEXT NOT NULL,
  wrapped_key BLOB NOT NULL,
  ciphertext BLOB NOT NULL,
  public TEXT NOT NULL,
  created_at REAL NOT NULL
) STRICT;
"""


class SecretProvider(Protocol):
    """What the executor needs from a secret backend.

    The local vault is the only implementation today. OpenBao or HashiCorp Vault
    would implement the same four methods.
    """

    def put(self, kind: str, payload: Json, public: Json) -> str: ...
    def open(self, secret_id: str, kind: str) -> Json: ...
    def delete(self, secret_id: str) -> None: ...
    def describe(self, secret_ids: Iterable[str]) -> dict[str, Json]: ...


class KeyringError(Exception):
    pass


class Keyring:
    """Master keys read from a file: ``<key id> <base64>`` per line, newest first."""

    def __init__(self, keys: dict[str, bytes]) -> None:
        if not keys:
            raise KeyringError("the master key file is empty")
        self.keys = keys
        self.active = next(iter(keys))

    @staticmethod
    def new_line() -> str:
        return f"{secrets.token_hex(4)} {base64.b64encode(os.urandom(32)).decode()}"

    @classmethod
    def load(cls, path: Path) -> Keyring:
        mode = path.stat().st_mode
        if mode & 0o077:
            raise KeyringError(f"{path} is accessible to other users; run: chmod 0400 {path}")
        keys: dict[str, bytes] = {}
        for line in path.read_text().splitlines():
            if not line.strip():
                continue
            key_id, _, encoded = line.strip().partition(" ")
            raw = base64.b64decode(encoded, validate=True)
            if not re.fullmatch(r"[0-9a-f]{8}", key_id) or len(raw) != 32:
                raise KeyringError("the master key file is malformed")
            keys[key_id] = raw
        return cls(keys)

    def kek(self, key_id: str) -> AESGCM:
        master = self.keys.get(key_id)
        if master is None:
            raise KeyringError(f"master key {key_id} is not in the keyring")
        info = b"nestyx-gate/kek/v1/" + key_id.encode()
        return AESGCM(HKDF(algorithm=SHA256(), length=32, salt=None, info=info).derive(master))


def _seal(cipher: AESGCM, plaintext: bytes, aad: bytes) -> bytes:
    nonce = os.urandom(12)
    return nonce + cipher.encrypt(nonce, plaintext, aad)


def _unseal(cipher: AESGCM, sealed: bytes, aad: bytes) -> bytes:
    return cipher.decrypt(sealed[:12], sealed[12:], aad)


class LocalVault:
    def __init__(self, db_path: Path, keyring: Keyring) -> None:
        self._keyring = keyring
        old_umask = os.umask(0o077)
        try:
            self._db = sqlite3.connect(db_path, isolation_level=None, check_same_thread=False)
        finally:
            os.umask(old_umask)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.execute("PRAGMA secure_delete=ON")
        self._db.executescript(_SCHEMA)

    @staticmethod
    def _aad(secret_id: str, kind: str, key_id: str = "") -> bytes:
        return json.dumps(["nestyx-gate/v1", secret_id, kind, key_id]).encode()

    def put(self, kind: str, payload: Json, public: Json) -> str:
        secret_id = f"sec_{secrets.token_hex(12)}"
        key_id = self._keyring.active
        data_key = AESGCM.generate_key(256)
        wrapped = _seal(self._keyring.kek(key_id), data_key, self._aad(secret_id, kind, key_id))
        ciphertext = _seal(AESGCM(data_key), json.dumps(payload).encode(), self._aad(secret_id, kind))
        self._db.execute(
            "INSERT INTO secrets VALUES (?,?,?,?,?,?,?)",
            (secret_id, kind, key_id, wrapped, ciphertext, json.dumps(public), time.time()),
        )
        return secret_id

    def open(self, secret_id: str, kind: str) -> Json:
        row = self._db.execute(
            "SELECT kind, key_id, wrapped_key, ciphertext FROM secrets WHERE id=?", (secret_id,)
        ).fetchone()
        if row is None or row[0] != kind:
            raise not_found("credential")
        try:
            data_key = _unseal(self._keyring.kek(row[1]), row[2], self._aad(secret_id, kind, row[1]))
            payload = json.loads(_unseal(AESGCM(data_key), row[3], self._aad(secret_id, kind)))
        except (InvalidTag, KeyringError):
            raise GateError(
                "vault_unreadable",
                "The credential cannot be decrypted. The master key does not match this database.",
                500,
            ) from None
        assert isinstance(payload, dict)
        return payload

    def delete(self, secret_id: str) -> None:
        self._db.execute("DELETE FROM secrets WHERE id=?", (secret_id,))
        self._db.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def describe(self, secret_ids: Iterable[str]) -> dict[str, Json]:
        found: dict[str, Json] = {}
        for secret_id in secret_ids:
            row = self._db.execute(
                "SELECT kind, public, created_at FROM secrets WHERE id=?", (secret_id,)
            ).fetchone()
            if row:
                found[secret_id] = {"kind": row[0], "created_at": row[2], **json.loads(row[1])}
        return found

    def status(self) -> Json:
        count = self._db.execute("SELECT count(*) FROM secrets").fetchone()[0]
        stale = self._db.execute(
            "SELECT count(*) FROM secrets WHERE key_id<>?", (self._keyring.active,)
        ).fetchone()[0]
        return {"secrets": count, "awaiting_rotation": stale, "cipher": "AES-256-GCM"}

    def rewrap(self) -> int:
        """Wrap every data key with the active master key. All or nothing."""
        active = self._keyring.active
        kek = self._keyring.kek(active)
        rows = self._db.execute(
            "SELECT id, kind, key_id, wrapped_key FROM secrets WHERE key_id<>?", (active,)
        ).fetchall()
        self._db.execute("BEGIN IMMEDIATE")
        try:
            for secret_id, kind, key_id, wrapped in rows:
                data_key = _unseal(self._keyring.kek(key_id), wrapped, self._aad(secret_id, kind, key_id))
                self._db.execute(
                    "UPDATE secrets SET key_id=?, wrapped_key=? WHERE id=?",
                    (active, _seal(kek, data_key, self._aad(secret_id, kind, active)), secret_id),
                )
            self._db.execute("COMMIT")
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        return len(rows)

    def verify(self) -> int:
        """Decrypt every secret; used after restore and rotation."""
        rows = self._db.execute("SELECT id, kind FROM secrets").fetchall()
        for secret_id, kind in rows:
            self.open(secret_id, kind)
        return len(rows)

    def close(self) -> None:
        self._db.close()

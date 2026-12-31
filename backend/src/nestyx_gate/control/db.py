"""SQLite access and migrations.

One connection, used only from the event loop thread. Statements are short, so
running them inline is simpler and safer than sharing a pool. SQLite refuses calls
from any other thread: two of them in one connection could mix up their results.

Nothing in the gateway may open the database file other than through SQLite. Closing
such a file drops the locks of the whole process, and SQLite relies on them.
"""

from __future__ import annotations

import contextlib
import json
import re
import secrets
import sqlite3
import time
from collections.abc import Iterator
from importlib import resources
from pathlib import Path
from typing import Any

Row = dict[str, Any]

#: Columns stored as JSON text.
JSON_COLUMNS = {
    "public", "findings", "dns", "tags", "host_keys", "directories", "repositories", "last_test",
    "allowed_networks", "rules", "parameters", "steps", "detail",
}  # fmt: skip
BOOL_COLUMNS = {"disabled", "always_on", "login_shell", "generated", "directory_archive"}


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


def _factory(cursor: sqlite3.Cursor, values: tuple[Any, ...]) -> Row:
    row: Row = {}
    for column, value in zip(cursor.description, values, strict=True):
        name = column[0]
        if name in JSON_COLUMNS and isinstance(value, str):
            value = json.loads(value)
        elif name in BOOL_COLUMNS and value is not None:
            value = bool(value)
        row[name] = value
    return row


def _adapt(value: Any) -> Any:
    if isinstance(value, list | dict | tuple):
        return json.dumps(value)
    return value


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._db = sqlite3.connect(path, isolation_level=None, check_same_thread=True)
        self._db.row_factory = _factory
        for pragma in ("journal_mode=WAL", "synchronous=FULL", "foreign_keys=ON", "busy_timeout=5000"):
            self._db.execute(f"PRAGMA {pragma}")

    def close(self) -> None:
        self._db.close()

    def all(self, sql: str, *params: Any) -> list[Row]:
        return self._db.execute(sql, params).fetchall()

    def one(self, sql: str, *params: Any) -> Row | None:
        row: Row | None = self._db.execute(sql, params).fetchone()
        return row

    def value(self, sql: str, *params: Any) -> Any:
        row = self.one(sql, *params)
        return next(iter(row.values())) if row else None

    def run(self, sql: str, *params: Any) -> int:
        return self._db.execute(sql, params).rowcount

    def insert(self, table: str, values: Row) -> None:
        """Table and column names come from code, never from a request."""
        columns = ", ".join(values)
        marks = ", ".join("?" * len(values))
        self._db.execute(
            f"INSERT INTO {table} ({columns}) VALUES ({marks})",  # noqa: S608
            [_adapt(v) for v in values.values()],
        )

    def update(self, table: str, row_id: str, values: Row) -> None:
        if not values:
            return
        assignments = ", ".join(f"{name}=?" for name in values)
        self._db.execute(
            f"UPDATE {table} SET {assignments} WHERE id=?",  # noqa: S608
            [*(_adapt(v) for v in values.values()), row_id],
        )

    @contextlib.contextmanager
    def transaction(self) -> Iterator[None]:
        if self._db.in_transaction:
            yield
            return
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        self._db.execute("COMMIT")

    def setting(self, key: str, default: Any = None) -> Any:
        row = self.one("SELECT value FROM settings WHERE key=?", key)
        return json.loads(row["value"]) if row else default

    def set_setting(self, key: str, value: Any) -> None:
        self.run(
            "INSERT INTO settings VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value=excluded.value",
            key,
            json.dumps(value),
        )


def migrations() -> list[tuple[int, str, str]]:
    found = []
    for item in resources.files(__package__).joinpath("migrations").iterdir():
        match = re.fullmatch(r"(\d{4})_(\w+)\.sql", item.name)
        if match:
            found.append((int(match[1]), match[2], item.read_text(encoding="utf-8")))
    found.sort()
    if [number for number, _, _ in found] != list(range(1, len(found) + 1)):
        raise RuntimeError("migration numbers must be consecutive")
    return found


def migrate(path: Path) -> tuple[int, int]:
    """Bring a database up to date. Returns the versions before and after.

    A copy of the previous database is kept next to it. A database written by a
    newer release is refused rather than guessed at.
    """
    db = sqlite3.connect(path, isolation_level=None)
    try:
        path.chmod(0o600)
        before = int(db.execute("PRAGMA user_version").fetchone()[0])
        steps = migrations()
        latest = steps[-1][0]
        if before > latest:
            raise RuntimeError(
                f"the database has version {before}, but this release only knows version {latest}; "
                "install the newer release or restore a backup"
            )
        if 0 < before < latest:
            backup = path.with_suffix(f".v{before}.{int(time.time())}.bak")
            with contextlib.closing(sqlite3.connect(backup)) as copy:
                backup.chmod(0o600)
                db.backup(copy)
        for number, _, sql in steps[before:]:
            try:
                db.executescript(f"BEGIN IMMEDIATE;\n{sql}\nPRAGMA user_version={number};\nCOMMIT;")
            except sqlite3.Error:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
        return before, latest
    finally:
        db.close()

"""Append-only, hash-chained audit log."""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..common.text import redact_patterns, sanitize
from .db import Database, Row

log = logging.getLogger("nestyx_gate.audit")
GENESIS = "0" * 64


@dataclass(frozen=True)
class Actor:
    type: str  # user, agent, system
    id: str | None
    name: str
    ip: str | None = None


SYSTEM = Actor("system", None, "gateway")


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        return redact_patterns(sanitize(value))[:4000]
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_clean(v) for v in value]
    return value


def _digest(previous: str, record: Row) -> str:
    fields = {k: record[k] for k in sorted(record) if k not in ("seq", "hash", "prev_hash")}
    return hashlib.sha256(f"{previous}\n{json.dumps(fields, sort_keys=True)}".encode()).hexdigest()


class Audit:
    def __init__(self, db: Database, publish: Callable[[dict[str, Any]], None]) -> None:
        self._db = db
        self._publish = publish

    def record(
        self,
        actor: Actor,
        action: str,
        outcome: str = "success",
        target: tuple[str, str | None, str | None] | None = None,
        **detail: Any,
    ) -> None:
        """Write one record. Raises if it cannot be stored: no record, no action."""
        kind, target_id, target_name = target or (None, None, None)
        record: Row = {
            "ts": time.time(),
            "actor_type": actor.type,
            "actor_id": actor.id,
            "actor_name": actor.name,
            "action": action,
            "target_type": kind,
            "target_id": target_id,
            "target_name": target_name,
            "outcome": outcome,
            "ip": actor.ip,
            "detail": _clean({k: v for k, v in detail.items() if v is not None}),
        }
        with self._db.transaction():
            previous = self._db.value("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1") or GENESIS
            record["prev_hash"] = previous
            record["hash"] = _digest(previous, record)
            self._db.insert("audit", record)
        log.info("audit %s actor=%s target=%s outcome=%s", action, actor.name, target_id, outcome)
        self._publish({"type": "audit", "action": action, "outcome": outcome})

    def verify(self) -> dict[str, Any]:
        """Recompute the chain. Retention may remove the oldest records."""
        previous: str | None = None
        checked = 0
        last = 0
        while rows := self._db.all("SELECT * FROM audit WHERE seq > ? ORDER BY seq LIMIT 2000", last):
            for row in rows:
                intact = row["hash"] == _digest(row["prev_hash"], row)
                if not intact or (previous is not None and row["prev_hash"] != previous):
                    return {"ok": False, "checked": checked, "broken_at": row["seq"]}
                previous = row["hash"]
                checked += 1
            last = rows[-1]["seq"]
        return {"ok": True, "checked": checked, "broken_at": None}

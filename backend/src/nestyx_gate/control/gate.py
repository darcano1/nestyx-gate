"""Shared state of the control plane and its link to the executor."""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import logging
import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from ..common.config import Config
from ..common.errors import GateError
from ..common.ipc import Client
from .audit import SYSTEM, Audit
from .db import Database, Row
from .policy import Operation, PolicyEngine

log = logging.getLogger("nestyx_gate.control")
Json = dict[str, Any]

FINAL_STATES = ("succeeded", "failed", "timed_out", "cancelled", "lost")

DEFAULT_SETTINGS: Json = {
    "full_access_enabled": False,
    "requests_per_minute": 120,
    "max_parallel_operations": 8,
    "approval_minutes": 30,
    "session_idle_minutes": 15,
    "session_max_minutes": 480,
    "max_transfer_mb": 512,
    "job_retention_days": 30,
    "audit_retention_days": 365,
}


class EventBus:
    """Fan-out of change notifications to open dashboards."""

    def __init__(self) -> None:
        self._queues: set[asyncio.Queue[Json | None]] = set()

    def publish(self, event: Json) -> None:
        for queue in list(self._queues):
            if queue.full():
                self._queues.discard(queue)
                continue
            queue.put_nowait(event)

    @contextlib.contextmanager
    def subscribe(self) -> Any:
        queue: asyncio.Queue[Json | None] = asyncio.Queue(500)
        self._queues.add(queue)
        try:
            yield queue
        finally:
            self._queues.discard(queue)

    def close(self) -> None:
        for queue in self._queues:
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(None)


@dataclass(eq=False)
class Transfer:
    """A running file operation, so that revocation can interrupt it."""

    agent_id: str
    server_id: str
    operation: Operation | None
    task: asyncio.Task[Any]
    stopped: bool = False

    def stop(self) -> None:
        self.stopped = True
        self.task.cancel()


class Gate:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.db = Database(config.control_db)
        self.bus = EventBus()
        self.audit = Audit(self.db, self.bus.publish)
        self.policy = PolicyEngine(self.db)
        self.executor = Client(config.socket("executor"), "execution worker")
        self.connected = False
        self.vpn_states: dict[str, Json] = {}
        self.transfers: set[Transfer] = set()
        self._tasks: list[asyncio.Task[None]] = []

    # -- settings ------------------------------------------------------------

    def setting(self, key: str) -> Any:
        return self.db.setting(key, DEFAULT_SETTINGS.get(key))

    @property
    def frozen(self) -> bool:
        return bool(self.db.setting("kill_switch", False))

    # -- what the executor needs to know -------------------------------------

    @staticmethod
    def vpn_ref(row: Row) -> Json:
        return {
            "id": row["id"],
            "name": row["name"],
            "kind": row["kind"],
            "secret_id": row["secret_id"],
            "idle_timeout": row["idle_timeout"],
            "always_on": row["always_on"],
            "dns": row["dns"],
        }

    def vpn_for(self, vpn_id: str | None) -> Json | None:
        if vpn_id is None:
            return None
        row = self.db.one("SELECT * FROM vpns WHERE id=?", vpn_id)
        if row is None:
            # Fail closed: never fall back to a direct connection.
            raise GateError("vpn_missing", "The VPN assigned to this server no longer exists.", 409)
        return self.vpn_ref(row)

    def target(self, server: Row) -> Json:
        if server["auth_kind"] == "key":
            secret_id = self.db.value("SELECT secret_id FROM credentials WHERE id=?", server["credential_id"])
        else:
            secret_id = server["password_secret_id"]
        return {
            "server_id": server["id"],
            "host": server["host"],
            "port": server["port"],
            "username": server["username"],
            "platform": server["platform"],
            "login_shell": server["login_shell"],
            "auth": {"kind": server["auth_kind"], "secret_id": secret_id},
            "host_keys": [k["public_key"] for k in server["host_keys"]],
            "vpn": self.vpn_for(server["vpn_id"]),
        }

    # -- lifecycle -----------------------------------------------------------

    async def start(self) -> None:
        self._tasks = [asyncio.create_task(self._link()), asyncio.create_task(self._housekeeping())]

    async def stop(self) -> None:
        self.bus.close()
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self.db.close()

    async def _link(self) -> None:
        """Follow executor events; resynchronise whenever the link is new."""
        while True:
            try:
                async for event, _ in self.executor.stream("events"):
                    if event.get("type") == "ready":
                        await self._synchronise()
                        self.connected = True
                        self.bus.publish({"type": "system"})
                    else:
                        self._on_event(event)
            except GateError:
                pass
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("executor link failed")
            if self.connected:
                self.connected = False
                self.vpn_states.clear()
                log.warning("the execution worker is not reachable")
                self.bus.publish({"type": "system"})
            await asyncio.sleep(1)

    async def _synchronise(self) -> None:
        running = self.db.all(
            "SELECT * FROM executions WHERE state='running' AND kind IN ('job', 'workflow')"
        )
        jobs = []
        for row in running:
            server = self.db.one("SELECT * FROM servers WHERE id=?", row["server_id"])
            if server:
                jobs.append(
                    {
                        "id": row["id"],
                        "kind": "job",
                        "agent_id": row["agent_id"],
                        "target": self.target(server),
                        "timeout": row["timeout"],
                        "started_at": row["started_at"],
                    }
                )
        state = await self.executor.call(
            "sync",
            {
                "frozen": self.frozen,
                "vpns": [self.vpn_ref(v) for v in self.db.all("SELECT * FROM vpns")],
                "jobs": jobs,
            },
        )
        for row in self.db.all(
            "SELECT id, stop_requested FROM executions WHERE state='running' AND stop_requested IS NOT NULL"
        ):
            await self.executor.call("terminate", {"ids": [row["id"]], "reason": row["stop_requested"]})
        if any(row["stop_requested"] for row in running):
            state = await self.executor.call("status")
        self.vpn_states = {v["id"]: v for v in state["vpns"]}
        known = {e["id"]: e for e in state["executions"]}
        for row in self.db.all("SELECT id FROM executions WHERE state='running'"):
            view = known.get(row["id"])
            if view is None:
                self._finish(row["id"], "lost", "gateway_restarted", None, time.time())
            elif view["state"] != "running":
                self._finish(row["id"], view["state"], view["reason"], view["exit_code"], view["finished_at"])

    async def sync_vpns(self) -> None:
        """Tell the executor about added, changed or removed VPNs."""
        if self.connected:
            await self._synchronise()

    def _on_event(self, event: Json) -> None:
        kind = event.get("type")
        if kind == "vpn":
            self.vpn_states[event["id"]] = event
            if event["state"] == "failed":
                name = self.db.value("SELECT name FROM vpns WHERE id=?", event["id"])
                self.audit.record(
                    SYSTEM, "vpn.failed", "failure", ("vpn", event["id"], name), reason=event["reason"]
                )
        elif kind == "execution":
            if event["state"] != "running":
                self._finish(
                    event["id"], event["state"], event["reason"], event["exit_code"], event["finished_at"]
                )
        elif kind == "host_key_mismatch":
            alias = self.db.value("SELECT alias FROM servers WHERE id=?", event["server_id"])
            self.audit.record(
                SYSTEM, "server.host_key_mismatch", "blocked", ("server", event["server_id"], alias)
            )
        self.bus.publish(event)

    def _finish(
        self, execution_id: str, state: str, reason: str | None, exit_code: int | None, at: float | None
    ) -> None:
        row = self.db.one("SELECT * FROM executions WHERE id=? AND state='running'", execution_id)
        if row is None:
            return
        with self.db.transaction():
            self.db.update(
                "executions",
                execution_id,
                {"state": state, "reason": reason, "exit_code": exit_code, "finished_at": at or time.time()},
            )
            self.audit.record(
                SYSTEM,
                f"{row['kind']}.finished",
                state,
                ("server", row["server_id"], row["server_alias"]),
                execution_id=execution_id,
                agent=row["agent_name"],
                exit_code=exit_code,
                reason=reason,
            )

    # -- stopping things -----------------------------------------------------

    async def terminate(
        self,
        reason: str,
        *,
        agent_id: str | None = None,
        server_id: str | None = None,
        ids: list[str] | None = None,
    ) -> list[str]:
        """Stop running work. If the executor is down, it stops as soon as it is back."""
        chosen = [
            row["id"]
            for row in self.db.all("SELECT id, agent_id, server_id FROM executions WHERE state='running'")
            if (agent_id is None or row["agent_id"] == agent_id)
            and (server_id is None or row["server_id"] == server_id)
            and (ids is None or row["id"] in ids)
        ]
        with self.db.transaction():
            for execution_id in chosen:
                self.db.update("executions", execution_id, {"stop_requested": reason})
        if ids is None:
            for item in list(self.transfers):
                if agent_id in (None, item.agent_id) and server_id in (None, item.server_id):
                    item.stop()
        selection = {"agent_id": agent_id, "server_id": server_id, "ids": ids, "reason": reason}
        try:
            await self.executor.call("terminate", selection)
        except GateError as exc:
            if exc.code != "component_unavailable":
                raise
        return chosen

    @contextlib.contextmanager
    def transfer(self, agent_id: str, server_id: str, operation: Operation | None = None) -> Iterator[None]:
        task, limit = asyncio.current_task(), self.setting("max_parallel_operations")
        assert task
        if sum(t.agent_id == agent_id for t in self.transfers) >= limit:
            raise GateError(
                "too_many_operations", f"You already have {limit} running transfers; that is the limit.", 429
            )
        item = Transfer(agent_id, server_id, operation, task)
        self.transfers.add(item)
        try:
            yield
        except asyncio.CancelledError:
            if not item.stopped:
                raise
            task.uncancel()
            raise GateError("access_revoked", "An administrator stopped this transfer.", 403) from None
        finally:
            self.transfers.discard(item)

    async def enforce_access(self) -> list[str]:
        """After a change of grants, policies or groups: stop what is no longer allowed."""
        lost = []
        for row in self.db.all(
            "SELECT id, kind, agent_id, server_id, timeout FROM executions WHERE state='running'"
        ):
            access = self.policy.effective(row["agent_id"], row["server_id"])
            operation: Operation = row["kind"] if row["kind"] in ("workflow", "session") else "command"
            # Diagnostics are stored as commands; they end by themselves within a minute.
            if access is None or not (access.allows(operation) or row["timeout"] <= 60):
                lost.append(row["id"])
        for item in list(self.transfers):
            access = self.policy.effective(item.agent_id, item.server_id)
            if access is None or (item.operation and not access.allows(item.operation)):
                item.stop()
        if lost:
            await self.terminate("access_revoked", ids=lost)
        return lost

    async def set_kill_switch(self, active: bool) -> bool:
        """Returns whether the executor confirmed. New work is blocked in any case."""
        # Stored first: if the executor is down, it finds both after it starts.
        with self.db.transaction():
            self.db.set_setting("kill_switch", active)
            if active:
                self.db.run("UPDATE executions SET stop_requested='kill_switch' WHERE state='running'")
        self.bus.publish({"type": "system"})
        if active:
            for item in list(self.transfers):
                item.stop()
        try:
            await self.executor.call("freeze" if active else "unfreeze")
        except GateError as exc:
            log.warning("the executor did not confirm the kill switch: %s", exc.code)
            return False
        return True

    # -- housekeeping --------------------------------------------------------

    async def _housekeeping(self) -> None:
        for round_ in itertools.count():
            try:
                await self.enforce_access()  # grants expire
                if round_ % 10 == 0:
                    await self._tidy()
            except Exception:
                log.exception("housekeeping failed")
            await asyncio.sleep(30)

    async def _tidy(self) -> None:
        now = time.time()
        self.db.run(
            "DELETE FROM web_sessions WHERE last_seen_at < ? OR created_at < ?", now - 7200, now - 86400
        )
        self.db.run("UPDATE approvals SET state='expired' WHERE state='pending' AND expires_at < ?", now)
        self.db.run("DELETE FROM tickets WHERE expires_at < ?", now - 86400)
        old = now - self.setting("job_retention_days") * 86400
        ids = [
            r["id"]
            for r in self.db.all(
                "SELECT id FROM executions WHERE state<>'running' AND started_at < ? LIMIT 5000", old
            )
        ]
        if ids:
            with contextlib.suppress(GateError):
                await self.executor.call("exec.purge", {"ids": ids})
                with self.db.transaction():
                    for execution_id in ids:
                        self.db.run("DELETE FROM executions WHERE id=?", execution_id)
        self.db.run("DELETE FROM audit WHERE ts < ?", now - self.setting("audit_retention_days") * 86400)

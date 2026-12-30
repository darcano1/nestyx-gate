"""Overview, approvals, executions, audit, settings and live events."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import time
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse, StreamingResponse

from ... import __version__
from ...common.errors import GateError, not_found
from .. import schemas as s
from ..agent_service import AgentService
from ..db import Row
from ..gate import DEFAULT_SETTINGS
from .deps import Admin, GateDep, Operator, Viewer, active_session, get_service
from .inventory import _one, _refresh_vpns

router = APIRouter(prefix="/api", tags=["operations"])


@router.get("/overview")
async def overview(gate: GateDep, _: Viewer) -> s.Overview:
    db, day = gate.db, time.time() - 86400
    await _refresh_vpns(gate)
    vault = None
    if gate.connected:
        try:
            vault = (await gate.executor.call("status"))["vault"]
        except GateError:
            vault = None
    count = db.value
    return s.Overview(
        version=__version__,
        executor_connected=gate.connected,
        kill_switch=gate.frozen,
        full_access_enabled=gate.policy.full_access_enabled(),
        vault=vault,
        servers=count("SELECT count(*) FROM servers"),
        vpns=count("SELECT count(*) FROM vpns"),
        vpns_up=sum(1 for v in gate.vpn_states.values() if v["state"] == "up"),
        agents=count("SELECT count(*) FROM agents WHERE disabled=0"),
        pending_approvals=count(
            "SELECT count(*) FROM approvals WHERE state='pending' AND expires_at > ?", time.time()
        ),
        running=[
            s.ExecutionOut(**e)
            for e in db.all(
                "SELECT * FROM executions WHERE state='running' ORDER BY started_at DESC LIMIT 20"
            )
        ],
        recent=[
            s.ExecutionOut(**e)
            for e in db.all(
                "SELECT * FROM executions WHERE state<>'running' ORDER BY started_at DESC LIMIT 8"
            )
        ],
        denied_24h=count("SELECT count(*) FROM audit WHERE ts > ? AND outcome IN ('denied', 'blocked')", day),
        operations_24h=count("SELECT count(*) FROM executions WHERE started_at > ?", day),
        expiring_tokens=count(
            "SELECT count(*) FROM agent_tokens WHERE revoked_at IS NULL AND expires_at BETWEEN ? AND ?",
            time.time(),
            time.time() + 7 * 86400,
        ),
        checklist=s.Checklist(
            vpn=bool(count("SELECT count(*) FROM vpns")),
            server=bool(count("SELECT count(*) FROM servers")),
            tested=any((r["last_test"] or {}).get("ok") for r in db.all("SELECT last_test FROM servers")),
            agent=bool(count("SELECT count(*) FROM agent_tokens")),
            grant=bool(count("SELECT count(*) FROM grants")),
            first_call=bool(count("SELECT count(*) FROM agents WHERE last_seen_at IS NOT NULL")),
        ),
    )


# -- approvals ----------------------------------------------------------------

_APPROVALS = """
SELECT p.*, a.name AS agent_name, s.alias AS server_name, u.username AS decided_name
FROM approvals p JOIN agents a ON a.id = p.agent_id JOIN servers s ON s.id = p.server_id
LEFT JOIN users u ON u.id = p.decided_by
"""


def _approval(row: Row) -> s.ApprovalOut:
    state = row["state"]
    if state in ("pending", "approved") and row["expires_at"] < time.time():
        state = "expired"
    return s.ApprovalOut(
        **{
            k: row[k]
            for k in ("id", "operation", "summary", "reason", "created_at", "expires_at", "decided_at")
        },
        agent=s.Reference(id=row["agent_id"], name=row["agent_name"]),
        server=s.Reference(id=row["server_id"], name=row["server_name"]),
        state=state,
        decided_by=row["decided_name"],
    )


@router.get("/approvals")
async def approvals(gate: GateDep, _: Viewer) -> list[s.ApprovalOut]:
    rows = gate.db.all(_APPROVALS + "ORDER BY p.state='pending' DESC, p.created_at DESC LIMIT 100")
    return [_approval(r) for r in rows]


@router.post("/approvals/{approval_id}/decision")
async def decide(
    approval_id: str,
    body: s.Decision,
    gate: GateDep,
    session: Operator,
    service: Annotated[AgentService, Depends(get_service)],
) -> s.ApprovalOut:
    row = gate.db.one(_APPROVALS + "WHERE p.id=?", approval_id)
    if row is None:
        raise not_found("approval")
    changed = gate.db.run(
        "UPDATE approvals SET state=?, reason=?, decided_by=?, decided_at=? "
        "WHERE id=? AND state='pending' AND expires_at > ?",
        "approved" if body.approve else "denied",
        body.reason,
        session.user["id"],
        time.time(),
        approval_id,
        time.time(),
    )
    if not changed:
        raise GateError("already_decided", "This request was already decided or has expired.", 409)
    gate.audit.record(
        session.actor,
        "approval.approve" if body.approve else "approval.deny",
        target=("server", row["server_id"], row["server_name"]),
        approval_id=approval_id,
        agent=row["agent_name"],
        operation=row["operation"],
        reason=body.reason or None,
    )
    service.approval_decided(approval_id)
    gate.bus.publish({"type": "approval", "id": approval_id})
    updated = gate.db.one(_APPROVALS + "WHERE p.id=?", approval_id)
    assert updated
    return _approval(updated)


# -- executions ---------------------------------------------------------------


@router.get("/executions")
async def executions(
    gate: GateDep,
    _: Viewer,
    kind: Annotated[list[s.ExecutionKind] | None, Query()] = None,
    state: s.ExecutionState | None = None,
    agent_id: str | None = None,
    server_id: str | None = None,
    before: float | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> s.ExecutionPage:
    where, params = ["1=1"], list[Any]()
    if kind:
        where.append(f"kind IN ({','.join('?' * len(kind))})")
        params += kind
    for column, value in (("state", state), ("agent_id", agent_id), ("server_id", server_id)):
        if value:
            where.append(f"{column}=?")
            params.append(value)
    if before:
        where.append("started_at < ?")
        params.append(before)
    rows = gate.db.all(
        f"SELECT * FROM executions WHERE {' AND '.join(where)} ORDER BY started_at DESC LIMIT ?",  # noqa: S608
        *params,
        limit + 1,
    )
    items = [s.ExecutionOut(**r) for r in rows[:limit]]
    return s.ExecutionPage(items=items, next_before=items[-1].started_at if len(rows) > limit else None)


@router.get("/executions/{execution_id}")
async def execution(execution_id: str, gate: GateDep, _: Viewer) -> s.ExecutionOut:
    return s.ExecutionOut(**_one(gate.db, "executions", execution_id, "execution"))


@router.get("/executions/{execution_id}/output")
async def execution_output(
    execution_id: str,
    gate: GateDep,
    _: Operator,
    stdout: Annotated[int, Query(ge=0)] = 0,
    stderr: Annotated[int, Query(ge=0)] = 0,
    wait: Annotated[int, Query(ge=0, le=25)] = 0,
) -> s.ExecutionOutput:
    row = _one(gate.db, "executions", execution_id, "execution")
    params = {"id": execution_id, "stdout": stdout, "stderr": stderr, "wait": wait, "limit": 256 * 1024}
    try:
        view = await gate.executor.call("exec.read", params)
        return s.ExecutionOutput(
            available=True, **{k: view[k] for k in ("state", "stdout", "stderr", "partial")}
        )
    except GateError as exc:
        if exc.code != "not_found":
            raise
    stored = await gate.executor.call("exec.stored", params)
    kept = bool(stored["stdout"]["total"] or stored["stderr"]["total"])
    return s.ExecutionOutput(
        state=row["state"], available=kept or row["kind"] in ("job", "workflow"), **stored
    )


@router.post("/executions/{execution_id}/cancel")
async def cancel_execution(execution_id: str, gate: GateDep, session: Operator) -> s.ExecutionOut:
    row = _one(gate.db, "executions", execution_id, "execution")
    gate.audit.record(
        session.actor,
        f"{row['kind']}.cancel",
        target=("server", row["server_id"], row["server_alias"]),
        execution_id=execution_id,
        agent=row["agent_name"],
    )
    await gate.terminate("cancelled_by_operator", ids=[execution_id])
    return s.ExecutionOut(**_one(gate.db, "executions", execution_id, "execution"))


# -- audit --------------------------------------------------------------------


def _audit_rows(
    gate: GateDep,
    q: str | None,
    actor_type: str | None,
    outcome: str | None,
    target_id: str | None,
    before: int | None,
    limit: int,
) -> list[Row]:
    where, params = ["1=1"], list[Any]()
    for column, value in (("actor_type", actor_type), ("outcome", outcome), ("target_id", target_id)):
        if value:
            where.append(f"{column}=?")
            params.append(value)
    if before:
        where.append("seq < ?")
        params.append(before)
    for word in (q or "").split()[:5]:
        pattern = "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        where.append(
            "(action LIKE ? ESCAPE '\\' OR actor_name LIKE ? ESCAPE '\\' "
            "OR target_name LIKE ? ESCAPE '\\' OR detail LIKE ? ESCAPE '\\')"
        )
        params += [pattern] * 4
    return gate.db.all(
        f"SELECT * FROM audit WHERE {' AND '.join(where)} ORDER BY seq DESC LIMIT ?",  # noqa: S608
        *params,
        limit,
    )


@router.get("/audit")
async def audit(
    gate: GateDep,
    _: Viewer,
    q: Annotated[str | None, Query(max_length=200)] = None,
    actor_type: str | None = None,
    outcome: str | None = None,
    target_id: str | None = None,
    before: int | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> s.AuditPage:
    rows = _audit_rows(gate, q, actor_type, outcome, target_id, before, limit + 1)
    items = [s.AuditOut(**r) for r in rows[:limit]]
    return s.AuditPage(items=items, next_before=items[-1].seq if len(rows) > limit else None)


@router.get("/audit/export.csv", response_class=PlainTextResponse)
async def export_audit(
    gate: GateDep,
    session: Admin,
    q: Annotated[str | None, Query(max_length=200)] = None,
    actor_type: str | None = None,
    outcome: str | None = None,
    target_id: str | None = None,
) -> PlainTextResponse:
    columns = [
        "seq",
        "ts",
        "actor_type",
        "actor_name",
        "action",
        "target_name",
        "outcome",
        "ip",
        "detail",
        "hash",
    ]
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(columns)
    for row in _audit_rows(gate, q, actor_type, outcome, target_id, None, 50000):
        values = [json.dumps(row[c]) if c == "detail" else row[c] for c in columns]
        # A leading =, +, - or @ would be run as a formula by a spreadsheet.
        writer.writerow([f"'{v}" if isinstance(v, str) and v[:1] in "=+-@\t\r" and v else v for v in values])
    gate.audit.record(session.actor, "audit.export")
    return PlainTextResponse(
        buffer.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="nestyx-gate-audit.csv"'},
    )


@router.get("/audit/verify")
async def verify_audit(gate: GateDep, _: Operator) -> s.AuditCheck:
    return s.AuditCheck(**gate.audit.verify())


# -- settings -----------------------------------------------------------------


@router.get("/settings")
async def settings(gate: GateDep, _: Viewer) -> s.SettingsModel:
    return s.SettingsModel(**{key: gate.setting(key) for key in DEFAULT_SETTINGS})


@router.put("/settings")
async def update_settings(body: s.SettingsModel, gate: GateDep, session: Admin) -> s.SettingsModel:
    old = {key: gate.setting(key) for key in DEFAULT_SETTINGS}
    new = body.model_dump()
    changes = {k: v for k, v in new.items() if old[k] != v}
    if changes.get("full_access_enabled") or "audit_retention_days" in changes:
        session.require_confirmation()
    with gate.db.transaction():
        for key, value in changes.items():
            gate.db.set_setting(key, value)
        if changes:
            gate.audit.record(session.actor, "settings.update", changes=changes)
    if changes.get("full_access_enabled") is False:
        # Sessions and commands that relied on full access must not outlive it.
        await gate.enforce_access()
    return body


@router.post("/kill-switch")
async def kill_switch(body: s.KillSwitchIn, gate: GateDep, session: Operator) -> s.KillSwitchOut:
    if not body.active:
        if session.user["role"] != "admin":
            raise GateError("role_required", "Only an administrator can release the kill switch.", 403)
        session.require_confirmation()
    gate.audit.record(
        session.actor,
        "kill_switch.activate" if body.active else "kill_switch.release",
        reason=body.reason or None,
    )
    unconfirmed = await gate.set_kill_switch(body.active)
    return s.KillSwitchOut(worker_reached=unconfirmed is not None, unconfirmed=unconfirmed or 0)


@router.get("/ca.crt", response_class=PlainTextResponse)
async def ca_certificate(gate: GateDep, _: Viewer) -> PlainTextResponse:
    path = gate.config.ca_cert
    if gate.config.tls_cert or not path.exists():
        raise GateError("not_available", "This gateway uses its own certificate, not the generated CA.", 404)
    return PlainTextResponse(
        path.read_text(),
        media_type="application/x-pem-file",
        headers={"Content-Disposition": 'attachment; filename="nestyx-gate-ca.crt"'},
    )


@router.get("/events", response_class=StreamingResponse)
async def events(gate: GateDep, session: Viewer) -> StreamingResponse:
    """Server-sent events. They say what changed; the client then reloads it."""

    async def stream() -> AsyncIterator[str]:
        with gate.bus.subscribe() as queue:
            yield "retry: 3000\n\n"
            clock = asyncio.get_running_loop().time
            check_at = clock() + 20
            while True:
                try:
                    async with asyncio.timeout_at(check_at):
                        event = await queue.get()
                except TimeoutError:
                    # The session may have ended while the stream was open, however busy it is.
                    if active_session(gate, session.id_hash) is None:
                        return
                    check_at = clock() + 20
                    yield ": keep-alive\n\n"
                    continue
                if event is None:
                    return
                yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"},
    )

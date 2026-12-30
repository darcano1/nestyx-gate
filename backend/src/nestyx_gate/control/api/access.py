"""Agents, tokens, policies, grants and workflows."""

from __future__ import annotations

import json
import time
from typing import Any

from fastapi import APIRouter

from ...common.errors import GateError
from .. import schemas as s
from ..db import Database, Row, new_id
from ..gate import Gate
from ..policy import PolicyInput
from ..security import new_agent_token
from ..workflows import WorkflowInput
from .deps import Admin, GateDep, Operator, Viewer
from .inventory import _one, unique_name

router = APIRouter(prefix="/api", tags=["access"])


# -- agents -------------------------------------------------------------------


def _agent(db: Database, row: Row) -> s.AgentOut:
    tokens = db.all("SELECT * FROM agent_tokens WHERE agent_id=? ORDER BY created_at DESC", row["id"])
    return s.AgentOut(
        **row,
        tokens=[s.TokenOut(**t) for t in tokens],
        grants=db.value("SELECT count(*) FROM grants WHERE agent_id=?", row["id"]),
        running=db.value("SELECT count(*) FROM executions WHERE agent_id=? AND state='running'", row["id"]),
    )


@router.get("/agents")
async def agents(gate: GateDep, _: Viewer) -> list[s.AgentOut]:
    return [_agent(gate.db, a) for a in gate.db.all("SELECT * FROM agents ORDER BY name")]


@router.get("/agents/{agent_id}")
async def agent(agent_id: str, gate: GateDep, _: Viewer) -> s.AgentOut:
    return _agent(gate.db, _one(gate.db, "agents", agent_id, "agent"))


@router.post("/agents", status_code=201)
async def create_agent(body: s.AgentIn, gate: GateDep, session: Admin) -> s.AgentOut:
    row = {"id": new_id("agt"), **body.model_dump(), "created_at": time.time()}
    with unique_name("name"):
        gate.db.insert("agents", row)
    gate.audit.record(session.actor, "agent.create", target=("agent", row["id"], body.name))
    return _agent(gate.db, _one(gate.db, "agents", row["id"], "agent"))


@router.patch("/agents/{agent_id}")
async def update_agent(agent_id: str, body: s.AgentPatch, gate: GateDep, session: Admin) -> s.AgentOut:
    row = _one(gate.db, "agents", agent_id, "agent")
    changes: dict[str, Any] = body.model_dump(exclude_none=True)
    shown = dict(changes)
    if "disabled" in changes:
        changes["disabled"] = int(changes["disabled"])
    with unique_name("name"):
        gate.db.update("agents", agent_id, changes)
    stopped: list[str] = []
    if body.disabled:
        stopped = await gate.terminate("agent_disabled", agent_id=agent_id)
    gate.audit.record(
        session.actor, "agent.update", target=("agent", agent_id, row["name"]), changes=shown, stopped=stopped
    )
    return _agent(gate.db, _one(gate.db, "agents", agent_id, "agent"))


@router.delete("/agents/{agent_id}")
async def delete_agent(agent_id: str, gate: GateDep, session: Admin) -> s.Ok:
    row = _one(gate.db, "agents", agent_id, "agent")
    gate.db.update("agents", agent_id, {"disabled": 1})
    await gate.terminate("agent_deleted", agent_id=agent_id)
    gate.db.run("DELETE FROM agents WHERE id=?", agent_id)
    gate.audit.record(session.actor, "agent.delete", target=("agent", agent_id, row["name"]))
    return s.Ok()


@router.post("/agents/{agent_id}/tokens", status_code=201)
async def create_token(agent_id: str, body: s.TokenIn, gate: GateDep, session: Admin) -> s.TokenCreated:
    row = _one(gate.db, "agents", agent_id, "agent")
    token_id, token, hashed = new_agent_token()
    now = time.time()
    record = {
        "id": token_id,
        "agent_id": agent_id,
        "label": body.label,
        "hash": hashed,
        "created_at": now,
        "expires_at": now + body.expires_in_days * 86400,
    }
    gate.db.insert("agent_tokens", record)
    gate.audit.record(
        session.actor, "agent.token_create", target=("agent", agent_id, row["name"]), token_id=token_id
    )
    return s.TokenCreated(**record, revoked_at=None, last_used_at=None, last_ip=None, token=token)


@router.delete("/agents/{agent_id}/tokens/{token_id}")
async def revoke_token(agent_id: str, token_id: str, gate: GateDep, session: Admin) -> s.Ok:
    row = _one(gate.db, "agents", agent_id, "agent")
    changed = gate.db.run(
        "UPDATE agent_tokens SET revoked_at=? WHERE id=? AND agent_id=? AND revoked_at IS NULL",
        time.time(),
        token_id,
        agent_id,
    )
    # Work is tracked per agent, so everything the agent has in flight stops.
    stopped = await gate.terminate("token_revoked", agent_id=agent_id) if changed else []
    gate.audit.record(
        session.actor,
        "agent.token_revoke",
        target=("agent", agent_id, row["name"]),
        token_id=token_id,
        stopped=stopped,
    )
    return s.Ok()


@router.post("/agents/{agent_id}/stop")
async def stop_agent(agent_id: str, gate: GateDep, session: Operator) -> s.Ok:
    """Stop everything the agent is doing without changing its access."""
    row = _one(gate.db, "agents", agent_id, "agent")
    stopped = await gate.terminate("stopped_by_operator", agent_id=agent_id)
    gate.audit.record(session.actor, "agent.stop", target=("agent", agent_id, row["name"]), stopped=stopped)
    return s.Ok()


@router.get("/agents/{agent_id}/access")
async def agent_access(agent_id: str, gate: GateDep, _: Viewer) -> list[s.EffectiveAccess]:
    """What the policy engine decides for every server, as the agent experiences it."""
    _one(gate.db, "agents", agent_id, "agent")
    result = []
    for row in gate.db.all("SELECT id, alias FROM servers ORDER BY alias"):
        access = gate.policy.effective(agent_id, row["id"])
        result.append(
            s.EffectiveAccess(
                server=s.Reference(id=row["id"], name=row["alias"]),
                policy=s.Reference(id=access.policy_id, name=access.policy_name) if access else None,
                mode=access.mode if access else None,
                source=access.source if access else None,
                expires_at=access.expires_at if access else None,
            )
        )
    return result


def client_configs(gate: Gate) -> list[s.ClientConfig]:
    host = gate.config.public_hosts[0]
    url = f"https://{host}:{gate.config.mcp.port}/mcp"
    env = "NESTYX_GATE_TOKEN"
    opencode = {
        "$schema": "https://opencode.ai/config.json",
        "mcp": {
            "servers": {
                "nestyx-gate": {
                    "type": "remote",
                    "url": url,
                    "oauth": False,
                    "headers": {"Authorization": f"Bearer {{env:{env}}}"},
                }
            }
        },
    }
    stdio = {
        "mcpServers": {
            "nestyx-gate": {
                "command": "python3",
                "args": [
                    "/path/to/nestyx_gate_connect.py",
                    *("--url", url),
                    *("--ca-file", "/path/to/nestyx-gate-ca.crt"),
                ],
            }
        }
    }
    trust = "The client must trust the gateway certificate; download the CA from Settings."
    return [
        s.ClientConfig(
            client="claude-code",
            title="Claude Code",
            file=None,
            language="bash",
            # Single quotes: the variable name is stored, not the token.
            content=f"claude mcp add --transport http nestyx-gate {url}"
            f" --header 'Authorization: Bearer ${{{env}}}'",
            note=f"{trust} Start Claude Code with NODE_EXTRA_CA_CERTS pointing to it.",
        ),
        s.ClientConfig(
            client="opencode",
            title="OpenCode",
            file="opencode.jsonc",
            language="json",
            content=json.dumps(opencode, indent=2),
            note=f"{trust} Start OpenCode with NODE_EXTRA_CA_CERTS pointing to it.",
        ),
        s.ClientConfig(
            client="codex",
            title="Codex",
            file="~/.codex/config.toml",
            language="toml",
            content=f'[mcp_servers.nestyx-gate]\nurl = "{url}"\nbearer_token_env_var = "{env}"\ntool_timeout_sec = 90\n',
            note=f"{trust} Start Codex with CODEX_CA_CERTIFICATE pointing to it.",
        ),
        s.ClientConfig(
            client="stdio",
            title="Other clients (stdio)",
            file="mcp.json",
            language="json",
            content=json.dumps(stdio, indent=2),
            note="For clients that can only start a program. The connector is one file from the release page"
            f" and reads {env} from the environment of the client. It needs Python 3.9 or later.",
        ),
    ]


@router.get("/client-configs")
async def configs(gate: GateDep, _: Viewer) -> list[s.ClientConfig]:
    return client_configs(gate)


# -- policies -----------------------------------------------------------------


def _policy(db: Database, row: Row) -> s.PolicyOut:
    return s.PolicyOut(**row, grants=db.value("SELECT count(*) FROM grants WHERE policy_id=?", row["id"]))


@router.get("/policies")
async def policies(gate: GateDep, _: Viewer) -> list[s.PolicyOut]:
    return [_policy(gate.db, p) for p in gate.db.all("SELECT * FROM policies ORDER BY name")]


def _check_mode(gate: Gate, session: Admin, mode: str) -> None:
    if mode != "full":
        return
    session.require_confirmation()
    if not gate.policy.full_access_enabled():
        raise GateError(
            "full_access_disabled", "Full access is switched off. Enable it in Settings first.", 409
        )


@router.post("/policies", status_code=201)
async def create_policy(body: PolicyInput, gate: GateDep, session: Admin) -> s.PolicyOut:
    _check_mode(gate, session, body.mode)
    now = time.time()
    row = {"id": new_id("pol"), **body.model_dump(), "created_at": now, "updated_at": now}
    with unique_name("name"):
        gate.db.insert("policies", row)
    gate.audit.record(
        session.actor,
        "policy.create",
        target=("policy", row["id"], body.name),
        mode=body.mode,
        rules=body.rules.model_dump(),
    )
    return _policy(gate.db, _one(gate.db, "policies", row["id"], "policy"))


@router.put("/policies/{policy_id}")
async def update_policy(policy_id: str, body: PolicyInput, gate: GateDep, session: Admin) -> s.PolicyOut:
    old = _one(gate.db, "policies", policy_id, "policy")
    _check_mode(gate, session, body.mode)
    with unique_name("name"):
        gate.db.update("policies", policy_id, {**body.model_dump(), "updated_at": time.time()})
    gate.audit.record(
        session.actor,
        "policy.update",
        target=("policy", policy_id, body.name),
        mode=body.mode,
        previous_mode=old["mode"],
        rules=body.rules.model_dump(),
    )
    return _policy(gate.db, _one(gate.db, "policies", policy_id, "policy"))


@router.delete("/policies/{policy_id}")
async def delete_policy(policy_id: str, gate: GateDep, session: Admin) -> s.Ok:
    row = _one(gate.db, "policies", policy_id, "policy")
    if gate.db.value("SELECT count(*) FROM grants WHERE policy_id=?", policy_id):
        raise GateError("in_use", "This policy is still assigned. Remove those assignments first.", 409)
    gate.db.run("DELETE FROM policies WHERE id=?", policy_id)
    gate.audit.record(session.actor, "policy.delete", target=("policy", policy_id, row["name"]))
    return s.Ok()


# -- grants -------------------------------------------------------------------

_GRANTS = """
SELECT g.id, g.expires_at, g.created_at, a.id AS agent_id, a.name AS agent_name, s.id AS server_id,
       s.alias AS server_name, gr.id AS group_id, gr.name AS group_name, p.id AS policy_id,
       p.name AS policy_name, p.mode
FROM grants g JOIN agents a ON a.id = g.agent_id JOIN policies p ON p.id = g.policy_id
LEFT JOIN servers s ON s.id = g.server_id LEFT JOIN groups gr ON gr.id = g.group_id
"""


def _grant(row: Row) -> s.GrantOut:
    def reference(kind: str) -> s.Reference | None:
        return s.Reference(id=row[f"{kind}_id"], name=row[f"{kind}_name"]) if row[f"{kind}_id"] else None

    agent_ref, policy_ref = reference("agent"), reference("policy")
    assert agent_ref and policy_ref
    return s.GrantOut(
        id=row["id"],
        agent=agent_ref,
        server=reference("server"),
        group=reference("group"),
        policy=policy_ref,
        mode=row["mode"],
        expires_at=row["expires_at"],
        created_at=row["created_at"],
    )


@router.get("/grants")
async def grants(gate: GateDep, _: Viewer) -> list[s.GrantOut]:
    return [_grant(r) for r in gate.db.all(_GRANTS + "ORDER BY a.name, s.alias, gr.name")]


@router.post("/grants", status_code=201)
async def create_grant(body: s.GrantIn, gate: GateDep, session: Admin) -> s.GrantOut:
    db = gate.db
    agent_row = _one(db, "agents", body.agent_id, "agent")
    policy = _one(db, "policies", body.policy_id, "policy")
    _check_mode(gate, session, policy["mode"])
    scope = _one(db, "servers", body.server_id, "server") if body.server_id else None
    group = _one(db, "groups", body.group_id, "group") if body.group_id else None
    row = {"id": new_id("grt"), **body.model_dump(), "created_at": time.time()}
    with db.transaction():
        # Assigning again replaces the previous policy for the same scope.
        db.run(
            "DELETE FROM grants WHERE agent_id=? AND server_id IS ? AND group_id IS ?",
            body.agent_id,
            body.server_id,
            body.group_id,
        )
        db.insert("grants", row)
        gate.audit.record(
            session.actor,
            "grant.create",
            target=("agent", body.agent_id, agent_row["name"]),
            policy=policy["name"],
            mode=policy["mode"],
            server=scope["alias"] if scope else None,
            group=group["name"] if group else None,
        )
    found = db.one(_GRANTS + "WHERE g.id=?", row["id"])
    assert found
    return _grant(found)


@router.delete("/grants/{grant_id}")
async def delete_grant(grant_id: str, gate: GateDep, session: Admin) -> s.Ok:
    row = _one(gate.db, "grants", grant_id, "assignment")
    name = gate.db.value("SELECT name FROM agents WHERE id=?", row["agent_id"])
    gate.db.run("DELETE FROM grants WHERE id=?", grant_id)
    # Stop work on servers the agent can no longer use.
    active = gate.db.all(
        "SELECT id, server_id FROM executions WHERE agent_id=? AND state='running'", row["agent_id"]
    )
    lost = [r["id"] for r in active if gate.policy.effective(row["agent_id"], r["server_id"]) is None]
    if lost:
        await gate.terminate("access_revoked", ids=lost)
    gate.audit.record(session.actor, "grant.delete", target=("agent", row["agent_id"], name), stopped=lost)
    return s.Ok()


# -- workflows ----------------------------------------------------------------


def _workflow(db: Database, row: Row) -> s.WorkflowOut:
    servers = db.all(
        "SELECT s.id, s.alias AS name FROM servers s JOIN workflow_servers w ON w.server_id = s.id "
        "WHERE w.workflow_id=? ORDER BY s.alias",
        row["id"],
    )
    return s.WorkflowOut(**row, servers=[s.Reference(**r) for r in servers])


@router.get("/workflows")
async def workflows(gate: GateDep, _: Viewer) -> list[s.WorkflowOut]:
    return [_workflow(gate.db, w) for w in gate.db.all("SELECT * FROM workflows ORDER BY name")]


def _save_workflow(gate: Gate, session: Admin, body: WorkflowInput, workflow_id: str | None) -> s.WorkflowOut:
    db, now = gate.db, time.time()
    for server_id in body.server_ids:
        _one(db, "servers", server_id, "server")
    values = {**body.model_dump(exclude={"server_ids"}), "updated_at": now}
    row_id = workflow_id or new_id("wfl")
    with unique_name("name"), db.transaction():
        if workflow_id:
            db.update("workflows", row_id, values)
        else:
            db.insert("workflows", {"id": row_id, **values, "created_at": now})
        db.run("DELETE FROM workflow_servers WHERE workflow_id=?", row_id)
        for server_id in dict.fromkeys(body.server_ids):
            db.insert("workflow_servers", {"workflow_id": row_id, "server_id": server_id})
        gate.audit.record(
            session.actor,
            "workflow.update" if workflow_id else "workflow.create",
            target=("workflow", row_id, body.name),
            steps=[f"{step.name}: {step.command}" for step in body.steps],
        )
    return _workflow(db, _one(db, "workflows", row_id, "workflow"))


@router.post("/workflows", status_code=201)
async def create_workflow(body: WorkflowInput, gate: GateDep, session: Admin) -> s.WorkflowOut:
    return _save_workflow(gate, session, body, None)


@router.put("/workflows/{workflow_id}")
async def update_workflow(
    workflow_id: str, body: WorkflowInput, gate: GateDep, session: Admin
) -> s.WorkflowOut:
    _one(gate.db, "workflows", workflow_id, "workflow")
    return _save_workflow(gate, session, body, workflow_id)


@router.delete("/workflows/{workflow_id}")
async def delete_workflow(workflow_id: str, gate: GateDep, session: Admin) -> s.Ok:
    row = _one(gate.db, "workflows", workflow_id, "workflow")
    gate.db.run("DELETE FROM workflows WHERE id=?", workflow_id)
    gate.audit.record(session.actor, "workflow.delete", target=("workflow", workflow_id, row["name"]))
    return s.Ok()

"""Servers, groups, credentials and VPNs."""

from __future__ import annotations

import contextlib
import sqlite3
import time
from collections.abc import Iterator
from typing import Any

from fastapi import APIRouter

from ...common.errors import GateError, not_found
from ...common.text import redact_patterns, sanitize
from .. import schemas as s
from ..db import Database, Row, new_id
from ..gate import Gate
from .deps import Admin, GateDep, Operator, Viewer

router = APIRouter(prefix="/api", tags=["inventory"])

VPN_MESSAGES = {
    "no_handshake": "The VPN server did not answer. Check the endpoint, the keys and the firewall.",
    "no_response": "The VPN server did not answer. Check the address, the port and the firewall.",
    "authentication_failed": "The VPN server rejected the login.",
    "server_certificate_rejected": "The certificate of the VPN server is not trusted by the imported CA.",
    "connection_refused": "The VPN server refused the connection.",
    "cipher_mismatch": "The gateway and the VPN server have no cipher in common.",
    "key_passphrase_missing": "The client key is encrypted, but no passphrase was stored.",
    "key_passphrase_rejected": "The passphrase of the client key is wrong.",
    "endpoint_unresolved": "The name of the VPN server cannot be resolved.",
    "component_unavailable": "The network manager on the gateway is not running.",
}


@contextlib.contextmanager
def unique_name(what: str) -> Iterator[None]:
    try:
        yield
    except sqlite3.IntegrityError as exc:
        if "UNIQUE" in str(exc):
            raise GateError("name_taken", f"This {what} is already in use.", 409) from None
        raise GateError("invalid_reference", "A referenced object no longer exists.", 409) from None


def _one(db: Database, table: str, row_id: str, kind: str) -> Row:
    row = db.one(f"SELECT * FROM {table} WHERE id=?", row_id)  # noqa: S608 - constant table names
    if row is None:
        raise not_found(kind)
    return row


# -- credentials --------------------------------------------------------------


def _credential(db: Database, row: Row) -> s.CredentialOut:
    servers = db.all("SELECT id, alias AS name FROM servers WHERE credential_id=? ORDER BY alias", row["id"])
    return s.CredentialOut(**row, servers=[s.Reference(**r) for r in servers])


@router.get("/credentials")
async def credentials(gate: GateDep, _: Viewer) -> list[s.CredentialOut]:
    return [_credential(gate.db, c) for c in gate.db.all("SELECT * FROM credentials ORDER BY name")]


async def _store_credential(
    gate: Gate, session: Admin, name: str, method: str, params: dict[str, Any], generated: bool
) -> s.CredentialOut:
    if gate.db.one("SELECT id FROM credentials WHERE name=?", name):
        raise GateError("name_taken", "This name is already in use.", 409)
    result = await gate.executor.call(method, params)
    row = {
        "id": new_id("crd"),
        "name": name,
        "secret_id": result["secret_id"],
        **result["public"],
        "generated": int(generated),
        "created_at": time.time(),
    }
    with unique_name("name"):
        gate.db.insert("credentials", row)
    gate.audit.record(
        session.actor,
        "credential.create",
        target=("credential", row["id"], name),
        fingerprint=row["fingerprint"],
        generated=generated,
    )
    return _credential(gate.db, _one(gate.db, "credentials", row["id"], "credential"))


@router.post("/credentials/import", status_code=201)
async def import_credential(body: s.CredentialImport, gate: GateDep, session: Admin) -> s.CredentialOut:
    params = {"kind": "ssh_key", "private_key": body.private_key, "passphrase": body.passphrase}
    return await _store_credential(gate, session, body.name, "secret.put", params, False)


@router.post("/credentials/generate", status_code=201)
async def generate_credential(body: s.CredentialGenerate, gate: GateDep, session: Admin) -> s.CredentialOut:
    return await _store_credential(
        gate, session, body.name, "secret.generate_key", {"comment": "nestyx-gate"}, True
    )


@router.delete("/credentials/{credential_id}")
async def delete_credential(credential_id: str, gate: GateDep, session: Admin) -> s.Ok:
    row = _one(gate.db, "credentials", credential_id, "credential")
    if gate.db.value("SELECT count(*) FROM servers WHERE credential_id=?", credential_id):
        raise GateError("in_use", "Servers still use this key. Give them another one first.", 409)
    await gate.executor.call("secret.delete", {"secret_id": row["secret_id"]})
    gate.db.run("DELETE FROM credentials WHERE id=?", credential_id)
    gate.audit.record(session.actor, "credential.delete", target=("credential", credential_id, row["name"]))
    return s.Ok()


# -- VPNs ---------------------------------------------------------------------


def vpn_out(gate: Gate, row: Row) -> s.VpnOut:
    state = gate.vpn_states.get(row["id"])
    if not gate.connected:
        status = s.VpnStatus(state="unknown")
    elif state is None:
        status = s.VpnStatus(state="down")
    else:
        reason = state.get("reason")
        status = s.VpnStatus(
            **{k: state[k] for k in s.VpnStatus.model_fields if k in state and k != "message"},
            message=VPN_MESSAGES.get(reason or "", "See the diagnostics for details.") if reason else None,
        )
    servers = gate.db.all("SELECT id, alias AS name FROM servers WHERE vpn_id=? ORDER BY alias", row["id"])
    return s.VpnOut(**row, status=status, servers=[s.Reference(**r) for r in servers])


async def _refresh_vpns(gate: Gate) -> None:
    if gate.connected:
        with contextlib.suppress(GateError):
            state = await gate.executor.call("status")
            gate.vpn_states = {v["id"]: v for v in state["vpns"]}


@router.get("/vpns")
async def vpns(gate: GateDep, _: Viewer) -> list[s.VpnOut]:
    await _refresh_vpns(gate)
    return [vpn_out(gate, v) for v in gate.db.all("SELECT * FROM vpns ORDER BY name")]


@router.get("/vpns/{vpn_id}")
async def vpn(vpn_id: str, gate: GateDep, _: Viewer) -> s.VpnOut:
    await _refresh_vpns(gate)
    return vpn_out(gate, _one(gate.db, "vpns", vpn_id, "VPN"))


@router.post("/vpns/validate")
async def validate_vpn(body: s.VpnFile, gate: GateDep, _: Admin) -> s.VpnValidation:
    return s.VpnValidation(**await gate.executor.call("vpn.validate", body.model_dump()))


@router.post("/vpns", status_code=201)
async def create_vpn(body: s.VpnIn, gate: GateDep, session: Admin) -> s.VpnOut:
    if gate.db.one("SELECT id FROM vpns WHERE name=?", body.name):
        raise GateError("name_taken", "This name is already in use.", 409)
    result = await gate.executor.call(
        "vpn.import",
        body.model_dump(include={"kind", "text", "attachments", "username", "password", "key_passphrase"}),
    )
    now = time.time()
    row = {
        "id": new_id("vpn"),
        "name": body.name,
        "description": body.description,
        "kind": body.kind,
        "secret_id": result["secret_id"],
        "public": result["public"],
        "findings": result["findings"],
        "dns": body.dns,
        "idle_timeout": body.idle_timeout,
        "always_on": int(body.always_on),
        "created_at": now,
        "updated_at": now,
    }
    with unique_name("name"):
        gate.db.insert("vpns", row)
    gate.audit.record(session.actor, "vpn.create", target=("vpn", row["id"], body.name), kind=body.kind)
    await gate.sync_vpns()
    return vpn_out(gate, _one(gate.db, "vpns", row["id"], "VPN"))


@router.patch("/vpns/{vpn_id}")
async def update_vpn(vpn_id: str, body: s.VpnPatch, gate: GateDep, session: Admin) -> s.VpnOut:
    row = _one(gate.db, "vpns", vpn_id, "VPN")
    changes: dict[str, Any] = body.model_dump(exclude_none=True)
    shown = dict(changes)
    if "always_on" in changes:
        changes["always_on"] = int(changes["always_on"])
    with unique_name("name"):
        gate.db.update("vpns", vpn_id, {**changes, "updated_at": time.time()})
    gate.audit.record(session.actor, "vpn.update", target=("vpn", vpn_id, row["name"]), changes=shown)
    await gate.sync_vpns()
    return vpn_out(gate, _one(gate.db, "vpns", vpn_id, "VPN"))


@router.put("/vpns/{vpn_id}/configuration")
async def replace_vpn_configuration(
    vpn_id: str, body: s.VpnConfiguration, gate: GateDep, session: Admin
) -> s.VpnOut:
    """New keys or a new file. Interrupts the connection; settings and servers stay."""
    row = _one(gate.db, "vpns", vpn_id, "VPN")
    if body.kind != row["kind"]:
        raise GateError("vpn_kind_mismatch", "The new file must be of the same kind as the old one.", 422)
    result = await gate.executor.call("vpn.import", body.model_dump())
    changes = {k: result[k] for k in ("secret_id", "public", "findings")}
    gate.db.update("vpns", vpn_id, {**changes, "updated_at": time.time()})
    gate.audit.record(session.actor, "vpn.replace_configuration", target=("vpn", vpn_id, row["name"]))
    # Only now: whatever connects from here on uses the new configuration.
    await gate.executor.call("vpn.disconnect", {"vpn_id": vpn_id, "force": True})
    await gate.executor.call("secret.delete", {"secret_id": row["secret_id"]})
    await gate.sync_vpns()
    return vpn_out(gate, _one(gate.db, "vpns", vpn_id, "VPN"))


@router.delete("/vpns/{vpn_id}")
async def delete_vpn(vpn_id: str, gate: GateDep, session: Admin) -> s.Ok:
    row = _one(gate.db, "vpns", vpn_id, "VPN")
    if gate.db.value("SELECT count(*) FROM servers WHERE vpn_id=?", vpn_id):
        # Removing it silently would turn these into direct connections.
        raise GateError("in_use", "Servers still use this VPN. Change them first.", 409)
    await gate.executor.call("vpn.disconnect", {"vpn_id": vpn_id, "force": True})
    await gate.executor.call("secret.delete", {"secret_id": row["secret_id"]})
    gate.db.run("DELETE FROM vpns WHERE id=?", vpn_id)
    gate.audit.record(session.actor, "vpn.delete", target=("vpn", vpn_id, row["name"]))
    await gate.sync_vpns()
    return s.Ok()


@router.post("/vpns/{vpn_id}/connect")
async def connect_vpn(vpn_id: str, gate: GateDep, session: Operator) -> s.VpnOut:
    row = _one(gate.db, "vpns", vpn_id, "VPN")
    gate.audit.record(session.actor, "vpn.connect", "started", ("vpn", vpn_id, row["name"]))
    gate.vpn_states[vpn_id] = await gate.executor.call("vpn.connect", {"vpn": gate.vpn_ref(row)})
    return vpn_out(gate, row)


@router.post("/vpns/{vpn_id}/disconnect")
async def disconnect_vpn(vpn_id: str, body: s.Disconnect, gate: GateDep, session: Operator) -> s.VpnOut:
    row = _one(gate.db, "vpns", vpn_id, "VPN")
    gate.audit.record(session.actor, "vpn.disconnect", target=("vpn", vpn_id, row["name"]), force=body.force)
    await gate.executor.call("vpn.disconnect", {"vpn_id": vpn_id, "force": body.force})
    await _refresh_vpns(gate)
    return vpn_out(gate, row)


@router.get("/vpns/{vpn_id}/diagnostics")
async def vpn_diagnostics(vpn_id: str, gate: GateDep, _: Operator) -> s.VpnDiagnostics:
    _one(gate.db, "vpns", vpn_id, "VPN")
    result = await gate.executor.call("vpn.diagnostics", {"vpn_id": vpn_id})
    # The VPN server writes part of this log.
    result["log"] = [redact_patterns(sanitize(line)) for line in result["log"]]
    return s.VpnDiagnostics(**result)


# -- groups -------------------------------------------------------------------


def _group(db: Database, row: Row) -> s.GroupOut:
    servers = db.all(
        "SELECT s.id, s.alias AS name FROM servers s JOIN server_groups g ON g.server_id = s.id "
        "WHERE g.group_id=? ORDER BY s.alias",
        row["id"],
    )
    return s.GroupOut(**row, servers=[s.Reference(**r) for r in servers])


@router.get("/groups")
async def groups(gate: GateDep, _: Viewer) -> list[s.GroupOut]:
    return [_group(gate.db, g) for g in gate.db.all("SELECT * FROM groups ORDER BY name")]


@router.post("/groups", status_code=201)
async def create_group(body: s.GroupIn, gate: GateDep, session: Admin) -> s.GroupOut:
    row = {"id": new_id("grp"), **body.model_dump(), "created_at": time.time()}
    with unique_name("name"):
        gate.db.insert("groups", row)
    gate.audit.record(session.actor, "group.create", target=("group", row["id"], body.name))
    return _group(gate.db, row)


@router.put("/groups/{group_id}")
async def update_group(group_id: str, body: s.GroupIn, gate: GateDep, session: Admin) -> s.GroupOut:
    _one(gate.db, "groups", group_id, "group")
    with unique_name("name"):
        gate.db.update("groups", group_id, body.model_dump())
    gate.audit.record(session.actor, "group.update", target=("group", group_id, body.name))
    return _group(gate.db, _one(gate.db, "groups", group_id, "group"))


@router.delete("/groups/{group_id}")
async def delete_group(group_id: str, gate: GateDep, session: Admin) -> s.Ok:
    row = _one(gate.db, "groups", group_id, "group")
    gate.db.run("DELETE FROM groups WHERE id=?", group_id)
    gate.audit.record(session.actor, "group.delete", target=("group", group_id, row["name"]))
    return s.Ok()


# -- servers ------------------------------------------------------------------


def server_out(db: Database, row: Row) -> s.ServerOut:
    def reference(table: str, row_id: str | None) -> s.Reference | None:
        found = db.one(f"SELECT id, name FROM {table} WHERE id=?", row_id) if row_id else None  # noqa: S608
        return s.Reference(**found) if found else None

    group_rows = db.all(
        "SELECT g.id, g.name FROM groups g JOIN server_groups sg ON sg.group_id = g.id "
        "WHERE sg.server_id=? ORDER BY g.name",
        row["id"],
    )
    return s.ServerOut(
        **{k: v for k, v in row.items() if k in s.ServerOut.model_fields},
        credential=reference("credentials", row["credential_id"]),
        vpn=reference("vpns", row["vpn_id"]),
        groups=[s.Reference(**g) for g in group_rows],
    )


@router.get("/servers")
async def servers(gate: GateDep, _: Viewer) -> list[s.ServerOut]:
    return [server_out(gate.db, r) for r in gate.db.all("SELECT * FROM servers ORDER BY alias")]


@router.get("/servers/{server_id}")
async def server(server_id: str, gate: GateDep, _: Viewer) -> s.ServerOut:
    return server_out(gate.db, _one(gate.db, "servers", server_id, "server"))


@router.post("/servers/scan")
async def scan_host_keys(body: s.ScanIn, gate: GateDep, session: Admin) -> s.ScanOut:
    gate.audit.record(session.actor, "server.scan", "started", host=body.host, port=body.port)
    found = await gate.executor.call(
        "ssh.scan", {"host": body.host, "port": body.port, "vpn": gate.vpn_for(body.vpn_id)}
    )
    return s.ScanOut(**found)


def _check_references(db: Database, body: s.ServerIn) -> None:
    if body.vpn_id:
        _one(db, "vpns", body.vpn_id, "VPN")
    if body.auth_kind == "key":
        _one(db, "credentials", str(body.credential_id), "SSH key")
    for group_id in body.group_ids:
        _one(db, "groups", group_id, "group")


async def _save_server(gate: Gate, session: Admin, body: s.ServerIn, existing: Row | None) -> s.ServerOut:
    db = gate.db
    _check_references(db, body)
    server_id = existing["id"] if existing else new_id("srv")
    now = time.time()
    keys = [k.model_dump() for k in body.host_keys]
    known = {k["public_key"] for k in existing["host_keys"]} if existing else set()
    # The executor refuses a stored password for anything else; ask for it now.
    moved = (
        existing is None
        or any(existing[k] != getattr(body, k) for k in ("host", "port", "username", "vpn_id"))
        or not {k["public_key"] for k in keys} <= known
    )
    if existing and existing["host_keys"] != keys:
        # Accepting a new host key is what an attacker in the middle needs.
        session.require_confirmation()
    values: Row = {
        **body.model_dump(exclude={"group_ids", "password", "host_keys", "credential_id"}),
        "login_shell": int(body.login_shell),
        "host_keys": keys,
        "credential_id": body.credential_id if body.auth_kind == "key" else None,
        "updated_at": now,
    }
    old_secret = existing["password_secret_id"] if existing else None
    new_secret = None
    if body.auth_kind == "password":
        if body.password:
            result = await gate.executor.call(
                "secret.put",
                {
                    "kind": "ssh_password",
                    "password": body.password,
                    "target": {
                        "server_id": server_id,
                        "host": body.host,
                        "port": body.port,
                        "username": body.username,
                        "host_keys": [k["public_key"] for k in keys],
                        "vpn": gate.vpn_for(body.vpn_id),
                    },
                },
            )
            new_secret = result["secret_id"]
        elif old_secret and not moved:
            new_secret = old_secret
        else:
            raise GateError(
                "password_required",
                "Enter the password again: it is only valid for the user, address, VPN and host key "
                "it was saved for.",
                422,
            )
    values["password_secret_id"] = new_secret
    with unique_name("alias"), db.transaction():
        if existing:
            db.update("servers", server_id, values)
        else:
            db.insert("servers", {"id": server_id, **values, "created_at": now})
        db.run("DELETE FROM server_groups WHERE server_id=?", server_id)
        for group_id in dict.fromkeys(body.group_ids):
            db.insert("server_groups", {"server_id": server_id, "group_id": group_id})
        gate.audit.record(
            session.actor,
            "server.update" if existing else "server.create",
            target=("server", server_id, body.alias),
            host=body.host,
            port=body.port,
            username=body.username,
            vpn_id=body.vpn_id,
            host_keys=[k["fingerprint"] for k in keys],
        )
    await gate.enforce_access()  # leaving a group can end access
    if old_secret and old_secret != new_secret:
        await gate.executor.call("secret.delete", {"secret_id": old_secret})
    return server_out(db, _one(db, "servers", server_id, "server"))


@router.post("/servers", status_code=201)
async def create_server(body: s.ServerIn, gate: GateDep, session: Admin) -> s.ServerOut:
    return await _save_server(gate, session, body, None)


@router.put("/servers/{server_id}")
async def update_server(server_id: str, body: s.ServerIn, gate: GateDep, session: Admin) -> s.ServerOut:
    return await _save_server(gate, session, body, _one(gate.db, "servers", server_id, "server"))


@router.delete("/servers/{server_id}")
async def delete_server(server_id: str, gate: GateDep, session: Admin) -> s.Ok:
    row = _one(gate.db, "servers", server_id, "server")
    await gate.terminate("server_deleted", server_id=server_id)
    if row["password_secret_id"]:
        await gate.executor.call("secret.delete", {"secret_id": row["password_secret_id"]})
    gate.db.run("DELETE FROM servers WHERE id=?", server_id)
    gate.audit.record(session.actor, "server.delete", target=("server", server_id, row["alias"]))
    return s.Ok()


@router.post("/servers/{server_id}/test")
async def test_server(server_id: str, gate: GateDep, session: Operator) -> s.TestResult:
    row = _one(gate.db, "servers", server_id, "server")
    target = ("server", server_id, row["alias"])
    try:
        result = await gate.executor.call("ssh.test", {"target": gate.target(row)})
        test = s.TestResult(**result, at=time.time())
    except GateError as exc:
        test = s.TestResult(ok=False, at=time.time(), code=exc.code, message=exc.message)
    gate.db.update("servers", server_id, {"last_test": test.model_dump()})
    gate.audit.record(
        session.actor, "server.test", "success" if test.ok else "failure", target, code=test.code
    )
    return test

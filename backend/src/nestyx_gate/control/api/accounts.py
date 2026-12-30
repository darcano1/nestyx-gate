"""Setup, sign-in and dashboard users."""

from __future__ import annotations

import sqlite3
import time
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from ... import __version__
from ...common.errors import GateError, not_found
from .. import schemas as s
from ..audit import Actor
from ..db import Row, new_id
from ..security import (
    Throttle,
    check_password_strength,
    digest,
    hash_password,
    same,
    verify_password,
)
from .deps import (
    COOKIE,
    Admin,
    GateDep,
    Session,
    Viewer,
    active_session,
    client_ip,
    create_session,
    get_throttle,
)

router = APIRouter(prefix="/api", tags=["accounts"])
ThrottleDep = Annotated[Throttle, Depends(get_throttle)]


@router.get("/setup")
async def setup_status(gate: GateDep) -> s.SetupStatus:
    return s.SetupStatus(needs_setup=gate.db.value("SELECT count(*) FROM users") == 0)


@router.post("/setup")
async def setup(
    body: s.SetupIn, request: Request, response: Response, gate: GateDep, throttle: ThrottleDep
) -> s.Me:
    ip = client_ip(request, gate.config.trusted_proxies)
    throttle.check(f"setup:{ip}")
    expected = gate.db.setting("setup_token_hash")
    if gate.db.value("SELECT count(*) FROM users") or not expected:
        raise GateError("setup_done", "The gateway is already set up.", 409)
    if not same(digest(body.token.strip()), expected):
        throttle.fail(f"setup:{ip}")
        raise GateError(
            "invalid_setup_token",
            "The setup token is wrong. Print it on the gateway with: nestyx-gate setup-token",
            403,
        )
    check_password_strength(body.password, body.username)
    hashed = await hash_password(body.password)
    user_id = new_id("usr")
    with gate.db.transaction():
        # Checked again: hashing took a moment.
        if gate.db.value("SELECT count(*) FROM users"):
            raise GateError("setup_done", "The gateway is already set up.", 409)
        gate.db.insert(
            "users",
            {
                "id": user_id,
                "username": body.username,
                "password_hash": hashed,
                "role": "admin",
                "created_at": time.time(),
                "last_login_at": time.time(),
            },
        )
        gate.db.run("DELETE FROM settings WHERE key='setup_token_hash'")
        gate.audit.record(Actor("user", user_id, body.username, ip), "setup.completed")
    csrf = create_session(gate, response, user_id, ip, request.headers.get("user-agent", ""))
    return s.Me(id=user_id, username=body.username, role="admin", csrf_token=csrf, version=__version__)


def _unchanged(gate: GateDep, user: Row) -> bool:
    """Hashing takes a moment, in which the password may be reset or the account disabled."""
    now = gate.db.one("SELECT password_hash FROM users WHERE id=? AND disabled=0", user["id"])
    return now is not None and now["password_hash"] == user["password_hash"]


@router.post("/auth/login")
async def login(
    body: s.LoginIn, request: Request, response: Response, gate: GateDep, throttle: ThrottleDep
) -> s.Me:
    ip = client_ip(request, gate.config.trusted_proxies)
    keys = (f"ip:{ip}", f"user:{body.username.lower()}")
    throttle.attempt(*keys)
    user = gate.db.one("SELECT * FROM users WHERE username=? AND disabled=0", body.username)
    correct = await verify_password(user["password_hash"] if user else None, body.password)
    if not correct or user is None or not _unchanged(gate, user):
        gate.audit.record(Actor("user", None, body.username[:40], ip), "auth.login", "denied")
        raise GateError("invalid_login", "The user name or password is wrong.", 401)
    throttle.clear(*keys)
    gate.db.update("users", user["id"], {"last_login_at": time.time()})
    csrf = create_session(gate, response, user["id"], ip, request.headers.get("user-agent", ""))
    gate.audit.record(Actor("user", user["id"], user["username"], ip), "auth.login")
    return s.Me(
        id=user["id"], username=user["username"], role=user["role"], csrf_token=csrf, version=__version__
    )


@router.post("/auth/logout")
async def logout(response: Response, gate: GateDep, session: Viewer) -> s.Ok:
    gate.db.run("DELETE FROM web_sessions WHERE id_hash=?", session.id_hash)
    response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="strict")
    return s.Ok()


@router.get("/auth/me")
async def me(session: Viewer) -> s.Me:
    user = session.user
    return s.Me(
        id=user["id"],
        username=user["username"],
        role=user["role"],
        csrf_token=session.csrf,
        version=__version__,
    )


async def _check_own_password(session: Viewer, throttle: Throttle, password: str) -> None:
    key = f"confirm:{session.user['id']}"
    throttle.attempt(key)
    if not await verify_password(session.user["password_hash"], password):
        raise GateError("wrong_password", "The password is wrong.", 403)
    throttle.clear(key)


@router.post("/auth/confirm")
async def confirm(body: s.ConfirmIn, gate: GateDep, session: Viewer, throttle: ThrottleDep) -> s.Ok:
    await _check_own_password(session, throttle, body.password)
    gate.db.run("UPDATE web_sessions SET confirmed_at=? WHERE id_hash=?", time.time(), session.id_hash)
    return s.Ok()


@router.post("/auth/password")
async def change_password(
    body: s.ChangePasswordIn, gate: GateDep, session: Viewer, throttle: ThrottleDep
) -> s.Ok:
    await _check_own_password(session, throttle, body.current_password)
    check_password_strength(body.new_password, session.user["username"])
    hashed = await hash_password(body.new_password)
    if not _unchanged(gate, session.user) or active_session(gate, session.id_hash) is None:
        raise GateError("not_authenticated", "Sign in to continue.", 401)
    gate.db.update("users", session.user["id"], {"password_hash": hashed})
    gate.db.run(
        "DELETE FROM web_sessions WHERE user_id=? AND id_hash<>?", session.user["id"], session.id_hash
    )
    gate.audit.record(session.actor, "auth.password_changed")
    return s.Ok()


@router.get("/users")
async def users(gate: GateDep, _: Admin) -> list[s.UserOut]:
    return [s.UserOut(**u) for u in gate.db.all("SELECT * FROM users ORDER BY username")]


@router.post("/users", status_code=201)
async def create_user(body: s.UserIn, gate: GateDep, session: Admin) -> s.UserOut:
    session.require_confirmation()
    check_password_strength(body.password, body.username)
    hashed = await hash_password(body.password)
    _still_admin(gate, session)
    row = {
        "id": new_id("usr"),
        "username": body.username,
        "password_hash": hashed,
        "role": body.role,
        "created_at": time.time(),
    }
    try:
        gate.db.insert("users", row)
    except sqlite3.IntegrityError:
        raise GateError("name_taken", "This user name is already in use.", 409) from None
    gate.audit.record(
        session.actor, "user.create", target=("user", str(row["id"]), body.username), role=body.role
    )
    return s.UserOut(**{**row, "disabled": False, "last_login_at": None})


def _still_admin(gate: GateDep, session: Session) -> None:
    found = active_session(gate, session.id_hash)
    if found is None or found[1]["role"] != "admin":
        raise GateError("not_authenticated", "Sign in to continue.", 401)


def _keep_one_admin(gate: GateDep, user_id: str) -> None:
    others = gate.db.value("SELECT count(*) FROM users WHERE role='admin' AND disabled=0 AND id<>?", user_id)
    if not others:
        raise GateError("last_admin", "At least one active administrator is required.", 409)


@router.patch("/users/{user_id}")
async def update_user(user_id: str, body: s.UserPatch, gate: GateDep, session: Admin) -> s.UserOut:
    session.require_confirmation()
    user = gate.db.one("SELECT * FROM users WHERE id=?", user_id)
    if user is None:
        raise not_found("user")
    changes = body.model_dump(exclude_none=True, exclude={"password"})
    if "disabled" in changes:
        changes["disabled"] = int(changes["disabled"])
    if body.password:
        check_password_strength(body.password, user["username"])
        changes["password_hash"] = await hash_password(body.password)
        _still_admin(gate, session)
    # After the wait, so that two administrators cannot remove each other at once.
    if user["role"] == "admin" and (body.disabled or (body.role and body.role != "admin")):
        _keep_one_admin(gate, user_id)
    gate.db.update("users", user_id, changes)
    if body.disabled or body.password or body.role:
        gate.db.run("DELETE FROM web_sessions WHERE user_id=? AND id_hash<>?", user_id, session.id_hash)
    gate.audit.record(
        session.actor,
        "user.update",
        target=("user", user_id, user["username"]),
        role=body.role,
        disabled=body.disabled,
        password_reset=bool(body.password) or None,
    )
    row = gate.db.one("SELECT * FROM users WHERE id=?", user_id)
    assert row
    return s.UserOut(**row)


@router.delete("/users/{user_id}")
async def delete_user(user_id: str, gate: GateDep, session: Admin) -> s.Ok:
    session.require_confirmation()
    user = gate.db.one("SELECT * FROM users WHERE id=?", user_id)
    if user is None:
        raise not_found("user")
    if user_id == session.user["id"]:
        raise GateError("own_account", "You cannot delete your own account.", 409)
    if user["role"] == "admin":
        _keep_one_admin(gate, user_id)
    gate.db.run("DELETE FROM users WHERE id=?", user_id)
    gate.audit.record(session.actor, "user.delete", target=("user", user_id, user["username"]))
    return s.Ok()

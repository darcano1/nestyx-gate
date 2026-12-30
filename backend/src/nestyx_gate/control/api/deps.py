"""Authentication and authorisation of dashboard requests.

Dependencies are ``async`` on purpose: FastAPI runs plain functions in a thread
pool, and the database belongs to the event loop thread.
"""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request, Response

from ...common.errors import GateError, denied
from ..agent_service import AgentService
from ..audit import Actor
from ..db import Row
from ..gate import Gate
from ..security import Throttle, digest, same

COOKIE = "__Host-nestyx_session"
SESSION_MAX = 24 * 3600
SESSION_IDLE = 2 * 3600
CONFIRM_SECONDS = 600
_RANK = {"viewer": 0, "operator": 1, "admin": 2}


def client_ip(request: Request, trusted: tuple[str, ...]) -> str:
    """The peer address, or the last hop a trusted proxy reports."""
    peer = request.client.host if request.client else "0.0.0.0"  # noqa: S104
    if peer in trusted:
        forwarded = request.headers.get("x-forwarded-for", "").split(",")[-1].strip()
        if forwarded:
            return forwarded[:64]
    return peer


async def get_gate(request: Request) -> Gate:
    gate: Gate = request.app.state.gate
    return gate


async def get_service(request: Request) -> AgentService:
    service: AgentService = request.app.state.service
    return service


async def get_throttle(request: Request) -> Throttle:
    throttle: Throttle = request.app.state.throttle
    return throttle


GateDep = Annotated[Gate, Depends(get_gate)]


@dataclass(frozen=True)
class Session:
    user: Row
    id_hash: str
    csrf: str
    confirmed_at: float
    ip: str

    @property
    def actor(self) -> Actor:
        return Actor("user", self.user["id"], self.user["username"], self.ip)

    def require_confirmation(self) -> None:
        """Sensitive changes need a recent password entry."""
        if time.time() - self.confirmed_at > CONFIRM_SECONDS:
            raise denied("Enter your password again to continue.", "confirmation_required")


def create_session(gate: Gate, response: Response, user_id: str, ip: str, user_agent: str) -> str:
    token, csrf, now = secrets.token_urlsafe(32), secrets.token_urlsafe(24), time.time()
    gate.db.insert(
        "web_sessions",
        {
            "id_hash": digest(token),
            "user_id": user_id,
            "csrf": csrf,
            "created_at": now,
            "last_seen_at": now,
            "confirmed_at": now,
            "ip": ip,
            "user_agent": user_agent[:300],
        },
    )
    response.set_cookie(
        COOKIE, token, max_age=SESSION_MAX, httponly=True, secure=True, samesite="strict", path="/"
    )
    return csrf


def active_session(gate: Gate, id_hash: str) -> tuple[Row, Row] | None:
    """Session and user, unless expired, signed out or disabled."""
    row = gate.db.one("SELECT * FROM web_sessions WHERE id_hash=?", id_hash)
    now = time.time()
    if row is None or now - row["created_at"] > SESSION_MAX or now - row["last_seen_at"] > SESSION_IDLE:
        return None
    user = gate.db.one("SELECT * FROM users WHERE id=? AND disabled=0", row["user_id"])
    return (row, user) if user else None


async def current_session(request: Request, gate: GateDep) -> Session:
    unauthenticated = GateError("not_authenticated", "Sign in to continue.", 401)
    token = request.cookies.get(COOKIE)
    if not token:
        raise unauthenticated
    found = active_session(gate, digest(token))
    if found is None:
        raise unauthenticated
    row, user = found
    now = time.time()
    if request.method not in ("GET", "HEAD") and not same(
        request.headers.get("x-csrf-token", ""), row["csrf"]
    ):
        raise denied("The security token is missing or outdated. Reload the page.", "csrf_failed")
    if now - row["last_seen_at"] > 60 and request.url.path != "/api/events":
        gate.db.run("UPDATE web_sessions SET last_seen_at=? WHERE id_hash=?", now, row["id_hash"])
    return Session(
        user,
        row["id_hash"],
        row["csrf"],
        row["confirmed_at"],
        client_ip(request, gate.config.trusted_proxies),
    )


SessionDep = Annotated[Session, Depends(current_session)]


def _role(minimum: str) -> object:
    async def check(session: SessionDep) -> Session:
        if _RANK[session.user["role"]] < _RANK[minimum]:
            raise denied(f"This needs the role '{minimum}'.", "role_required")
        return session

    return Depends(check)


Viewer = SessionDep
Operator = Annotated[Session, _role("operator")]
Admin = Annotated[Session, _role("admin")]

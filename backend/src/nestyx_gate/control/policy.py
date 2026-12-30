"""Which agent may do what on which server. Deny by default."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..common.errors import GateError, denied, not_found
from ..common.remote import check_template, clean_path
from .db import Database, Row

Mode = Literal["read_only", "restricted", "workflows", "full"]
Operation = Literal["command", "upload", "workflow", "session"]

#: From most to least restrictive; decides between several group grants.
STRICTNESS: tuple[Mode, ...] = ("read_only", "restricted", "workflows", "full")


class Rules(BaseModel):
    """The adjustable part of a policy."""

    model_config = ConfigDict(extra="forbid")

    allowed_commands: list[str] = Field(default_factory=list, max_length=200)
    allowed_paths: list[str] = Field(default_factory=list, max_length=50)
    allow_upload: bool = False
    require_approval: list[Operation] = Field(default_factory=list)
    max_command_seconds: int = Field(600, ge=5, le=3600)
    max_job_seconds: int = Field(14400, ge=60, le=172800)

    @field_validator("allowed_commands")
    @classmethod
    def _commands(cls, value: list[str]) -> list[str]:
        problems = []
        for number, template in enumerate(value, 1):
            try:
                check_template(template)
            except GateError as exc:
                problems.append(f"Command {number}: {exc.message}")
        if problems:
            raise ValueError(" ".join(problems))
        return value

    @field_validator("allowed_paths")
    @classmethod
    def _paths(cls, value: list[str]) -> list[str]:
        cleaned = [clean_path(p) for p in value]
        if None in cleaned:
            raise ValueError("Allowed directories must be absolute paths without '..'.")
        return [p for p in cleaned if p]


class PolicyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=80)
    description: str = Field("", max_length=1000)
    mode: Mode
    rules: Rules = Field(default_factory=Rules)

    @model_validator(mode="after")
    def _consistent(self) -> PolicyInput:
        if self.mode == "restricted" and not self.rules.allowed_commands:
            raise ValueError("A restricted policy needs at least one allowed command.")
        if self.mode == "read_only" and self.rules.allow_upload:
            raise ValueError("A read-only policy cannot allow uploads.")
        if self.mode != "full" and self.rules.allow_upload and not self.rules.allowed_paths:
            raise ValueError("Uploads need at least one allowed directory.")
        return self


@dataclass(frozen=True)
class Access:
    """The one effective permission of an agent on a server."""

    policy_id: str
    policy_name: str
    mode: Mode
    rules: Rules
    source: str  # "server" or the group name
    expires_at: float | None

    @property
    def roots(self) -> list[str] | None:
        """Directories for file access; None means unrestricted."""
        if self.mode == "full" and not self.rules.allowed_paths:
            return None
        return self.rules.allowed_paths

    def needs_approval(self, operation: Operation) -> bool:
        return operation in self.rules.require_approval

    def allows(self, operation: Operation) -> bool:
        return {
            "command": self.mode in ("restricted", "full"),
            "workflow": self.mode in ("workflows", "full"),
            "session": self.mode == "full",
            # Read-only means it, whatever a stored rule says.
            "upload": self.mode == "full" or (self.mode != "read_only" and self.rules.allow_upload),
        }[operation]

    def require(self, operation: Operation) -> None:
        if not self.allows(operation):
            hint = {
                "command": "Use run_diagnostic, or execute_workflow if workflows are available.",
                "workflow": "Ask an administrator for a policy that includes deployment workflows.",
                "session": "Interactive sessions need full access. Use execute_command or start_job.",
                "upload": "Ask an administrator to allow uploads in the access policy.",
            }[operation]
            raise denied(
                f"The access mode '{self.mode}' does not include this operation. {hint}",
                "operation_not_allowed",
            )

    def summary(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "allowed_commands": self.rules.allowed_commands if self.mode == "restricted" else [],
            "allowed_directories": self.roots if self.roots is not None else "all",
            "uploads": self.allows("upload"),
            "approval_required_for": self.rules.require_approval,
            "expires_at": self.expires_at,
        }


class PolicyEngine:
    def __init__(self, db: Database) -> None:
        self._db = db

    def full_access_enabled(self) -> bool:
        return bool(self._db.setting("full_access_enabled", False))

    def _access(self, row: Row) -> Access:
        mode: Mode = row["mode"]
        return Access(
            policy_id=row["policy_id"],
            policy_name=row["policy_name"],
            mode=mode,
            rules=Rules.model_validate(row["rules"]),
            source=row["group_name"] or "server",
            expires_at=row["expires_at"],
        )

    def effective(self, agent_id: str, server_id: str) -> Access | None:
        """Server grant first; otherwise the strictest group grant."""
        rows = self._db.all(
            """
            SELECT g.server_id, g.expires_at, p.id AS policy_id, p.name AS policy_name, p.mode, p.rules,
                   gr.name AS group_name
            FROM grants g JOIN policies p ON p.id = g.policy_id LEFT JOIN groups gr ON gr.id = g.group_id
            WHERE g.agent_id = ? AND (g.expires_at IS NULL OR g.expires_at > ?)
              AND (g.server_id = ? OR g.group_id IN (SELECT group_id FROM server_groups WHERE server_id = ?))
            """,
            agent_id,
            time.time(),
            server_id,
            server_id,
        )
        if not rows:
            return None
        direct = [r for r in rows if r["server_id"]]
        candidates = [self._access(r) for r in (direct or rows)]
        # More approvals and a stricter mode win; the name makes ties stable.
        chosen = min(
            candidates,
            key=lambda a: (STRICTNESS.index(a.mode), -len(a.rules.require_approval), a.policy_name),
        )
        if chosen.mode == "full" and not self.full_access_enabled():
            return None
        return chosen

    def visible_servers(self, agent_id: str) -> list[tuple[Row, Access]]:
        found = []
        for server in self._db.all("SELECT * FROM servers ORDER BY alias"):
            access = self.effective(agent_id, server["id"])
            if access:
                found.append((server, access))
        return found

    def server_for(self, agent_id: str, reference: str) -> tuple[Row, Access]:
        """Find a server by alias or id. Unknown and unauthorised look the same."""
        server = self._db.one("SELECT * FROM servers WHERE alias = ? OR id = ?", reference, reference)
        access = self.effective(agent_id, server["id"]) if server else None
        if server is None or access is None:
            raise not_found("server")
        return server, access

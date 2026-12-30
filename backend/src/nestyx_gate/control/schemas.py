"""Request and response models of the dashboard API."""

from __future__ import annotations

import ipaddress
import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..common.remote import clean_path
from .policy import Mode, Operation, Rules
from .workflows import Parameter, Step

Role = Literal["admin", "operator", "viewer"]
Platform = Literal["linux", "macos", "windows"]
VpnKind = Literal["wireguard", "openvpn"]
VpnState = Literal["down", "connecting", "up", "degraded", "failed", "unknown"]
ExecutionState = Literal["running", "succeeded", "failed", "timed_out", "cancelled", "lost"]
ExecutionKind = Literal["command", "diagnostic", "job", "workflow", "session"]
Name = Annotated[str, Field(min_length=1, max_length=80)]


class In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SecretIn(BaseModel):
    """Requests that carry secrets: never strip or echo them."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class Ok(BaseModel):
    ok: bool = True


# -- accounts -----------------------------------------------------------------


class SetupStatus(BaseModel):
    needs_setup: bool


class SetupIn(SecretIn):
    token: str = Field(max_length=200)
    username: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{1,39}$")
    password: str = Field(max_length=256)


class LoginIn(SecretIn):
    username: str = Field(max_length=40)
    password: str = Field(max_length=256)


class ConfirmIn(SecretIn):
    password: str = Field(max_length=256)


class ChangePasswordIn(SecretIn):
    current_password: str = Field(max_length=256)
    new_password: str = Field(max_length=256)


class Me(BaseModel):
    id: str
    username: str
    role: Role
    csrf_token: str
    version: str


class UserOut(BaseModel):
    id: str
    username: str
    role: Role
    disabled: bool
    created_at: float
    last_login_at: float | None


class UserIn(SecretIn):
    username: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{1,39}$")
    password: str = Field(max_length=256)
    role: Role


class UserPatch(SecretIn):
    role: Role | None = None
    disabled: bool | None = None
    password: str | None = Field(None, max_length=256)


# -- networks -----------------------------------------------------------------


class Finding(BaseModel):
    level: Literal["info", "warning", "error"]
    code: str
    message: str
    line: int | None = None


class VpnFile(SecretIn):
    kind: VpnKind
    text: str = Field(min_length=1, max_length=512 * 1024)
    #: Files referenced by an .ovpn, by file name.
    attachments: dict[str, str] = Field(default_factory=dict, max_length=10)


class VpnValidation(BaseModel):
    ok: bool
    findings: list[Finding]
    public: dict[str, Any]


class VpnConfiguration(VpnFile):
    username: str | None = Field(None, max_length=1024)
    password: str | None = Field(None, max_length=1024)
    key_passphrase: str | None = Field(None, max_length=1024)


class VpnIn(VpnConfiguration):
    name: Name
    description: str = Field("", max_length=1000)
    dns: list[str] = Field(default_factory=list, max_length=4)
    idle_timeout: int = Field(300, ge=30, le=86400)
    always_on: bool = False

    @field_validator("dns")
    @classmethod
    def _dns(cls, value: list[str]) -> list[str]:
        return _addresses(value)


class VpnPatch(In):
    name: Name | None = None
    description: str | None = Field(None, max_length=1000)
    dns: list[str] | None = Field(None, max_length=4)
    idle_timeout: int | None = Field(None, ge=30, le=86400)
    always_on: bool | None = None

    @field_validator("dns")
    @classmethod
    def _dns(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else _addresses(value)


class Reference(BaseModel):
    id: str
    name: str


class VpnStatus(BaseModel):
    state: VpnState
    reason: str | None = None
    message: str | None = None
    leases: int = 0
    rx_bytes: int = 0
    tx_bytes: int = 0
    last_handshake: float | None = None
    connected_at: float | None = None
    idle_since: float | None = None


class VpnOut(BaseModel):
    id: str
    name: str
    description: str
    kind: VpnKind
    public: dict[str, Any]
    findings: list[Finding]
    dns: list[str]
    idle_timeout: int
    always_on: bool
    created_at: float
    updated_at: float
    status: VpnStatus
    servers: list[Reference]


class VpnDiagnostics(BaseModel):
    device: str
    addresses: list[dict[str, Any]]
    routes: list[dict[str, Any]]
    firewall: str
    log: list[str]


class Disconnect(In):
    force: bool = False


# -- inventory ----------------------------------------------------------------


class CredentialImport(SecretIn):
    name: Name
    private_key: str = Field(min_length=1, max_length=64 * 1024)
    passphrase: str | None = Field(None, max_length=1024)


class CredentialGenerate(In):
    name: Name


class CredentialOut(BaseModel):
    id: str
    name: str
    algorithm: str
    fingerprint: str
    public_key: str
    generated: bool
    created_at: float
    servers: list[Reference]


class GroupIn(In):
    name: Name
    description: str = Field("", max_length=1000)


class GroupOut(BaseModel):
    id: str
    name: str
    description: str
    servers: list[Reference]


class HostKey(BaseModel):
    algorithm: str = Field(max_length=100)
    fingerprint: str = Field(max_length=200)
    public_key: str = Field(max_length=20000)


class ScanIn(In):
    host: str = Field(min_length=1, max_length=253)
    port: int = Field(22, ge=1, le=65535)
    vpn_id: str | None = None

    @field_validator("host")
    @classmethod
    def _host(cls, value: str) -> str:
        return _hostname(value)


class ScanOut(BaseModel):
    host_keys: list[HostKey]


class DirectoryEntry(In):
    path: str = Field(min_length=1, max_length=1000)
    description: str = Field("", max_length=500)

    @field_validator("path")
    @classmethod
    def _path(cls, value: str) -> str:
        path = clean_path(value)
        if path is None:
            raise ValueError("Use an absolute path without '..'.")
        return path


class RepositoryEntry(In):
    path: str = Field(min_length=1, max_length=1000)
    url: str = Field("", max_length=500)
    branch: str = Field("", max_length=200)
    description: str = Field("", max_length=500)

    @field_validator("url")
    @classmethod
    def _url(cls, value: str) -> str:
        if re.search(r"://[^/@]*:[^/@]*@", value):
            raise ValueError("The URL contains a password. Agents can read this field; remove it.")
        return value


class _ServerFields(SecretIn):
    alias: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
    name: Name
    description: str = Field("", max_length=2000)
    environment: str = Field("other", pattern=r"^[a-z0-9][a-z0-9-]{0,30}$")
    tags: list[Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,40}$")]] = Field(
        default_factory=list, max_length=20
    )
    host: str = Field(min_length=1, max_length=253)
    port: int = Field(22, ge=1, le=65535)
    username: str = Field(min_length=1, max_length=100, pattern=r"^[^\s\x00-\x1f]+$")
    platform: Platform = "linux"
    login_shell: bool = False
    vpn_id: str | None = None
    group_ids: list[str] = Field(default_factory=list, max_length=50)
    directories: list[DirectoryEntry] = Field(default_factory=list, max_length=50)
    repositories: list[RepositoryEntry] = Field(default_factory=list, max_length=50)
    deployment_notes: str = Field("", max_length=20000)

    @field_validator("host")
    @classmethod
    def _host(cls, value: str) -> str:
        return _hostname(value)


class ServerIn(_ServerFields):
    auth_kind: Literal["key", "password"]
    credential_id: str | None = None
    #: Required when the server is created or when user, host or port change.
    password: str | None = Field(None, max_length=1024)
    host_keys: list[HostKey] = Field(min_length=1, max_length=6)

    @model_validator(mode="after")
    def _auth(self) -> ServerIn:
        if self.auth_kind == "key" and not self.credential_id:
            raise ValueError("Choose an SSH key.")
        return self


class TestResult(BaseModel):
    ok: bool
    at: float
    code: str | None = None
    message: str | None = None
    latency_ms: int | None = None
    server_version: str | None = None
    platform: str | None = None


class ServerOut(BaseModel):
    id: str
    alias: str
    name: str
    description: str
    environment: str
    tags: list[str]
    host: str
    port: int
    username: str
    platform: Platform
    login_shell: bool
    auth_kind: Literal["key", "password"]
    credential: Reference | None
    vpn: Reference | None
    groups: list[Reference]
    host_keys: list[HostKey]
    directories: list[DirectoryEntry]
    repositories: list[RepositoryEntry]
    deployment_notes: str
    last_test: TestResult | None
    created_at: float
    updated_at: float


# -- agents and access --------------------------------------------------------


class AgentIn(In):
    name: Name
    description: str = Field("", max_length=1000)
    allowed_networks: list[str] = Field(default_factory=list, max_length=50)

    @field_validator("allowed_networks")
    @classmethod
    def _networks(cls, value: list[str]) -> list[str]:
        try:
            return [str(ipaddress.ip_network(v, strict=False)) for v in value]
        except ValueError:
            raise ValueError("Enter networks such as 192.0.2.0/24 or single addresses.") from None


class AgentPatch(In):
    name: Name | None = None
    description: str | None = Field(None, max_length=1000)
    allowed_networks: list[str] | None = Field(None, max_length=50)
    disabled: bool | None = None

    @field_validator("allowed_networks")
    @classmethod
    def _networks(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else AgentIn._networks(value)


class TokenOut(BaseModel):
    id: str
    label: str
    created_at: float
    expires_at: float
    revoked_at: float | None
    last_used_at: float | None
    last_ip: str | None


class AgentOut(BaseModel):
    id: str
    name: str
    description: str
    disabled: bool
    allowed_networks: list[str]
    created_at: float
    last_seen_at: float | None
    tokens: list[TokenOut]
    grants: int
    running: int


class TokenIn(In):
    label: Name
    expires_in_days: int = Field(90, ge=1, le=365)


class TokenCreated(TokenOut):
    #: Shown once; only its hash is stored.
    token: str


class EffectiveAccess(BaseModel):
    server: Reference
    policy: Reference | None
    mode: Mode | None
    source: str | None
    expires_at: float | None


class ClientConfig(BaseModel):
    client: Literal["claude-code", "opencode", "codex", "stdio"]
    title: str
    file: str | None
    language: str
    content: str
    note: str


class PolicyOut(BaseModel):
    id: str
    name: str
    description: str
    mode: Mode
    rules: Rules
    grants: int
    created_at: float
    updated_at: float


class GrantIn(In):
    agent_id: str
    server_id: str | None = None
    group_id: str | None = None
    policy_id: str
    expires_at: float | None = None

    @model_validator(mode="after")
    def _scope(self) -> GrantIn:
        if (self.server_id is None) == (self.group_id is None):
            raise ValueError("Choose either a server or a group.")
        return self


class GrantOut(BaseModel):
    id: str
    agent: Reference
    server: Reference | None
    group: Reference | None
    policy: Reference
    mode: Mode
    expires_at: float | None
    created_at: float


class WorkflowOut(BaseModel):
    id: str
    name: str
    description: str
    directory: str | None
    parameters: list[Parameter]
    steps: list[Step]
    timeout: int
    servers: list[Reference]
    created_at: float
    updated_at: float


# -- operations ---------------------------------------------------------------


class ApprovalOut(BaseModel):
    id: str
    agent: Reference
    server: Reference
    operation: Operation
    summary: str
    state: Literal["pending", "approved", "denied", "used", "expired"]
    reason: str
    created_at: float
    expires_at: float
    decided_by: str | None
    decided_at: float | None


class Decision(In):
    approve: bool
    reason: str = Field("", max_length=500)


class ExecutionOut(BaseModel):
    id: str
    kind: ExecutionKind
    agent_id: str
    agent_name: str
    server_id: str
    server_alias: str
    workflow_id: str | None
    title: str
    command: str
    state: ExecutionState
    reason: str | None
    #: Why it has to stop. Together with the state 'running': not yet confirmed by the server.
    stop_requested: str | None
    exit_code: int | None
    timeout: int
    started_at: float
    finished_at: float | None


class ExecutionPage(BaseModel):
    items: list[ExecutionOut]
    next_before: float | None


class OutputPart(BaseModel):
    text: str
    next: int
    total: int
    dropped: bool


class ExecutionOutput(BaseModel):
    state: ExecutionState
    available: bool
    stdout: OutputPart
    stderr: OutputPart
    partial: str = ""


class AuditOut(BaseModel):
    seq: int
    ts: float
    actor_type: Literal["user", "agent", "system"]
    actor_id: str | None
    actor_name: str
    action: str
    target_type: str | None
    target_id: str | None
    target_name: str | None
    outcome: str
    ip: str | None
    detail: dict[str, Any]


class AuditPage(BaseModel):
    items: list[AuditOut]
    next_before: int | None


class AuditCheck(BaseModel):
    ok: bool
    checked: int
    broken_at: int | None


class SettingsModel(In):
    full_access_enabled: bool
    requests_per_minute: int = Field(ge=10, le=6000)
    max_parallel_operations: int = Field(ge=1, le=50)
    approval_minutes: int = Field(ge=1, le=1440)
    session_idle_minutes: int = Field(ge=1, le=240)
    session_max_minutes: int = Field(ge=5, le=1440)
    max_transfer_mb: int = Field(ge=1, le=10240)
    job_retention_days: int = Field(ge=1, le=365)
    audit_retention_days: int = Field(ge=30, le=3650)


class KillSwitchIn(In):
    active: bool
    reason: str = Field("", max_length=500)


class KillSwitchOut(Ok):
    #: False: running work could not be confirmed as stopped. New work is blocked anyway.
    worker_reached: bool
    #: Jobs on servers that did not answer. The gateway keeps trying to stop them.
    unconfirmed: int


class Checklist(BaseModel):
    vpn: bool
    server: bool
    tested: bool
    agent: bool
    grant: bool
    first_call: bool


class Overview(BaseModel):
    version: str
    executor_connected: bool
    kill_switch: bool
    full_access_enabled: bool
    vault: dict[str, Any] | None
    servers: int
    vpns: int
    vpns_up: int
    agents: int
    pending_approvals: int
    running: list[ExecutionOut]
    recent: list[ExecutionOut]
    denied_24h: int
    operations_24h: int
    expiring_tokens: int
    checklist: Checklist


# -- helpers ------------------------------------------------------------------


def _addresses(value: list[str]) -> list[str]:
    try:
        return [str(ipaddress.ip_address(v)) for v in value]
    except ValueError:
        raise ValueError("DNS servers must be IP addresses.") from None


_HOST = re.compile(r"(?=.{1,253}$)[A-Za-z0-9_][A-Za-z0-9_-]{0,62}(?:\.[A-Za-z0-9_][A-Za-z0-9_-]{0,62})*\.?")


def _hostname(value: str) -> str:
    value = value.strip().strip("[]")
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        if re.fullmatch(r"[0-9.]+", value) or not _HOST.fullmatch(value):
            raise ValueError("Enter a host name or an IP address.") from None
        return value.lower()
    if address.is_loopback or address.is_link_local or address.is_multicast or address.is_unspecified:
        raise ValueError("Loopback, link-local and multicast addresses are not allowed.")
    return str(address)

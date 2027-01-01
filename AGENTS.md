# Working on Nestyx Gate

Instructions for AI agents and humans contributing to this repository. Read
[ARCHITECTURE.md](ARCHITECTURE.md) and [THREAT_MODEL.md](THREAT_MODEL.md) first;
[docs/STATUS.md](docs/STATUS.md) says where the work stands.

## Rules that are not negotiable

1. **No read-back of secrets.** Never add an endpoint, tool, IPC method, log line
   or error message that returns a password, private key, VPN configuration or
   token after creation.
2. **No blacklists as a security boundary.** Allowlist and rebuild.
3. **Keep the boundaries.** `mcp` does not import `control` or `executor`;
   `control` does not import `executor.vault`; `netd` imports the standard library
   only. Tests enforce this.
4. **Never build a shell string from input.** Locally use argv arrays. Remotely
   quote with the helpers in `common/remote.py`.
5. **Fail closed.** If a check cannot be performed, the answer is no.
6. **Tell the truth in docs/STATUS.md.** A feature is done when a test exercises
   it. Say what was not tested.
7. **Synthetic data only.** Documentation ranges (`192.0.2.0/24`,
   `198.51.100.0/24`, `203.0.113.0/24`, `2001:db8::/32`) and `example.com`. No
   real hosts, keys or personal data, not even in commit messages.

## Commands

The backend and the lab need Linux (a VM or WSL2 with systemd).

```bash
cd backend && python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/mypy
.venv/bin/pytest tests/unit              # no privileges
sudo .venv/bin/pytest tests/lab          # real sshd, WireGuard, OpenVPN in namespaces
.venv/bin/pytest tests/servers           # also on macOS and Windows, see lab/account.sh

cd frontend && npm ci && npm run lint && npm run typecheck && npm run build
npm run e2e                              # Playwright against a running gateway
```

## Conventions

* Python 3.12+, type hints everywhere, `ruff` for lint and format, `mypy`.
* TypeScript strict. User-visible strings go through i18n; English is the source.
* SQL migrations are append-only: `control/migrations/NNNN_name.sql`.
* Errors shown to agents or administrators have a stable `code` and a sentence
  that says what to do next.
* Commits: imperative mood, one topic. No generated files.

## Where things live

| Topic | Path |
| --- | --- |
| Agent-facing contract (one model per tool) | `backend/src/nestyx_gate/common/tools.py` |
| Remote command building, diagnostics | `backend/src/nestyx_gate/common/remote.py` |
| Agent operations and authorisation | `backend/src/nestyx_gate/control/agent_service.py` |
| Policy decisions | `backend/src/nestyx_gate/control/policy.py` |
| Encryption | `backend/src/nestyx_gate/executor/vault.py` |
| VPN file validation | `backend/src/nestyx_gate/executor/vpnconf.py` |
| Tunnel lifecycle | `backend/src/nestyx_gate/executor/tunnels.py` |
| SSH, jobs, sessions, SFTP | `backend/src/nestyx_gate/executor/` |
| Privileged helper | `backend/src/nestyx_gate/netd/` |
| MCP tools | `backend/src/nestyx_gate/mcp/server.py` |

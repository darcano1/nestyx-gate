# Connect an AI client

You need three things from the dashboard:

1. **An agent and its token** (*AI agents*). The token is shown once.
2. **A grant** for at least one server, otherwise the agent sees an empty list.
3. **The CA certificate** (*Settings → Download CA certificate*), unless you
   installed your own publicly trusted certificate.

The examples use `gate.example.com`; the dashboard shows them with your address.

Keep the token in an environment variable. None of the configurations below
contains it, so they are safe to commit or share.

```bash
export NESTYX_GATE_TOKEN='ngt_…'        # Linux, macOS
```

```powershell
$env:NESTYX_GATE_TOKEN = 'ngt_…'        # Windows PowerShell, current window
```

## Claude Code

```bash
claude mcp add --transport http nestyx-gate https://gate.example.com:8444/mcp --header 'Authorization: Bearer ${NESTYX_GATE_TOKEN}'
```

Keep the **single** quotes: Claude Code then stores the variable name and reads
the token when it starts. With double quotes your shell would write the token
itself into the configuration file.

Trust the certificate and check:

```bash
export NODE_EXTRA_CA_CERTS=/path/to/nestyx-gate-ca.crt
claude mcp list        # nestyx-gate: … ✔ Connected
```

You can also set `NODE_EXTRA_CA_CERTS` permanently in the `env` block of
`~/.claude/settings.json`.

## OpenCode

`opencode.jsonc` in the project, or `~/.config/opencode/opencode.jsonc`:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "nestyx-gate": {
        "type": "remote",
        "url": "https://gate.example.com:8444/mcp",
        "oauth": false,
        "headers": { "Authorization": "Bearer {env:NESTYX_GATE_TOKEN}" }
      }
    }
  }
}
```

This is the OpenCode 2 format. OpenCode runs a background service, and that
process makes the connection: set both `NESTYX_GATE_TOKEN` and
`NODE_EXTRA_CA_CERTS` before the service starts. Check with `opencode mcp list`.

## Codex

`~/.codex/config.toml`:

```toml
[mcp_servers.nestyx-gate]
url = "https://gate.example.com:8444/mcp"
bearer_token_env_var = "NESTYX_GATE_TOKEN"
tool_timeout_sec = 90
```

```bash
export CODEX_CA_CERTIFICATE=/path/to/nestyx-gate-ca.crt
```

`codex mcp list` shows the configuration but does not connect. Start Codex and
use `/mcp` to see the tools.

## Any other client

Clients with Streamable HTTP need the URL and the header
`Authorization: Bearer <token>`.

Clients that can only start a program use the connector: one Python file (3.9 or
later) without dependencies, attached to every release.

```json
{
  "mcpServers": {
    "nestyx-gate": {
      "command": "python3",
      "args": ["/path/to/nestyx_gate_connect.py", "--url", "https://gate.example.com:8444/mcp",
               "--ca-file", "/path/to/nestyx-gate-ca.crt"]
    }
  }
}
```

It reads the token from `NESTYX_GATE_TOKEN` in the environment of the client.

## First test

Ask the agent: *“Use nestyx-gate to list the servers and check their disk
usage.”* You should see the calls appear in *Audit logs*.

## When it does not work

| Message | Meaning |
| --- | --- |
| `self signed certificate in certificate chain`, `certificate not trusted` | The client does not know the CA. See the variable for your client above. |
| HTTP 401 | Token wrong, expired or revoked, or the agent is disabled. |
| HTTP 403 | The agent's address is not in its *allowed networks*. |
| HTTP 421 | You use a name the gateway does not know. Run `sudo nestyx-gate tls renew --host NAME --host OTHER` with *all* names, then `sudo systemctl restart nestyx-gate.target`. |
| Empty server list | The agent has no grant. |
| `kill_switch_active` | An administrator stopped all agent activity. |

## Verified combinations

Checked on 2026-12-30 against the lab gateway with its private CA. Each client
was also checked *without* the CA and refused to connect.

| Client | What was run |
| --- | --- |
| Claude Code 2.1.358, Windows | `claude mcp list`; a real agent run that listed servers, read a directory, was refused `/etc/shadow` and followed a job |
| OpenCode 2.6.7, Windows | `opencode mcp list` through its server |
| Codex CLI 0.180.0, Windows | tool list and a `list_servers` call through `codex app-server`; no model run |
| Official MCP Python SDK, Linux | protocol 2026-07-28 and the older `initialize` handshake, over HTTP and through the connector (automated test) |

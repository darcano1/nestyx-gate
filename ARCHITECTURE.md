# Architecture

Nestyx Gate lets AI agents operate remote servers without ever holding the
credentials, the network configuration or the authority to widen their own
access. This document describes how the pieces fit together and *why* the
boundaries sit where they do. Threats and residual risks live in
[THREAT_MODEL.md](THREAT_MODEL.md).

## Processes and trust boundaries

One product, four processes, four Unix identities. The split follows security
boundaries, not features: each process holds exactly one dangerous thing.

```
 AI client ──HTTPS──▶ ┌───────────────┐
 (Bearer token)  8444 │ mcp           │  nestyx-mcp      no DB, no vault, no network policy
                      └──────┬────────┘
                             │ agent.sock           (peer uid must be nestyx-mcp)
 Browser ───HTTPS──▶  ┌──────▼────────┐
 (session cookie) 8443│ control       │  nestyx-control  owns control.db; decides; cannot decrypt
                      └──────┬────────┘
                             │ executor.sock        (peer uid must be nestyx-control)
                      ┌──────▼────────┐
                      │ executor      │  nestyx-exec     owns vault.db + master key; speaks SSH
                      └──────┬────────┘
                             │ netd.sock            (peer uid must be nestyx-exec)
                      ┌──────▼────────┐
                      │ netd          │  root, 5 capabilities; owns tunnel namespaces
                      └──────┬────────┘
                             └─ openvpn (nestyx-ovpn, zero capabilities)
```

| Process | Holds | Deliberately does **not** hold |
| --- | --- | --- |
| `mcp` | TLS key, MCP protocol state | database, vault, tokens at rest, policy |
| `control` | accounts, policies, inventory, audit log | master key, any way to read a secret back |
| `executor` | master key, vault, live SSH connections | web listener, policy, elevated privileges |
| `netd` | `CAP_NET_ADMIN`, `CAP_SYS_ADMIN`, … | parsers for untrusted files, TCP listener, third-party code |

Every hop authenticates its peer with `SO_PEERCRED`, so the kernel vouches for
the caller's uid. There is no shared secret between processes to leak.

### Why the executor cannot be asked for a secret

The executor IPC has `secret.put`, `secret.generate_key`, `secret.delete` and
`secret.describe`. There is no `get`. A fully compromised web backend can use
servers that are already configured (it is the policy authority), but it cannot
read out a private key or a VPN configuration. SSH passwords are additionally
bound inside the ciphertext to the user, host, port, VPN and host keys they were
entered for, so a compromised backend cannot replay one against a host of its
choosing.

### Why netd is standard library only

`netd` is the only privileged component. It has no third-party dependency, reads
no configuration format invented elsewhere, runs commands with argv arrays only
and exposes five methods: `tunnel.create`, `tunnel.destroy`, `tunnel.status`,
`tunnel.diagnostics` and `socket.open`. It re-validates everything the executor
already validated.

## Network isolation

Each VPN gets an anonymous Linux network namespace that contains **only** the
loopback device and the tunnel device.

```
 host namespace                               tunnel namespace (one per VPN)
┌─────────────────────────────┐              ┌──────────────────────────────┐
│ encrypted UDP/TCP transport │              │ lo                           │
│ of WireGuard / OpenVPN      │◀════════════▶│ ngt…  default route → tunnel │
│ host routes: untouched      │              │ nftables: out tcp + dns only │
└─────────────────────────────┘              └──────────────────────────────┘
```

* **WireGuard** – the interface is created in the host namespace and then moved.
  The kernel keeps the encrypted UDP socket where the interface was born, so
  cleartext only ever exists inside the tunnel namespace.
* **OpenVPN** – netd pre-creates a persistent TUN device owned by the
  unprivileged `nestyx-ovpn` user, starts `openvpn` without any capability,
  with `script-security 0`, `ifconfig-noexec` and `route-noexec`, and moves the
  device into the namespace once the management socket reports `CONNECTED`. The
  process itself stays in the host namespace, where the table `nestyx_gate_<uid>`
  lets it send only to its own VPN server. The table matches no other user.

There is no veth pair, no NAT, no `ip_forward` and no change to the host routing
table. This makes two properties structural rather than configured:

* **Overlapping subnets work.** Two VPNs can both use `10.0.0.0/24`; they never
  share a routing table.
* **Failure is closed.** If the tunnel is down, the namespace has no other
  device. There is no alternative path to fall back to.

To reach a server through a VPN the executor asks netd for a socket. netd enters
the namespace, calls `socket()`, returns to the host namespace and passes the
descriptor with `SCM_RIGHTS`. A socket belongs to the namespace it was created
in, so the unprivileged executor can `connect()` it itself. DNS works the same
way: the executor resolves names over a UDP socket opened inside the tunnel,
towards that tunnel's resolvers only.

### Tunnel lifecycle

`down → connecting → up ⇄ degraded → down | failed`

Tunnels are reference counted. Every SSH connection holds a lease; running jobs,
sessions and transfers keep their connection open and therefore their lease. The
idle timer only starts when the lease count reaches zero, so a deployment in
progress can never lose its tunnel to the idle timeout. Always-on tunnels hold a
permanent lease. Unhealthy tunnels with leases are rebuilt with exponential
backoff.

## Request flow

`execute_command` from an agent:

1. `mcp` receives the call and forwards the bearer token plus arguments to
   `control`. It makes no decision.
2. `control` hashes the token, loads the agent, checks kill switch, expiry,
   source network and rate limit.
3. The policy engine finds the single effective grant for *agent × server*.
   No grant means the server does not exist as far as the agent can tell.
4. The mode decides what the request may be (below). Approval, if required, is
   bound to a hash of the request, its target, the policy and what will run. In
   `restricted` mode paths are first resolved on the server and checked again.
5. The audit record is written **before** execution. If it cannot be written,
   the operation does not run.
6. `executor` leases the tunnel, opens or reuses an SSH connection with the
   pinned host key, runs the command, redacts and sanitises output.
7. The result returns marked as untrusted remote data; the audit record is
   completed with outcome and exit code.

## Access modes

| Mode | What the agent can do | How it is enforced |
| --- | --- | --- |
| `read_only` | diagnostics from a fixed catalogue, read files under allowed paths | There is no free-form command. The gateway builds each argv from typed arguments. |
| `restricted` | the above, plus commands matching an administrator's templates | The command is tokenised, matched token by token and **re-quoted**; shell syntax becomes literal text. Allowlist, never blacklist. |
| `workflows` | the above (without commands), plus approved deployment workflows | The agent chooses a workflow and typed parameters, not a command. |
| `full` | anything the SSH account can do, including interactive sessions | Off until an administrator enables it globally *and* assigns it. |

*Approval required* is orthogonal: any mode can require a human decision per
operation class (`command`, `upload`, `workflow`, `session`).

Grants bind an agent to a server or a group. A server grant beats a group grant;
between several groups the most restrictive mode wins.

## Execution

* **Commands** run on a pooled SSH connection, with timeout and cancellation
  (`TERM`, then `KILL`, then channel close).
* **Jobs** on POSIX hosts are detached into their own session on the remote
  machine and write output and exit status to `~/.nestyx-gate/jobs/<id>`. They
  survive an SSH disconnect, a tunnel rebuild and a gateway restart; the
  executor reattaches by offset. A stop is final only after the server confirmed
  that the process group is gone; until then it is stored and repeated. A watchdog
  next to the job enforces the time limit if the gateway never returns. On Windows hosts jobs are attached to the
  connection and are reported as `lost` if it drops.
* **Sessions** are PTY shells addressed by an explicit handle, with idle and
  absolute limits.
* **Transfers** never touch a gateway path. Small files travel in the tool call;
  larger files and directories use a single-use transfer ticket, a short-lived
  URL bound to one server, one remote path, one direction and a size limit.

## Secrets at rest

`AES-256-GCM` throughout, from `pyca/cryptography`.

```
master key (file, outside the database) ─HKDF─▶ KEK ─wraps─▶ DEK (one per secret) ─encrypts─▶ payload
```

The secret id, kind and key id are authenticated as associated data, so
ciphertexts cannot be swapped between rows. Rotating the master key re-wraps the
DEKs without touching payloads. `SecretProvider` is the interface a future
OpenBao or Vault backend would implement.

## MCP surface

The server targets the stateless 2026-07-28 revision of MCP and serves earlier
clients without protocol sessions. All state is held behind explicit handles
(`session_id`, `job_id`) that are bound to the agent that created them. Because
no request relies on a previous one, revoking a token takes effect on the next
request, and the executor terminates whatever is in flight.

Agent tokens are opaque bearer tokens issued by the administrator. The OAuth 2.1
authorization flow described by the MCP specification is optional and is not
implemented yet; see [ROADMAP.md](ROADMAP.md).

## Storage

| Path | Owner | Content |
| --- | --- | --- |
| `/etc/nestyx-gate/gate.toml` | root, world-readable | configuration, no secrets |
| `/etc/nestyx-gate/master.key` | `nestyx-exec` 0400 | master keyring |
| `/etc/nestyx-gate/tls/` | root + `nestyx-tls` | certificate and key |
| `/var/lib/nestyx-gate/control/control.db` | `nestyx-control` 0600 | inventory, policy, audit |
| `/var/lib/nestyx-gate/executor/vault.db` | `nestyx-exec` 0600 | encrypted secrets |
| `/var/lib/nestyx-gate/executor/spool/` | `nestyx-exec` 0700 | redacted job output |
| `/opt/nestyx-gate/releases/<version>/` | root | immutable release: venv, web assets |
| `/opt/nestyx-gate/current` | root | symlink to the active release |

SQLite in WAL mode, migrated by numbered SQL files. Migrations run in a
transaction and a pre-migration copy is kept for rollback.

## Service interface

All four processes come from one Python package and one entry point.

| Command | Unit | User |
| --- | --- | --- |
| `nestyx-gate serve control` | `nestyx-gate-control.service` | `nestyx-control` |
| `nestyx-gate serve mcp` | `nestyx-gate-mcp.service` | `nestyx-mcp` |
| `nestyx-gate serve executor` | `nestyx-gate-executor.service` | `nestyx-exec` |
| `nestyx-gate serve netd` | `nestyx-gate-netd.service` | root, bounded capabilities |

Administrative subcommands, run as root:

| Command | Purpose |
| --- | --- |
| `nestyx-gate init [--host NAME]…` | Create config, master key, TLS certificate and setup token; idempotent |
| `nestyx-gate setup-token` | Print the one-time token that authorises creating the first administrator |
| `nestyx-gate migrate` | Apply database migrations |
| `nestyx-gate doctor` | Check permissions, kernel features, services and sockets |
| `nestyx-gate backup create FILE` / `restore FILE` | Encrypted backup (passphrase from prompt, `--passphrase-file` or stdin) |
| `nestyx-gate vault rotate-key` | Rotate the master key (executor stopped) |
| `nestyx-gate tls renew [--host NAME]…` | Reissue the server certificate |
| `nestyx-gate admin reset-password USER` | Recover access to the dashboard |

`GET /healthz` on both HTTPS ports returns 200 without authentication and
discloses nothing but `{"status":"ok"}`.

## Technology choices

| Choice | Reason |
| --- | --- |
| Python 3.12+ | `os.setns`/`os.unshare` in the standard library; Debian 13, Ubuntu 24.04 and later |
| Official MCP SDK v2 | Implements the stateless revision and older clients from one endpoint |
| AsyncSSH | Mature; accepts an already connected socket, which the namespace design needs. EPL-2.0/GPL-2.0+, used unmodified as a dependency |
| `sqlite3` + SQL migrations | One writer, sub-millisecond queries; an ORM would add weight, not safety |
| FastAPI, React, TypeScript, Tailwind | Typed contract from the backend models to the dashboard |
| No Redis, no broker, no container runtime | Not needed for one node with 2 vCPU and 2 GB RAM |

## Repository layout

```
backend/     Python package nestyx_gate (common, control, mcp, executor, netd) and tests
connector/   stdio bridge for MCP clients without Streamable HTTP; standard library only
frontend/    dashboard
deploy/      systemd units, native installer, Proxmox VM and LXC installers, Docker
lab/         isolated integration lab: namespaces, sshd, WireGuard and OpenVPN servers
docs/        user and operator documentation
```

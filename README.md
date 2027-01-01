<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.svg">
    <img src="docs/assets/logo.svg" alt="Nestyx Gate" width="320">
  </picture>
</p>

<p align="center"><strong>Give AI agents access to your servers. Keep the keys.</strong></p>

Nestyx Gate is a self-hosted gateway between AI agents and your infrastructure.
Claude Code, OpenCode, Codex or any other MCP client asks it to run a command,
follow a deployment or read a file. The gateway checks your policy, opens the
right VPN, connects over SSH and returns the result. The agent never receives an
SSH key, a password or a VPN file.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/screenshots/overview-dark.png">
  <img src="docs/assets/screenshots/overview.png" alt="Overview: a waiting request, a denied one, a running job with its stop button, and recent activity of two agents">
</picture>

> **Status: first release, 0.1.** The security design is documented and tested in
> an isolated lab, but it has not had an external audit. Read
> [what was tested and what was not](docs/STATUS.md) before you rely on it.

## Why

Giving an agent SSH access usually means putting a private key where the agent can
read it. From then on, anything that misleads the agent (a poisoned README, a
crafted log line) can take the key along, and you cannot tell the agent's work
from your own.

With Nestyx Gate:

* **Credentials stay in the gateway.** There is no tool, API or export that
  returns one. They are encrypted, and the process that holds them has no network
  listener.
* **You decide per agent and server.** Read-only, a list of allowed commands,
  prepared deployment workflows, or a full shell. Approval by a person is
  optional for each kind of operation. The default is no access.
* **Every VPN is separate.** Import WireGuard and OpenVPN files from several
  customers, even with the same addresses. Each gets its own network namespace;
  the routes of the gateway never change, and nothing leaks out when a tunnel
  drops.
* **You can see and stop everything.** Live output, an audit log with integrity
  check, instant revocation, one switch for all.

| A person decides on the exact request | The output of a job while it runs |
| --- | --- |
| ![A workflow of an agent waits for approval, with its complete text](docs/assets/screenshots/approval.png) | ![Details and live output of a running job](docs/assets/screenshots/job-dark.png) |

## How it works

```
 AI agent ──MCP/HTTPS──▶ mcp ──▶ control ──▶ executor ──▶ SSH ──▶ servers
 (token only)                    policy       vault        │
                                 audit        SSH          └─ one namespace per VPN
 You ──────dashboard───────────▶                              (WireGuard, OpenVPN)
```

Four small processes run under four system users. Only one is privileged: it
manages tunnels, accepts five kinds of request and uses no third-party code.
[ARCHITECTURE.md](ARCHITECTURE.md) explains the design,
[THREAT_MODEL.md](THREAT_MODEL.md) what it protects against and what it cannot.

## Quick start

You need a Debian 13 or Ubuntu 24.04+ machine, ideally a VM of its own: 2 vCPU,
2 GB RAM, 12 GB disk. On Proxmox VE, [two scripts](docs/proxmox.md) create the VM
or an unprivileged container for you.

```bash
VERSION=0.1.0 ARCH=amd64
base="https://github.com/darcano1/nestyx-gate/releases/download/v$VERSION"
curl -fLO "$base/nestyx-gate-$VERSION-linux-$ARCH.tar.gz" -fLO "$base/SHA256SUMS"
sha256sum --check --ignore-missing SHA256SUMS

tar -xzf "nestyx-gate-$VERSION-linux-$ARCH.tar.gz"
cd "nestyx-gate-$VERSION-linux-$ARCH"
sudo ./install.sh install --host gate.example.com
sudo nestyx-gate setup-token
```

Open `https://gate.example.com:8443` and enter the token. The assistant takes you
through a VPN (optional), the first server, a connection test, an agent and the
configuration of your client. Then ask your agent:

> Use nestyx-gate to list the servers and check their disk usage.

## What agents can do

21 tools: find and describe servers, run diagnostics and commands, start and
follow long jobs, use a terminal, list, read and write files, transfer
directories, read deployment notes and run workflows. Jobs survive a lost
connection and a restart of the gateway. Output is limited in size, cleaned of
terminal tricks and marked as untrusted.

Made for Linux, macOS and Windows servers that run OpenSSH, and tested with all
three: see [Status](docs/STATUS.md). On Windows servers jobs do not survive a lost
connection, and there are no workflows.

## Know the limits

* **A full shell can read whatever the server exposes**: `.env` files, databases,
  cloud credentials. Prefer the narrower modes and dedicated SSH accounts.
* **Redaction of secrets in output is a safety net**, not a guarantee.
* What an agent reads is sent to its AI provider.

## Documentation

| | |
| --- | --- |
| [Installation](docs/installation.md) | Native, Docker (experimental) |
| [Proxmox VE](docs/proxmox.md) | VM or unprivileged container |
| [Connect a client](docs/clients.md) | Claude Code, OpenCode, Codex, others |
| [Administration](docs/administration.md) | Servers, VPNs, policies, workflows, approvals |
| [Upgrade and backup](docs/upgrade-and-backup.md) | Upgrade, rollback, restore |
| [Status](docs/STATUS.md) · [Roadmap](ROADMAP.md) | Tested, untested, planned |
| [Prior art](docs/research/prior-art.md) | Alternatives, and when to use them |

## Contributing

Bug reports, reviews and tests on real hardware are welcome: see
[CONTRIBUTING.md](CONTRIBUTING.md). Report vulnerabilities
[privately](SECURITY.md).

[Apache-2.0](LICENSE). No telemetry. Nestyx Gate is not affiliated with the
products it works with.

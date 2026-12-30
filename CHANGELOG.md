# Changelog

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
the project uses [semantic versioning](https://semver.org/). Before 1.0, minor
versions may contain breaking changes.

## [Unreleased]

## [0.1.0] - unreleased

First version.

### Added

- MCP endpoint (Streamable HTTP, revision 2026-07-28 and earlier) with 21 tools,
  and a stdio connector for other clients.
- Access modes `read_only`, `restricted`, `workflows` and `full`, with optional
  human approval and expiry per grant.
- SSH commands, detached jobs, terminal sessions, file and directory transfer
  with pinned host keys.
- WireGuard and OpenVPN import, one isolated network namespace per VPN, on-demand
  and always-on tunnels.
- Encrypted credential store with key rotation; no way to read a secret back.
- Dashboard in English and Italian with onboarding, live activity, audit log and
  kill switch.
- Servers with Linux, macOS (untested) and Windows; `cmd` or PowerShell as the
  shell of Windows servers.
- Installers for Debian and Ubuntu, Proxmox VE scripts for a VM or an
  unprivileged container (untested on a real node), Docker Compose, encrypted
  backup, upgrade with rollback.

What was tested and what was not is listed in [docs/STATUS.md](docs/STATUS.md).

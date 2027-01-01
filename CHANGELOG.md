# Changelog

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
the project uses [semantic versioning](https://semver.org/). Before 1.0, minor
versions may contain breaking changes.

## [Unreleased]

## [0.1.1] - 2027-01-01

Fixes for macOS and Windows servers, and for accounts with zsh on any server.

### Fixed

- Workflows stopped after their first step if the account on the server uses zsh,
  which is the default on macOS.
- With zsh, a word of an allowed command or the value of a workflow parameter that
  starts with `=` was replaced by the path of a program.
- `system_info` and `processes` failed on Windows servers unless the account was an
  administrator, and `disk_usage` showed no sizes.

### Changed

- If the connection to an operation is lost, the agent and the dashboard now say
  that its program may still be running on the server. The documentation of 0.1.0
  said that jobs on Windows servers end in this case. They do not.
- macOS servers are tested now.

## [0.1.0] - 2026-12-31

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
  unprivileged container, Docker Compose, encrypted backup, upgrade with
  rollback.

What was tested and what was not is listed in [docs/STATUS.md](docs/STATUS.md).

[Unreleased]: https://github.com/darcano1/nestyx-gate/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/darcano1/nestyx-gate/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/darcano1/nestyx-gate/releases/tag/v0.1.0

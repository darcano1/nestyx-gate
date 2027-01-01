# Roadmap

What is finished, and how it was checked, is recorded in
[docs/STATUS.md](docs/STATUS.md). This page says what comes next. There are no
dates.

## Milestones of the first release

| | Scope | Accepted when |
| --- | --- | --- |
| M1 | Architecture, threat model, repository rules | Documents reviewed; boundaries enforced by tests |
| M2 | Core: vault, SSH execution, policies, audit | Unit and lab tests for every access mode, revocation and host key mismatch |
| M3 | Networks: WireGuard, OpenVPN, namespaces | Two VPNs with the same subnet at once; no route change; malicious files refused |
| M4 | MCP endpoint and connector | Official SDK client and three real clients connect; no secret in any answer |
| M5 | Dashboard and onboarding | Every page works against a real gateway; Playwright; keyboard and contrast checks |
| M6 | Installers, upgrade, rollback, backup | Exercised on a clean system, including a failed upgrade |
| M7 | Hardening | Security reviews (no external audit yet), resource benchmark, dependency and secret scans |
| M8 | Publication | Documentation, screenshots, CI, signed provenance, release |

## After 0.1

**Next**

* Real-hardware reports: Proxmox VE, arm64, Windows and macOS servers.
* Jobs on Windows servers that survive a lost connection, and workflows there.
* OAuth 2.1 authorization as described by the MCP specification, next to static
  tokens.
* SSH certificates from an external CA, and one jump host per server.
* Notifications for pending approvals (webhook, ntfy, email).
* Passkeys or TOTP for dashboard accounts.

**Later**

* OpenBao or Vault as a `SecretProvider`.
* OpenID Connect sign-in.
* Audit export to syslog or an object store.
* Workflows with checks after deployment and automatic rollback steps.
* Proxmox VE Community Scripts. Drafts are in `deploy/community-scripts`. They
  have been neither submitted nor accepted.

**Not planned**

* A command blacklist for full shells. It would look like security without being
  any.
* A tool or endpoint that returns stored secrets.
* Clustering. One small node with backups is the design.
* Telemetry.

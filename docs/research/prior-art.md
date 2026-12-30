# Prior art

Checked in December 2026 through project pages and the GitHub API. Licences and
activity change; check again before relying on this.

## Question

Is there a self-hosted gateway that lets an MCP client run work on servers
behind several VPNs, without giving the client SSH or VPN secrets, with a policy
the agent cannot change? If so, contribute there instead.

## Access platforms

| Project | Licence | Relevant to us | Why not simply use it |
| --- | --- | --- | --- |
| Teleport | AGPL-3.0 (community) | Short-lived certificates, audit, MCP access | Needs an agent or CA trust on each server; built for fleets and human identity; does not import customers' VPN files |
| HashiCorp Boundary | BSL; repository archived | Brokered credentials, sessions | Archived |
| Warpgate | Apache-2.0 | Small bastion for SSH, HTTPS and databases | No MCP, no per-server VPN; a client still gets a raw shell |
| Octelium | AGPL-3.0 | Zero-trust access including AI use cases | Kubernetes-based cluster; much larger scope |

## Gateways and MCP servers for agents

| Project | Licence | Notes |
| --- | --- | --- |
| werbot | AGPL-3.0 | Access platform with agent features |
| Veilway | Apache-2.0 | Closest in intent: hides credentials from the agent |
| aipermission | AGPL-3.0 | Approval-oriented |
| classfang/ssh-mcp-server | ISC | Popular SSH tool for MCP. Runs next to the agent with the credentials in its own configuration; command filtering by pattern |

The common gap: SSH MCP servers run on the agent's machine, so the agent can
read their configuration. Gateways that separate credentials assume servers are
already reachable; none we found imports `.conf`/`.ovpn` files from different
customers and keeps overlapping subnets apart.

## VPN isolation

| Project | Licence | Lesson |
| --- | --- | --- |
| gluetun | MIT | One container per VPN with a firewall as kill switch. Good default, but needs one container and a proxy per tunnel |
| vopono | GPL-3.0 | One network namespace per application, connected with a veth pair and NAT |
| WireGuard documentation, “Routing & Network Namespaces” | – | Moving the interface into another namespace while its UDP socket stays behind. We use this directly, and the equivalent with a persistent TUN device for OpenVPN |

## Secrets

OpenBao (MPL-2.0) and HashiCorp Vault are stronger stores than ours, and too much
to require for a 2 GB machine. `SecretProvider` is kept small so that one of them
can be added.

## Decision

Build a small, single-node gateway that combines three things: MCP as the
interface, policy and credentials on the other side of a process boundary, and a
network namespace per VPN. Reuse mature parts (the MCP SDK, AsyncSSH, OpenVPN,
WireGuard, pyca/cryptography) as unmodified dependencies. No code was copied from
the projects above.

If you need short-lived certificates for hundreds of servers, single sign-on or
session recording for people, use Teleport or a similar platform.

## Name

`nestyx-gate` was free on PyPI and npm in December 2026.

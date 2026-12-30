# Threat model

Nestyx Gate stands between software that is easily misled (an AI agent) and
systems that matter (your servers). This document states what it protects, from
whom, and — just as important — what it cannot protect.

## Assets

1. SSH credentials, VPN keys and certificates.
2. Authority over managed servers.
3. The integrity of policies, approvals and the audit log.
4. The network position of the gateway, which can reach private networks.

## Actors we defend against

| Actor | Capability assumed |
| --- | --- |
| Misled agent | Holds a valid token; follows instructions planted in a repository, a log line or command output |
| Stolen agent token | Can reach the MCP port from the network |
| Hostile managed server | Controls every byte of SSH output, file names, file contents and its own host key |
| Hostile VPN file | A `.conf`/`.ovpn` that tries to run code or leak traffic |
| Hostile VPN peer | Controls pushed options, DNS answers and inbound packets in one tunnel |
| Web attacker | Can lure a logged-in administrator to a page; can reach the dashboard port |
| Compromised gateway process | Code execution inside `mcp`, `control`, or `openvpn` |

## Out of scope

Root on the gateway host, the hypervisor, malicious administrators, physical
access, and vulnerabilities in the Linux kernel, OpenSSH, OpenVPN or WireGuard.

## What you must understand before granting `full`

> **Unrestricted shell access to a server is access to every secret on that
> server.** The agent can read `.env` files, cloud metadata, database dumps and
> other users' data to the extent the SSH account can. Nestyx Gate keeps the
> *gateway's* credentials out of reach; it cannot hide what the remote machine
> itself exposes.

> **Output redaction is a safety net, not a boundary.** It catches known values
> and common formats. An agent that wants to exfiltrate can encode, split or
> transform data. Use least-privilege SSH accounts, `read_only`, `restricted` or
> `workflows`, and approvals.

> **Command filtering of a real shell is not a security control.** That is why
> there is no blacklist mode. `restricted` never gives the agent a shell: it
> matches an allowlist and re-quotes every token. It is still only as safe as the
> programs you allow: `git`, `docker` or `make` with free arguments can execute
> code. Prefer literal arguments and narrow placeholders.

## Threats and mitigations

### T1 – Agent obtains credentials
* No MCP tool, REST endpoint or IPC method returns a secret. The executor has no
  read-back operation at all.
* Errors crossing a process boundary are mapped to stable codes; internal
  exception text stays in the local journal.
* Known secret values and common token formats are redacted from output, audit
  records and logs.
* SSH agent forwarding, X11 forwarding and port forwarding are never enabled.

### T2 – Agent widens its access
* Agent tokens are not accepted by the administrative API; the two APIs live in
  different processes on different ports.
* No MCP tool creates or edits servers, networks, policies or tokens.
* Deny by default. Servers without a grant are indistinguishable from servers
  that do not exist.
* Handles are bound to the agent that created them.
* An approval covers the hash of one exact request, once, for a limited time.

### T3 – Prompt injection from remote systems
* Remote output is returned in a dedicated field labelled as untrusted data, and
  the server instructions tell the model not to follow instructions in it.
* Terminal escapes and invisible or bidirectional Unicode are removed before the
  model sees the text.
* Labels are advisory: a model may still be fooled. The real control is that the
  policy is enforced outside the model. A fooled agent has no more authority
  than an honest one.

### T4 – Malicious VPN configuration
* Files are parsed into a typed structure; unknown directives are refused, not
  passed through. Directives that execute code or touch files (`up`, `down`,
  `plugin`, `management`, `PostUp`, …) reject the import.
* The configuration that runs is generated from validated values. The uploaded
  text is never executed or written to disk.
* `openvpn` runs with `script-security 0`, no capabilities, its own user.

### T5 – Route leakage and pivoting
* A tunnel namespace contains no device other than the tunnel, so there is no
  path to leak through and none to fall back to.
* nftables inside the namespace drops all inbound connections and permits only
  outbound TCP and DNS. VPN peers cannot reach the gateway through the tunnel.
* Direct (non-VPN) targets may not resolve to loopback, link-local (including
  cloud metadata), multicast or unspecified addresses. The check runs on the
  address actually used, which defeats DNS rebinding.

### T6 – Server impersonation
* Host keys are pinned. There is no trust-on-first-use without a human: the
  administrator confirms a fingerprint. A mismatch blocks the connection and is
  audited.
* Passwords are bound to `user@host:port` inside the ciphertext.

### T7 – Attacks on the dashboard
* `HttpOnly; Secure; SameSite=Strict` cookie, CSRF token on every state change,
  strict `Origin` check, CSP without inline script, no CORS.
* argon2id password hashes, login throttling by account and address.
* The first administrator can only be created with a token printed on the host.
* Sensitive changes (full access, users, kill switch release) require the
  password again.

### T8 – Compromise of one process
* `mcp`: sees tokens in transit while compromised; no stored tokens, database
  or credentials.
* `control`: can act within configured servers and alter policy, and sees new
  secrets while an administrator is entering them. It cannot read stored ones.
* `executor`: holds the vault. This is the most valuable target, which is why it
  has no network listener and accepts one local peer.
* `openvpn`: unprivileged; holds only its own tunnel.
* `netd`: privileged; reachable only from the executor through five methods.

### T9 – Loss of control
* The kill switch closes every connection and tunnel in the executor and blocks
  new work until an administrator releases it. It survives restarts.
* Disabling an agent or revoking a token cancels its commands, sessions and jobs,
  including detached jobs on the remote host when it is reachable.

### T10 – Audit tampering
* Records are hash-chained; verification detects edits, reordering and removal
  from the middle. An attacker controlling `control` could rebuild the chain:
  ship the journal elsewhere if you need evidence against that attacker.

## Residual risks we accept

* Secrets exist in executor memory while in use. Python cannot reliably erase
  them.
* The checks on SFTP paths resolve symbolic links before use. A process on the
  remote host racing the check could redirect one access. The remote host is
  already outside the trust boundary.
* Restarting netd tears down tunnels. Detached jobs continue remotely and are
  reattached.
* A stolen token is usable from allowed networks until revoked or expired.
  Restrict source networks per agent.
* Data the agent reads leaves your infrastructure towards the AI provider the
  client uses.

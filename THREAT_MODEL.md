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
* An approval covers one exact request, once, for a limited time. The hash
  includes the server's address, account, VPN and host keys, the policy and the
  final command or workflow script: if any of them changes, the approval is void.
  The person who decides sees the complete text, or the request is refused. For a
  large upload the text is its SHA-256 checksum, and any other content is refused.
* In `restricted` mode, `{path}` arguments and working directories are resolved on
  the server before the check, so a link inside an allowed directory does not lead
  out of it. If the path cannot be resolved, the command does not run; only its last
  part may be missing, for commands that create a file. OpenSSH for Windows does not
  resolve links. There, a path through any link below the allowed directory is refused;
  the allowed directory itself is taken as the administrator wrote it.
* On Windows `cmd` prefers a program in the current directory to the real one. This
  is switched off outside `full` mode, so an uploaded `whoami.bat` is not run.
* A transfer link is worth no more than the token that requested it. Revocation,
  expiry, source network, server and policy are checked again when it is used.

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
* The server certificate is always checked for its purpose (`remote-cert-tls`) or
  its exact name. Otherwise another client of the same VPN could pose as the server.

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
* Passwords are bound to the user, host, port, VPN and trusted host keys inside
  the ciphertext. The executor refuses to use them for anything else, even if the
  control database says so.

### T7 – Attacks on the dashboard
* `HttpOnly; Secure; SameSite=Strict` cookie, strict `Origin` check on every state
  change, CSP without inline script, no CORS. Signed-in requests also need a CSRF
  token; first setup and sign-in have no session yet and rely on the `Origin`
  check.
* argon2id password hashes. Attempts are counted by account and address before the
  hash is computed, so parallel guesses do not get around the limit.
* The first administrator can only be created with a token printed on the host.
* Sensitive changes (full access, users, kill switch release) require the
  password again.

### T8 – Compromise of one process
* `mcp`: sees tokens in transit while compromised; no stored tokens, database
  or credentials. It can read the certificate for its own port, but not the key of
  the local certificate authority: only root can.
* `control`: can act within configured servers and alter policy, and sees new
  secrets while an administrator is entering them. It cannot read stored ones.
* `executor`: holds the vault. This is the most valuable target, which is why it
  has no network listener and accepts one local peer.
* `openvpn`: unprivileged; holds only its own tunnel. netd accepts a management
  connection only from the exact process it started. The process has to use the
  network of the gateway, so an nftables rule limits it to the addresses and ports
  of its own VPN server: not the local network, not the gateway's own services. The
  group id differs per tunnel, so it may not trace the process of another one. If
  other software on the host runs `nft flush ruleset`, this rule is missing until
  the next OpenVPN tunnel starts; the isolation of the tunnels does not depend on it.
* `netd`: privileged; reachable only from the executor through five methods.

### T9 – Loss of control
* The kill switch closes every connection and tunnel in the executor and blocks
  new work until an administrator releases it. It survives restarts.
* Disabling an agent or revoking a token cancels its commands, sessions, jobs and
  file transfers, including detached jobs on the remote host.
* A detached job counts as stopped only when its server confirms that none of its
  processes is left. If the server does not answer, the job stays listed as
  stopping, the request survives restarts, and the gateway tries again, with the
  kill switch active too. The job also ends by itself shortly after its time limit.
* A policy, grant or group change ends work of a kind the agent may no longer do.
* If the executor is down when you press the kill switch, new work is blocked at
  once and the dashboard says that running work is not confirmed as stopped. The
  executor ends detached jobs as soon as it is back.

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
* A policy that allows uploads into a home directory or next to programs gives away
  more than its mode says: such files are executed later. The gateway cannot know which
  files those are, so the administration guide tells administrators to avoid it.
* What an agent types into a session is recorded after pattern redaction. A secret
  in an unknown format would be in the audit log.
* Files downloaded as `base64` or through a transfer link are passed on unchanged.
  Redaction applies to text only.
* An agent with a full shell can start processes that leave the process group of its
  job, or schedule work for later, like anyone with that account. Stopping a job does
  not find them. Processes of another user, for example after `sudo`, are found but
  cannot be ended; the job is then reported as `lost`, `still_running`.
* Agents that use the same account on a server can read and change each other's files,
  including the output of running jobs in `~/.nestyx-gate/jobs`. Use one account per
  agent where that matters.
* Commands, and on Windows servers jobs too, depend on their connection. If it breaks,
  the gateway reports them as `lost`. Their programs may go on, and neither the time
  limit nor the kill switch reaches them any more.
* Narrowing the list of allowed commands does not end a command already running.
* Restarting netd tears down tunnels. Detached jobs continue remotely and are
  reattached.
* A stolen token is usable from allowed networks until revoked or expired.
  Restrict source networks per agent.
* Requests, parallel work and transfers are limited per agent, sign-in attempts per
  account and address. There is no protection against flooding by strangers: do not
  expose the ports to the Internet; use a private network, a VPN or a firewall.
* Data the agent reads leaves your infrastructure towards the AI provider the
  client uses.

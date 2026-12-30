# Security policy

## Reporting a vulnerability

Please report privately through GitHub:
[Security → Report a vulnerability](https://github.com/darcano1/nestyx-gate/security/advisories/new).
Do not open a public issue.

Include the version, the steps, and what an attacker gains. Use synthetic data:
no real host names, tokens or keys. We aim to answer within five working days and
will credit you in the advisory unless you prefer otherwise.

This is a volunteer project without a bug bounty.

## Supported versions

Only the latest release receives security fixes. Before 1.0 a fix may come with
other changes.

## What counts

[THREAT_MODEL.md](THREAT_MODEL.md) lists what Nestyx Gate promises. Breaking one
of those promises is a vulnerability, for example:

* a tool, endpoint, log line or error that reveals a stored secret;
* an agent acting outside its grant, its mode or an approval;
* an imported VPN file that runs code or changes the host's routes;
* traffic of a server behind a VPN leaving through another path;
* a changed host key that is accepted without an administrator.

These are documented limits, not vulnerabilities:

* an agent with `full` access reads secrets stored on the remote server;
* an agent hides data from output redaction by encoding it;
* root on the gateway host can read everything.

## Hardening a deployment

* Run it in its own VM. Expose port 8444 to agents only and port 8443 to
  administrators only. Neither belongs on the public internet.
* Use a separate, unprivileged SSH account per purpose on each server.
* Start with `read_only` or `workflows`; require approval for production.
* Give tokens a short lifetime and restrict their source networks.
* Forward the journal to another machine if you need tamper-evident logs.
* Store backups and their passphrase in different places.

## No telemetry

Nestyx Gate makes no connection that you did not configure: no usage statistics,
no update check, no external fonts or scripts in the dashboard.

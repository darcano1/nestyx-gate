# Administration guide

How to describe your infrastructure, decide what agents may do, and stay in
control. Installation is in [installation.md](installation.md), connecting a
client in [clients.md](clients.md).

## The model in one minute

* A **server** is one SSH account on one machine.
* A **network connection** is a VPN that leads to servers.
* An **agent** is an identity for one AI client on one machine, with its own token.
* A **policy** says what is allowed: a mode and some limits.
* A **grant** joins them: *this agent*, on *this server or group*, with *this
  policy*, optionally until a date.

Without a grant, a server does not exist for an agent.

## Servers

On each machine create a dedicated account with only the rights the work needs.
Then add the server with one of the keys in *Credentials*; a key generated there
never leaves the gateway, so you copy only its public half to
`~/.ssh/authorized_keys`.

**Host key.** The gateway shows the fingerprint the machine presents. Compare it
with the real one before you confirm:

```bash
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
```

If the key changes later, every connection is blocked until an administrator
trusts the new one.

**Passwords** work too. A password is only valid for the user, address, VPN and
host key it was entered for; if you change one of these you must enter it again.

**What agents read.** Name, description, tags, directories, repositories and
deployment notes are given to agents to choose the right server and work
correctly. Write them as instructions to a new colleague, and put no secrets in
them. Agents do not see the address, the port, the user name or the VPN.

**macOS** servers need *Remote Login* in the sharing settings. If tools from
Homebrew are not found, switch on *Run commands in a login shell* for the server.

**Windows** servers with OpenSSH support commands, terminals, files and diagnostics.
The default shell of OpenSSH may be `cmd` or PowerShell. Workflows are not available.
A job depends on its connection: if that breaks or the gateway restarts, the gateway
loses track of the job, but its program may go on.

An ordinary account is enough. Windows Server 2025 lets it in when it is a member of
the group *OpenSSH Users*. Windows shows the state of most services only to
administrators, so `service_status` fails for other accounts. To let the account see
one service, run this as an administrator:

```powershell
$sid = (Get-LocalUser 'deploy').SID
$rules = (sc.exe sdshow 'W3SVC') -join ''
sc.exe sdset 'W3SVC' ($rules -replace '^D:', "D:(A;;LC;;;$sid)")
```

Some things differ under a policy with allowed directories:

* Paths that lead through a symbolic link, junction or mount point below an allowed
  directory are refused, because OpenSSH for Windows does not tell where they lead.
  To allow such a place, add its own path to the policy.
* Upper and lower case count when a path is compared with an allowed directory.
* The gateway asks Windows PowerShell on the server about links. Without it, access
  to files is refused.
* Write `sc.exe`, not `sc`, in allowed commands: in PowerShell `sc` writes a file.

## Network connections

Import a WireGuard `.conf` or an OpenVPN `.ovpn`. The file is parsed, never
executed. Options that run programs or read local files are refused and shown with
their line number.

Each connection has its own network namespace. Two customers may both use
`10.0.0.0/24`. The routes of the gateway do not change, and a server assigned to a
VPN is never reached without it.

| Mode | Behaviour |
| --- | --- |
| On demand (default) | Connects when a server behind it is needed; disconnects after the idle time |
| Always on | Stays connected and reconnects |
| Manual | *Connect* and *Disconnect* on its page |

A connection in use is not dropped by the idle timer. *Disconnect* asks before it
interrupts running work.

If a name behind the VPN does not resolve, set the DNS servers of that network on
the connection; they are used only inside its tunnel.

## Access modes

| Mode | Use it for |
| --- | --- |
| `read_only` | Looking: system state, service logs, files below allowed directories. There is no command line |
| `restricted` | A short list of commands you wrote |
| `workflows` | Deployments you prepared; the agent picks parameters |
| `full` | A real shell. Must be enabled in *Settings* first |

`read_only` diagnostics can show service and container logs. If your logs contain
personal data or secrets, treat this as access to them.

### Writing allowed commands

One command per line. Everything must match exactly except placeholders:

| Placeholder | Matches |
| --- | --- |
| `{word}` | One name: letters, digits and `. _ @ : / + -`, not starting with `-`, without `..` |
| `{int}` | A number |
| `{path}` | A path inside the allowed directories |
| `{start\|stop}` | One of these words |

```text
systemctl status {word}
systemctl {reload|restart} nginx.service
journalctl --no-pager -u {word} -n {int}
docker compose -f /srv/shop/compose.yaml ps
```

Shell operators have no meaning here: `;`, `|`, `$(…)` are passed as plain text.

The list is as safe as the programs in it. Do not allow interpreters (`bash`,
`python`), and be careful with programs that run others: `find`, `xargs`, `git`,
`docker run`, `make`, `sudo`. Symbolic links in `{path}` are followed on the server
first (this needs SFTP), and the command receives the real path. A link that
leads out of the allowed directories is refused.

### Allowing uploads

An agent that can write a file which is later executed can do whatever that file
does. Allow uploads only in directories that hold data. Never include the home
directory of the account (`.bashrc` and `.ssh` are read at every connection), a
directory with programs or scripts of an allowed command, or one that a scheduled
task or service runs from.

### Approval

Any mode can require a person for commands, uploads, workflows or terminals. The
request appears in *Approvals* with the exact text. An approval is valid for that
request only, once, for a limited time. If you change the server, the policy or
the workflow in the meantime, the agent must ask again.

### Which grant wins

A grant on the server beats grants on its groups. Between groups, the strictest
mode wins. The page of an agent shows the result for every server.

## Deployment workflows

A workflow is a list of shell steps that you write once. Parameters arrive as
environment variables, so an agent's value can never become part of the script:

```text
Parameter:  tag   pattern  v[0-9]+\.[0-9]+\.[0-9]+

Step 1  Fetch     git fetch --tags && git checkout "$PARAM_TAG"
Step 2  Build     docker compose build
Step 3  Restart   docker compose up -d
Step 4  Check     curl -fsS http://localhost:8080/healthz
```

Quote the variables (`"$PARAM_TAG"`), start in a fixed directory and end with a
check. A workflow stops at the first failing step unless the step allows errors.
It keeps running on the server if the gateway restarts.

## Staying in control

* **Stop one operation** in *Jobs* or *Active sessions*.
* **Stop one agent**: disable it, or revoke a token. Its work ends immediately.
* **Stop everything**: the kill switch closes all connections and tunnels and
  survives a restart. Releasing it needs an administrator's password. If the
  dashboard says that the worker was not reached, new work is blocked but running
  work ends only when the worker (`nestyx-gate-executor`) is back.

A background job runs on its server independently of the gateway. If that server does
not answer, the job is shown as *stopping* until the server confirms the end. The
gateway keeps trying, also while the kill switch is active. `still_running` means that
processes of another user are left, for example after `sudo`: end them on the server.

A stricter policy also ends running work of a kind it no longer allows. It does not
end a command that was already running when you shortened the list of commands.

*Audit logs* records every operation, refusal and change before it takes effect.
*Verify* checks that no record was altered or removed. The log is also written to
the systemd journal; forward it if you need a copy out of the gateway's reach.

## Accounts

| Role | May |
| --- | --- |
| Viewer | See everything except secrets, which nobody sees |
| Operator | Also decide approvals, connect networks, test servers, stop work, use the kill switch |
| Administrator | Also change servers, networks, policies, agents, settings and accounts |

Forgotten password: `sudo nestyx-gate admin reset-password NAME`.

## Maintenance

* [Backups, upgrades and rollback](upgrade-and-backup.md)
* `sudo nestyx-gate doctor` checks permissions, kernel features and services.
* `sudo nestyx-gate vault rotate-key` replaces the master key (stop the executor
  first; the command says how).
* `sudo nestyx-gate tls renew` issues a new certificate from the same CA, so
  clients do not need a change. To use your own, set `[tls]` in
  `/etc/nestyx-gate/gate.toml`.

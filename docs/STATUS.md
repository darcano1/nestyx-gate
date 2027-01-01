# Status

What was tested, how, and what was not. A feature counts as done only when a test
or a recorded check exercises it. Last update: 2027-01-01, release 0.1.1.

## Tested automatically

The lab (`lab/`, `backend/tests/lab`) starts the four services with the systemd units
of the release, and real `sshd`, WireGuard and OpenVPN servers in network namespaces.
Tests use only the dashboard API and the MCP endpoint, like a user and an agent. GitHub
runs the lab on every change, on Ubuntu 24.04 for amd64 and arm64 and on Ubuntu 26.04.

The gateway needs Linux, so other servers are tested with the executor alone, on the
server itself and through its own OpenSSH (`backend/tests/servers`), also on every change.

| Area | What is exercised |
| --- | --- |
| SSH | keys and passwords, host key mismatch, timeouts, large output, terminal escapes, terminals, dropped connections |
| Kinds of servers | macOS 15 and 26, and Ubuntu 26.04 with zsh: keys and passwords, time limits, jobs through a lost connection and a restart, workflows, terminals, diagnostics, files and directories. Windows Server 2022, Windows Server 2025 and Windows 11 for arm64, each with `cmd` and PowerShell and an ordinary account: the same without workflows and lasting jobs. On all of them, attempts to leave an allowed directory: links, junctions, other names of a file, planted programs |
| VPN | WireGuard and OpenVPN, both with `10.0.0.0/24` at the same time, DNS inside the tunnel, idle disconnect, no disconnect during a job, no fallback when a tunnel is down, no change of host routes |
| VPN files | refusal of scripts, plugins, unknown directives and injected values, in the importer and again in the privileged helper |
| Access modes | read-only, restricted commands, workflows, full; strictest policy wins; links do not widen a path rule |
| Approvals | one exact request, once; void after a change of server, policy or workflow; large uploads bound to a checksum |
| Stopping | revocation, expiry, stricter policy, kill switch, also while the worker is down or the server does not answer |
| Jobs | survive a crash of the executor, a restart of the gateway and a lost connection without losing or repeating a line; end themselves after their time limit |
| Files | small files, large transfers, directories, archives with links or paths outside the target |
| Isolation | service accounts cannot read each other's secrets or use each other's sockets; `openvpn` has no capabilities, reaches only its own server and cannot inspect another tunnel |
| Secrets | stored secrets appear in no API answer, tool result, log, process list or database in clear |
| Clients | the official MCP Python client over HTTP and through the connector, current and previous protocol revision |
| Data | migrations, key rotation, encrypted backup and restore, audit chain |
| Dashboard | Playwright in Chromium, desktop and phone size, and before a release also in Firefox and WebKit: first setup to first agent call, approvals, kill switch, servers, VPNs, keys, agents and tokens, policies, workflows, jobs, terminals, audit log, settings, accounts and roles; accessibility rules (axe) on every page in both themes |
| Installation | `deploy/tests/lifecycle.py` on Ubuntu 24.04 for amd64 and arm64 and on Ubuntu 26.04 on every change, on Debian 13 before a release, and by hand in both kinds of Proxmox guest: install, first agent, restart during a job, backup, upgrade with a schema change, two upgrades that fail and are undone, rollback, new master key, new certificate, restore, uninstall, move to a new machine; an agent runs a command over SSH after every step |
| Installer scripts | `install.sh` and the Proxmox scripts against simulated system commands |

## Checked by hand

* The files of releases 0.1.0 and 0.1.1 as GitHub built them: their signatures and
  contents, and that a build of the same commit on another machine on the same day gives
  the same bytes. Both amd64 archives passed the whole life of an installation on Debian
  13, that of 0.1.0 also on Ubuntu 24.04.
* The quick start of the README for release 0.1.0, word for word, by an ordinary user on a
  new Ubuntu 26.04: public download, checksum, installation, first setup in a browser,
  removal. Also the signature check of the installation guide, which refused a file with
  one changed bit.
* An upgrade from the files of 0.1.0 to those of 0.1.1 during a job, the way back and the
  upgrade once more, on Debian 13. Before the release the same with the code of 0.1.1 on
  Ubuntu 24.04.
* The [Proxmox guide](proxmox.md) for release 0.1.1, word for word, on a new node with
  Proxmox VE 9.3: public download, a VM and a container made by answering the questions,
  first administrator, server and agent, a refused command, the kill switch, removal.
* Claude Code 2.1.358, OpenCode 2.6.7 and Codex CLI 0.180.0 on Windows, see
  [clients.md](clients.md#verified-combinations).
* The firewall rule for `openvpn` inside an unprivileged user namespace, as in an LXC
  container (Linux 6.18).
* The whole gateway with a Windows 11 server, Win32-OpenSSH 10.4 and `cmd`.
* Proxmox VE 9.3, one node, storage on LVM-thin, ZFS and a directory: `create-vm.sh` and
  `create-lxc.sh` with DHCP and with a static address, a VLAN tag and a DNS server;
  restart of the guests; questions in a terminal;
  dry run; interruption, refused input and installations that cannot finish, after which
  the other guests, the disks and the configuration of the node were the same as before.
  In both guests an agent used servers directly, through WireGuard and through OpenVPN at
  the same time, and the whole life of an installation passed. The complete lab suite
  passed inside the unprivileged container.
* A power cut of a Proxmox VM right after an installation, an upgrade, a rollback and a
  new master key: the gateway came back by itself every time.
* Docker Compose with Docker 26.1 on Debian 13: SSH direct and through WireGuard and
  OpenVPN at the same time, no access to each other's keys, restart, backup and restore.

## Resources

Measured on Debian 13 in WSL2 with all four services, under load by the lab:

| | |
| --- | --- |
| Memory of all services | about 170 MiB, 208 MiB at the peak |
| Upload and download, direct | 42 and 40 MiB/s |

Transfers through a VPN were limited by the test machine and say nothing about the
gateway. 2 vCPU and 2 GB RAM are comfortable for a small team.

## Not tested

* **Proxmox VE** 8.4, clusters and shared storage such as Ceph or NFS. The drafts in
  `deploy/community-scripts` have never been run.
* A power cut in the middle of an upgrade.
* arm64 on anything but Ubuntu 24.04, such as a Raspberry Pi.
* The whole gateway with a macOS server: only the part that talks to servers ran there.
* Servers with older versions of macOS or Windows, or with another system. Accounts with
  a shell that does not resemble `sh`, such as fish or tcsh. The Docker diagnostics on
  macOS and Windows.
* Safari itself (only its engine, WebKit, on Windows), real phones and screen readers.
* Long operation: no gateway has run for weeks yet.

## Reviews

Three security reviews of the code, the last one only of the rules for Windows servers,
were made with AI assistance during development. Their
high and medium findings are fixed, with regression tests where a test is possible. There was **no external audit**.

# Installation

Nestyx Gate runs on one Linux host. In order of preference:

1. a dedicated VM ([Proxmox](proxmox.md), or any hypervisor with the native installer);
2. an unprivileged LXC container ([Proxmox](proxmox.md));
3. Docker Compose (optional, weaker isolation).

Supported: Debian 13, Ubuntu 24.04 and 26.04; amd64 and arm64; Python 3.12 to
3.14 from the distribution. Recommended: 2 vCPU, 2 GiB RAM, 12 GiB disk.

## 1. Download and verify

Take the tarball for your architecture and `SHA256SUMS` from the same release on
the [releases page](https://github.com/darcano1/nestyx-gate/releases).

```bash
VERSION=0.1.0   # the release you chose
ARCH=amd64      # or arm64
base="https://github.com/darcano1/nestyx-gate/releases/download/v$VERSION"
curl -fLO "$base/nestyx-gate-$VERSION-linux-$ARCH.tar.gz"
curl -fLO "$base/SHA256SUMS"
sha256sum --check --ignore-missing SHA256SUMS
```

Continue only if the tarball is reported `OK`. The checksum file comes from the
same place as the tarball: it detects corruption and a swapped download, not a
compromised release account.

The release workflow also signs where each file comes from. With the
[GitHub CLI](https://cli.github.com), signed in to any account, check that this
repository built your tarball:

```bash
gh attestation verify "nestyx-gate-$VERSION-linux-$ARCH.tar.gz" \
    --repo darcano1/nestyx-gate \
    --signer-workflow darcano1/nestyx-gate/.github/workflows/release.yml
```

This ties the file to a public commit. It does not say that the commit is good.

## 2. Install

```bash
tar -xzf "nestyx-gate-$VERSION-linux-$ARCH.tar.gz"
cd "nestyx-gate-$VERSION-linux-$ARCH"
sudo ./install.sh install --host gate.example.com
```

`--host` names what clients will type to reach the gateway (repeat it for
several names or addresses). Python dependencies come from the bundle. Only
`python3-venv wireguard-tools openvpn nftables iproute2 ca-certificates` are
installed with apt, so an apt mirror is needed if they are missing.

The installer checks the system first (OS, architecture, Python, systemd, disk,
ports 8443 and 8444, `/dev/net/tun`, network namespaces, WireGuard, nftables). A
failed first installation removes what it created, except apt packages.

It creates:

| Path | Content |
| --- | --- |
| `/opt/nestyx-gate/releases/<version>` | program; `current` points to the active one |
| `/etc/nestyx-gate` | configuration, master key, TLS certificate |
| `/var/lib/nestyx-gate` | databases |
| units `nestyx-gate-{netd,executor,control,mcp}` | grouped by `nestyx-gate.target` |

The distribution's OpenVPN units are not used. If the installer installs the
`openvpn` package, it disables the `openvpn.service` that the package enables;
an existing OpenVPN setup is left as it was.

## 3. First login

```bash
sudo nestyx-gate setup-token
```

Open `https://<host>:8443` and create the first administrator with the token.
The certificate is self-signed: compare its fingerprint before accepting it.

```bash
sudo openssl x509 -noout -fingerprint -sha256 -in /etc/nestyx-gate/tls/server.crt
```

Agents connect to port 8444. Restrict both ports with your firewall; the
installer does not change host firewall rules.

## Check and troubleshoot

```bash
sudo /opt/nestyx-gate/current/install.sh status
sudo nestyx-gate doctor
journalctl -u 'nestyx-gate-*' -n 100
```

## Uninstall

```bash
sudo /opt/nestyx-gate/current/install.sh uninstall           # keeps keys and data
sudo /opt/nestyx-gate/current/install.sh uninstall --purge   # deletes them
```

## Docker Compose (optional)

Tested with Docker 26.1 and Compose 2.26 on Debian 13. From the extracted release
directory:

```bash
NESTYX_HOST=gate.example.com docker compose -f docker/compose.yaml up -d --build
docker compose -f docker/compose.yaml exec control nestyx-gate setup-token
```

To upgrade, make a backup, extract the new release and run the same `up` command
there. The databases are migrated at the start. There is no automatic rollback:
going back means restoring the backup with the old release.

```bash
export NESTYX_HOST=gate.example.com
gate="docker compose -f docker/compose.yaml"

# Backup into the current directory
$gate run --rm -v "$PWD:/backup" init 'nestyx-gate backup create /backup/gate.ngbak'

# Restore
$gate stop mcp control executor
$gate run --rm -v "$PWD:/backup" init 'nestyx-gate restore /backup/gate.ngbak'
$gate up -d
```

One container runs each process. They share volumes for the Unix sockets, and
peers are authenticated by numeric uid, so do not enable user-namespace
remapping for only some of them. The host kernel needs `wireguard` and `nft_ct`
loaded.

Only `netd` receives capabilities:

| Capability | Why |
| --- | --- |
| `NET_ADMIN` | create interfaces, addresses, routes and nftables rules |
| `SYS_ADMIN` | create and enter tunnel network namespaces |
| `SETUID`, `SETGID` | start `openvpn` as an unprivileged user |
| `KILL` | stop that process, which runs under another uid |

The one-shot `init` service also gets `CHOWN`, `FOWNER`, `DAC_OVERRIDE`, `SETUID`
and `SETGID` to hand files to their owners, without network access. Nothing is `privileged`.

This is weaker than the VM install: the host kernel is shared, `SYS_ADMIN` is
broad, anyone who controls the Docker daemon reads the master key, and the
systemd sandboxing of each process is replaced by Docker's defaults.

## Building a release

On Linux with network access, after `npm ci && npm run build` in `frontend/`:

```bash
deploy/build-release.sh            # both architectures, into dist/
```

The timestamp comes from `SOURCE_DATE_EPOCH` or the last commit. Dependency
versions are resolved at build time, so two builds are identical only if PyPI
resolves to the same files.

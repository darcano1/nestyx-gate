# Proxmox VE

For Proxmox VE 8.4 or 9 on amd64 nodes. Tested on a single node with Proxmox VE
9.3 and `local-lvm` storage; see [Status](STATUS.md) for the details. 8.4, clusters,
VLAN tags and other storage types are not tested. `--dry-run` prints every command
and changes nothing.

| | VM (`create-vm.sh`, recommended) | LXC (`create-lxc.sh`) |
| --- | --- | --- |
| Kernel | its own | shared with the node |
| Host changes | none | kernel modules may need loading |
| Overhead | higher | lower |

## Get the scripts

On the node, download and verify the amd64 tarball as described in
[installation.md](installation.md), then extract it:

```bash
tar -xzf nestyx-gate-0.1.0-linux-amd64.tar.gz
```

Keep the tarball and `SHA256SUMS` together: the scripts verify them again and
copy that exact file into the guest.

## Create a VM

```bash
./nestyx-gate-0.1.0-linux-amd64/proxmox/create-vm.sh \
  --release ./nestyx-gate-0.1.0-linux-amd64.tar.gz
```

Without `--yes` it prompts for each value. Non-interactive example:

```bash
./nestyx-gate-0.1.0-linux-amd64/proxmox/create-vm.sh \
  --release ./nestyx-gate-0.1.0-linux-amd64.tar.gz \
  --storage local-lvm --id 210 --hostname gate \
  --ip 192.0.2.10/24 --gateway 192.0.2.1 --dns 192.0.2.53 --vlan 30 \
  --ssh-key ~/.ssh/id_ed25519.pub --yes
```

Defaults: 2 vCPU, 2048 MiB, 12 GiB, `vmbr0`, DHCP, next free id. `--help` lists
all options.

The script downloads the Debian 13 `genericcloud` image over HTTPS and checks it
against the published `SHA512SUMS`. It puts the release on a temporary NoCloud
ISO (`--iso-storage`, default `local`), so it needs no snippets storage and no
SSH access to the VM. The ISO is ejected and deleted afterwards, and cloud-init
is disabled in the guest. The VM needs to reach the Debian mirrors to install
the guest agent and system packages.

```bash
qm guest cmd 210 network-get-interfaces     # address
qm guest exec 210 -- /usr/local/bin/nestyx-gate setup-token
```

The VM has no password login. Use your SSH key (user `debian`) or the guest
agent.

## Names and addresses

The gateway answers only to the names and addresses in its certificate: the host
name and the address the guest had during the installation. With DHCP, reserve that
address in your router, or use a static `--ip`. To use a DNS name, or after the
address changed, run in the guest with *all* names you use:

```bash
nestyx-gate tls renew --host gate.example.com --host 192.0.2.10
systemctl restart nestyx-gate.target
```

## Create an LXC container

```bash
./nestyx-gate-0.1.0-linux-amd64/proxmox/create-lxc.sh \
  --release ./nestyx-gate-0.1.0-linux-amd64.tar.gz --storage local-lvm
```

The container is always unprivileged, with `nesting=1` and `/dev/net/tun` passed
through (`dev0`). No AppArmor profile or capability is changed. The Debian 13
template is downloaded to `--template-storage` if it is missing.

A container uses the node's kernel and cannot load modules. `wireguard`,
`nft_ct` and `tun` must be available on the node. If one is not, the script
stops and prints the commands. With your confirmation (or `--load-modules`) it
runs `modprobe` for the current boot; to keep them after a reboot:

```bash
printf '%s\n' wireguard nft_ct tun > /etc/modules-load.d/nestyx-gate.conf
```

Before installing, the script checks inside the container that a network
namespace, a WireGuard link, a TUN device and nftables rules can be created, and
removes the container if they cannot.

```bash
pct exec 220 -- ip -4 addr show eth0
pct exec 220 -- /usr/local/bin/nestyx-gate setup-token
```

## Failures

Existing guests and node-wide settings are not modified. On failure the script
removes only what that run created, and destroys a guest only if it carries the
run's marker in its description. `--keep-on-failure` leaves it for inspection
(`/var/log/cloud-init-output.log` in a VM).

## Upgrades and backups

Inside the guest, use `install.sh` as described in
[upgrade-and-backup.md](upgrade-and-backup.md). Proxmox backups of the guest
contain the master key and databases together: protect and encrypt them.

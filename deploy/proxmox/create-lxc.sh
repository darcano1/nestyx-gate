#!/usr/bin/env bash
# Create an unprivileged Debian 13 container running Nestyx Gate on Proxmox VE
# 8.4 or 9. A VM (create-vm.sh) is the recommended, better isolated option.
# KIND, GUEST_ATTEMPTED and friends are read by lib.sh.
# shellcheck disable=SC2034
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source-path=SCRIPTDIR source=lib.sh
. "$HERE/lib.sh"

TEMPLATE_STORAGE="local"
LOAD_MODULES=0
MODULES=(wireguard nft_ct tun)

usage() {
    echo "Usage: create-lxc.sh --release FILE --storage NAME [options]"
    echo "  --template-storage NAME  Storage for the Debian template (default: local)"
    echo "  --load-modules           Allow 'modprobe' of missing kernel modules on the node"
    common_usage
}

while (($#)); do
    case "$1" in
        -h | --help)
            usage
            exit 0
            ;;
        --template-storage)
            [[ -n "${2:-}" ]] || die "--template-storage needs a value."
            TEMPLATE_STORAGE="$2"
            shift 2
            ;;
        --load-modules)
            LOAD_MODULES=1
            shift
            ;;
        *)
            parse_common "$@"
            shift "$PARSED"
            ;;
    esac
done

module_available() {
    [[ -d "$SYSFS/module/$1" ]] ||
        grep -qE "/${1}\.ko\$" "${NESTYX_MODULES_BUILTIN:-/lib/modules/$(uname -r)/modules.builtin}" 2>/dev/null
}

# A container cannot load kernel modules; they must already be on the node.
check_modules() {
    local m missing=() answer
    for m in "${MODULES[@]}"; do
        module_available "$m" || missing+=("$m")
    done
    ((${#missing[@]})) || return 0
    warn "Kernel modules not loaded on this node: ${missing[*]}"
    cat >&2 <<EOF
Containers share the node's kernel. To load them now and after each reboot:
  modprobe -a ${missing[*]}
  printf '%s\\n' ${missing[*]} > /etc/modules-load.d/nestyx-gate.conf
EOF
    if ((!LOAD_MODULES)); then
        interactive || die "Required kernel modules are missing." \
            "Run the commands above, pass --load-modules, or use create-vm.sh."
        read -r -p "Load them now (until reboot; nothing is written to disk)? [y/N] " answer
        [[ "$answer" == [yY] ]] || die "Required kernel modules are missing."
    fi
    run modprobe -a "${missing[@]}"
}

find_template() {
    TEMPLATE="$(pveam list "$TEMPLATE_STORAGE" 2>/dev/null |
        awk '$1 ~ /vztmpl\/debian-13-standard_.*_amd64\./ {print $1}' | sort -V | tail -n1)"
    TEMPLATE_DOWNLOAD=""
    if [[ -z "$TEMPLATE" ]]; then
        TEMPLATE_DOWNLOAD="$(pveam available --section system 2>/dev/null |
            awk '$2 ~ /^debian-13-standard_.*_amd64\./ {print $2}' | sort -V | tail -n1)"
        [[ -n "$TEMPLATE_DOWNLOAD" ]] || die "No Debian 13 template is known to this node." \
            "Run 'pveam update' and retry."
        TEMPLATE="$TEMPLATE_STORAGE:vztmpl/$TEMPLATE_DOWNLOAD"
    fi
}

in_ct() { pct exec "$CTID" -- "$@"; }

probe_capabilities() {
    local script='set -e
ip link add ngwg type wireguard
ip tuntap add mode tun name ngtun
printf "%s\n" "add table inet ngprobe" \
  "add chain inet ngprobe c { type filter hook input priority 0; policy drop; }" \
  "add rule inet ngprobe c ct state established accept" | nft -f -'
    run pct exec "$CTID" -- unshare --net sh -c "$script" ||
        die "This container cannot create the network namespaces and tunnels Nestyx Gate needs." \
            "Use create-vm.sh instead."
}

main() {
    KIND=pct
    check_node
    prompt_common
    validate_syntax
    valid_name "$TEMPLATE_STORAGE" || die "Invalid storage name: $TEMPLATE_STORAGE"
    verify_release
    check_id_free
    check_bridge
    check_storage "$STORAGE" rootdir "$DISK"
    check_storage "$TEMPLATE_STORAGE" vztmpl 1
    find_template
    confirm_plan "unprivileged container"
    check_modules
    new_run

    if [[ -n "$TEMPLATE_DOWNLOAD" ]]; then
        CREATED_VOLUMES+=("$TEMPLATE")
        run pveam download "$TEMPLATE_STORAGE" "$TEMPLATE_DOWNLOAD"
    fi

    local net="name=eth0,bridge=$BRIDGE,ip=$IP${GATEWAY:+,gw=$GATEWAY}${VLAN:+,tag=$VLAN},type=veth"
    local args=(create "$CTID" "$TEMPLATE" --hostname "$HOSTNAME_" --description "$TOKEN"
        --tags nestyx-gate --cores "$CORES" --memory "$MEMORY" --swap 512
        --rootfs "$STORAGE:$DISK" --net0 "$net" --unprivileged 1 --features nesting=1
        --dev0 "/dev/net/tun,mode=0666" --ostype debian --onboot 1)
    [[ -z "$DNS" ]] || args+=(--nameserver "$DNS")
    [[ -z "$SSH_KEY" ]] || args+=(--ssh-public-keys "$SSH_KEY")
    GUEST_ATTEMPTED=1
    run pct "${args[@]}"
    run pct start "$CTID"

    wait_for "the network inside the container" in_ct getent hosts deb.debian.org
    run pct exec "$CTID" -- apt-get update
    run pct exec "$CTID" -- env DEBIAN_FRONTEND=noninteractive apt-get install -y \
        --no-install-recommends iproute2 nftables
    probe_capabilities

    run pct exec "$CTID" -- mkdir -m 0700 /root/nestyx-release
    run pct push "$CTID" "$RELEASE" /root/nestyx-release/release.tar.gz
    run pct exec "$CTID" -- tar -C /root/nestyx-release --no-same-owner -xzf /root/nestyx-release/release.tar.gz
    run pct exec "$CTID" -- "/root/nestyx-release/$RELEASE_DIR/install.sh" install
    run pct exec "$CTID" -- rm -rf /root/nestyx-release

    release_marker "unprivileged container"
    # 'pct exec' does not search /usr/local/bin.
    cat <<EOF

Container $CTID is ready. Open https://<container-address>:8443
  Address:      pct exec $CTID -- ip -4 addr show eth0
  Setup token:  pct exec $CTID -- /usr/local/bin/nestyx-gate setup-token
EOF
}

main

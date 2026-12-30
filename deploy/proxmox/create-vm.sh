#!/usr/bin/env bash
# Create a Debian 13 VM running Nestyx Gate on a Proxmox VE 8.4 or 9 node.
# The release is handed to the guest on a one-off NoCloud seed ISO, so no
# snippets storage, SSH access or host configuration change is needed.
# KIND, GUEST_ATTEMPTED and friends are read by lib.sh.
# shellcheck disable=SC2034
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source-path=SCRIPTDIR source=lib.sh
. "$HERE/lib.sh"

IMAGE_BASE="https://cloud.debian.org/images/cloud/trixie/latest"
IMAGE_NAME="debian-13-genericcloud-amd64.qcow2"
ISO_STORAGE="local"

usage() {
    echo "Usage: create-vm.sh --release FILE --storage NAME [options]"
    echo "  --iso-storage NAME Storage for the temporary seed ISO (default: local)"
    common_usage
}

while (($#)); do
    case "$1" in
        -h | --help)
            usage
            exit 0
            ;;
        --iso-storage)
            [[ -n "${2:-}" ]] || die "--iso-storage needs a value."
            ISO_STORAGE="$2"
            shift 2
            ;;
        *)
            parse_common "$@"
            shift "$PARSED"
            ;;
    esac
done

download_image() {
    local sums="$WORKDIR/SHA512SUMS" expected actual
    run curl --fail --location --proto '=https' --tlsv1.2 -o "$WORKDIR/$IMAGE_NAME" "$IMAGE_BASE/$IMAGE_NAME"
    run curl --fail --location --proto '=https' --tlsv1.2 -o "$sums" "$IMAGE_BASE/SHA512SUMS"
    ((DRY_RUN)) && return 0
    expected="$(awk -v n="$IMAGE_NAME" '$2 == n {print $1}' "$sums")"
    [[ "$expected" =~ ^[0-9a-f]{128}$ ]] || die "$IMAGE_NAME is not listed in SHA512SUMS."
    actual="$(sha512sum "$WORKDIR/$IMAGE_NAME" | awk '{print $1}')"
    [[ "$actual" == "$expected" ]] || die "The downloaded image does not match SHA512SUMS."
    log "Image checksum verified."
}

write_seed() { # directory
    local seed="$1" sum
    mkdir -p "$seed"
    cp "$RELEASE" "$seed/release.tar.gz"
    sum="$(sha256sum "$RELEASE" | awk '{print $1}')"

    printf 'instance-id: %s\nlocal-hostname: %s\n' "$TOKEN" "$HOSTNAME_" >"$seed/meta-data"

    {
        printf 'version: 2\nethernets:\n  nic0:\n    match: {name: "en*"}\n'
        if [[ "$IP" == dhcp ]]; then
            printf '    dhcp4: true\n'
        else
            printf '    addresses: ["%s"]\n    routes: [{to: default, via: "%s"}]\n' "$IP" "$GATEWAY"
        fi
        if [[ -n "$DNS" ]]; then printf '    nameservers: {addresses: ["%s"]}\n' "$DNS"; fi
    } >"$seed/network-config"

    cat >"$seed/bootstrap.sh" <<EOF
#!/bin/bash
set -euo pipefail
status=/var/lib/nestyx-install.status
trap 'echo nestyx-failed >"\$status"' ERR
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y qemu-guest-agent
systemctl start qemu-guest-agent
work=\$(mktemp -d)
cp /mnt/seed/release.tar.gz "\$work/"
echo "$sum  \$work/release.tar.gz" | sha256sum -c -
tar -C "\$work" --no-same-owner -xzf "\$work/release.tar.gz"
"\$work/$RELEASE_DIR/install.sh" install
rm -rf "\$work"
# The seed goes away: keep cloud-init from reconfiguring the network later.
touch /etc/cloud/cloud-init.disabled
# Whoever sees the next line may switch the VM off.
sync -f /
echo nestyx-ok >"\$status"
EOF

    {
        printf '#cloud-config\nhostname: %s\nmanage_etc_hosts: true\n' "$HOSTNAME_"
        if [[ -n "$SSH_KEY" ]]; then
            printf "ssh_authorized_keys:\n  - '%s'\n" "$(head -n1 "$SSH_KEY" | tr -d "'\r")"
        fi
        cat <<'EOF'
runcmd:
  - [mkdir, -p, /mnt/seed]
  - [mount, -o, ro, /dev/disk/by-label/cidata, /mnt/seed]
  - [bash, /mnt/seed/bootstrap.sh]
  - [umount, /mnt/seed]
EOF
    } >"$seed/user-data"
}

bootstrap_finished() {
    local out
    out="$(qm guest exec "$CTID" -- cat /var/lib/nestyx-install.status 2>/dev/null)" || return 1
    [[ "$out" == *nestyx-ok* || "$out" == *nestyx-failed* ]]
}

main() {
    KIND=qm
    check_node
    command -v genisoimage >/dev/null || die "genisoimage not found." "apt-get install genisoimage"
    prompt_common
    validate_syntax
    valid_name "$ISO_STORAGE" || die "Invalid storage name: $ISO_STORAGE"
    verify_release
    check_id_free
    check_bridge
    check_storage "$STORAGE" images "$DISK"
    check_storage "$ISO_STORAGE" iso 1
    confirm_plan VM
    new_run
    ((DRY_RUN)) || [[ "$(df -Pk "$WORKDIR" | awk 'NR==2 {print $4}')" -ge 3145728 ]] ||
        die "Less than 3 GiB free in ${TMPDIR:-/var/tmp}." "Set TMPDIR to a larger directory."

    download_image

    local iso_name="$TOKEN-seed.iso" iso_path
    iso_path="$(pvesm path "$ISO_STORAGE:iso/$iso_name")" ||
        die "Storage $ISO_STORAGE has no file path for ISO images."
    write_seed "$WORKDIR/seed"
    CREATED_FILES+=("$iso_path")
    run genisoimage -quiet -output "$iso_path" -volid cidata -joliet -rock "$WORKDIR/seed"

    local net="virtio,bridge=$BRIDGE${VLAN:+,tag=$VLAN}"
    GUEST_ATTEMPTED=1
    run qm create "$CTID" --name "$HOSTNAME_" --description "$TOKEN" --tags nestyx-gate \
        --ostype l26 --cores "$CORES" --memory "$MEMORY" --cpu host --net0 "$net" \
        --scsihw virtio-scsi-single --serial0 socket --vga serial0 --agent enabled=1 --onboot 1
    run qm set "$CTID" --scsi0 "$STORAGE:0,import-from=$WORKDIR/$IMAGE_NAME,discard=on"
    run qm resize "$CTID" scsi0 "${DISK}G"
    run qm set "$CTID" --scsi1 "$ISO_STORAGE:iso/$iso_name,media=cdrom"
    # On its own: Proxmox handles the options of one call in random order, and
    # adding a CD drive writes the boot order as well.
    run qm set "$CTID" --boot order=scsi0
    run qm start "$CTID"

    wait_for "the installation inside the VM (several minutes)" bootstrap_finished
    if ((!DRY_RUN)); then
        [[ "$(qm guest exec "$CTID" -- cat /var/lib/nestyx-install.status)" == *nestyx-ok* ]] ||
            die "The installation inside the VM failed." \
                "Retry with --keep-on-failure and read /var/log/cloud-init-output.log in the VM."
    fi
    run qm set "$CTID" --scsi1 none,media=cdrom
    run rm -f -- "$iso_path"

    release_marker VM
    cat <<EOF

VM $CTID is ready. Open https://<vm-address>:8443
  Address:      qm guest cmd $CTID network-get-interfaces
  Setup token:  qm guest exec $CTID -- /usr/local/bin/nestyx-gate setup-token
EOF
}

main

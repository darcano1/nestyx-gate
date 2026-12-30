#!/usr/bin/env bats
# shellcheck disable=SC2016,SC2094 # fake command bodies are quoted on purpose
# Proxmox installers against fake pve commands that record every call.
# docs/STATUS.md says what was tried on a real node.

setup() {
    PROXMOX="$BATS_TEST_DIRNAME/.."
    T="$BATS_TEST_TMPDIR"
    FAKES="$T/bin"
    CALLS="$T/calls"
    STATE="$T/state"
    mkdir -p "$FAKES" "$STATE/guests" "$T/iso" "$T/tmp" "$T/sys/module"/{wireguard,nft_ct,tun}
    : >"$CALLS"
    : >"$T/builtin"
    make_fakes
    export PATH="$FAKES:$PATH" CALLS STATE FAKE_T="$T" TMPDIR="$T/tmp"
    export NESTYX_SYSFS="$T/sys" NESTYX_MODULES_BUILTIN="$T/builtin"
    export NESTYX_WAIT_SECONDS=3 NESTYX_POLL_SECONDS=0

    RELEASE="$T/nestyx-gate-0.1.0-linux-amd64.tar.gz"
    echo "synthetic release" >"$RELEASE"
    (cd "$T" && sha256sum "$(basename "$RELEASE")" >SHA256SUMS)
    echo "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExample admin@example.com" >"$T/key.pub"
    echo "existing guest" >"$STATE/guests/100"
}

fake() { # name, body on stdin
    { printf '#!/usr/bin/env bash\necho "%s $*" >>"$CALLS"\n' "$1"; cat; } >"$FAKES/$1"
    chmod +x "$FAKES/$1"
}

make_fakes() {
    fake id <<<'echo 0'
    fake uname <<<'[[ "$1" == -r ]] && echo 6.14.0-test || echo x86_64'
    fake pveversion <<<'echo "pve-manager/${FAKE_PVE:-9.0.3}/abcdef (running kernel: 6.14.0-test)"'
    fake ip <<<'[[ "${@: -1}" == vmbr0 ]] && printf "4: vmbr0: <UP>\n    bridge forward_delay 0\n" || exit 1'
    fake pvesh <<'EOF'
if [[ "$*" == *--vmid* ]]; then
    [[ ! -e "$STATE/guests/${@: -1}" ]]
else
    echo '"101"'
fi
EOF
    fake pvesm <<'EOF'
case "$1" in
    status)
        echo "Name Type Status Total Used Available %"
        content="${3:-}"
        [[ -z "$content" || "$content" =~ ^(images|rootdir)$ ]] &&
            echo "local-lvm lvmthin active 100000000 0 90000000 0%"
        [[ -z "$content" || "$content" =~ ^(iso|vztmpl)$ ]] &&
            echo "local dir active 100000000 0 90000000 0%"
        [[ -z "$content" ]] && echo "broken dir inactive 0 0 0 0%"
        exit 0
        ;;
    path) echo "$FAKE_T/iso/${2##*/}" ;;
esac
EOF
    for tool in qm pct; do
        fake "$tool" <<'EOF'
self="$(basename "$0")"
cmd="$1"
id="${2:-}"
[[ "$cmd" == guest ]] && id="$3"
if [[ -n "${FAKE_FAIL:-}" && "$self $*" == *"$FAKE_FAIL"* ]]; then exit 1; fi
case "$cmd" in
    status | config) cat "$STATE/guests/$id" 2>/dev/null || exit 2 ;;
    create)
        [[ ! -e "$STATE/guests/$id" ]] || exit 1
        desc=""
        while (($#)); do [[ "$1" == --description ]] && desc="$2"; shift; done
        echo "description: $desc" >"$STATE/guests/$id"
        ;;
    destroy) rm "$STATE/guests/$id" ;;
    guest) echo '{"exitcode":0,"out-data":"'"${FAKE_GUEST_STATUS:-nestyx-ok}"'\n"}' ;;
esac
EOF
    done
    fake pveam <<'EOF'
case "$1" in
    list) echo "NAME SIZE" ;;
    available) echo "system debian-13-standard_13.1-2_amd64.tar.zst" ;;
esac
EOF
    fake modprobe <<<'exit 0'
    fake genisoimage <<'EOF'
while (($#)); do [[ "$1" == -output ]] && { echo iso >"$2"; cp -R "${@: -1}" "$FAKE_T/seed"; }; shift; done
EOF
    fake curl <<'EOF'
out="" url=""
while (($#)); do
    case "$1" in -o) out="$2"; shift ;; https://*) url="$1" ;; esac
    shift
done
dir="$(dirname "$out")"
if [[ "$url" == */SHA512SUMS ]]; then
    sum="$(sha512sum "$dir/debian-13-genericcloud-amd64.qcow2" | awk '{print $1}')"
    [[ -n "${FAKE_BAD_IMAGE:-}" ]] && sum="$(printf '0%.0s' {1..128})"
    echo "$sum  debian-13-genericcloud-amd64.qcow2" >"$out"
else
    echo image >"$out"
fi
EOF
}

vm() { run bash "$PROXMOX/create-vm.sh" --release "$RELEASE" --storage local-lvm --yes "$@"; }
lxc() { run bash "$PROXMOX/create-lxc.sh" --release "$RELEASE" --storage local-lvm --yes "$@"; }

called() { grep -qF -- "$1" "$CALLS"; }
not_called() { [ "$(grep -cF -- "$1" "$CALLS")" -eq 0 ]; }
no_changes() {
    ! grep -Eq '^(qm (create|set|resize|start|stop|destroy)|pct (create|start|stop|destroy|push|exec)|pveam download|pvesm free|genisoimage|curl|modprobe)' "$CALLS"
}
existing_untouched() {
    [[ "$(cat "$STATE/guests/100")" == "existing guest" ]]
    [ "$(grep -Ec '^(qm|pct) (set|resize|start|stop|destroy|push|exec) 100( |$)' "$CALLS")" -eq 0 ]
}

@test "VM: happy path" {
    vm --ssh-key "$T/key.pub"
    echo "$output"
    [ "$status" -eq 0 ]
    called "qm create 101 "
    called "qm set 101 --scsi0 local-lvm:0,import-from="
    called "qm resize 101 scsi0 12G"
    grep -qx "qm set 101 --boot order=scsi0" "$CALLS"
    called "qm start 101"
    called "qm set 101 --scsi1 none,media=cdrom"
    called "qm set 101 --description Nestyx Gate (VM)."
    [[ "$output" == *"qm guest exec 101 -- /usr/local/bin/nestyx-gate setup-token"* ]]
    not_called "destroy"
    [ -z "$(ls "$T/iso")" ]
    [ -z "$(ls "$T/tmp")" ]
    grep -q 'dhcp4: true' "$T/seed/network-config"
    grep -q 'ssh-ed25519' "$T/seed/user-data"
    grep -q 'install.sh" install' "$T/seed/bootstrap.sh"
    bash -n "$T/seed/bootstrap.sh"
    python3 -I -c 'import sys, yaml' 2>/dev/null &&
        python3 -I -c 'import sys, yaml; [yaml.safe_load(open(p)) for p in sys.argv[1:]]' \
            "$T/seed/user-data" "$T/seed/network-config" "$T/seed/meta-data" || true
    existing_untouched
}

@test "LXC: happy path is unprivileged with nesting and tun only" {
    lxc
    echo "$output"
    [ "$status" -eq 0 ]
    called "--unprivileged 1"
    called "--features nesting=1"
    called "--dev0 /dev/net/tun,mode=0666"
    called "pveam download local debian-13-standard_13.1-2_amd64.tar.zst"
    called "install.sh install"
    called "pct set 101 --description Nestyx Gate (unprivileged container)."
    [[ "$output" == *"pct exec 101 -- /usr/local/bin/nestyx-gate setup-token"* ]]
    not_called "destroy"
    not_called "modprobe"
    existing_untouched
}

@test "id already in use: nothing is created" {
    vm --id 100
    [ "$status" -ne 0 ]
    [[ "$output" == *"already in use"* ]]
    no_changes
    existing_untouched
}

@test "missing storage" {
    run bash "$PROXMOX/create-vm.sh" --release "$RELEASE" --storage nope --yes
    [ "$status" -ne 0 ]
    [[ "$output" == *"does not exist"* ]]
    no_changes
}

@test "inactive storage and wrong content type" {
    run bash "$PROXMOX/create-vm.sh" --release "$RELEASE" --storage broken --yes
    [[ "$output" == *"not active"* ]]
    run bash "$PROXMOX/create-lxc.sh" --release "$RELEASE" --storage local --yes
    [[ "$output" == *"content type"* ]]
    no_changes
}

@test "tampered release is refused" {
    echo tampered >>"$RELEASE"
    vm
    [ "$status" -ne 0 ]
    [[ "$output" == *"Checksum mismatch"* ]]
    no_changes
}

@test "VM: wrong image checksum stops before the guest exists" {
    FAKE_BAD_IMAGE=1 vm
    [ "$status" -ne 0 ]
    not_called "qm create"
    not_called "destroy"
}

@test "VM: failure halfway destroys only our guest and seed ISO" {
    FAKE_FAIL="qm resize" vm
    [ "$status" -ne 0 ]
    called "qm destroy 101"
    [ "$(grep -c '^qm destroy' "$CALLS")" -eq 1 ]
    [ ! -e "$STATE/guests/101" ]
    [ -z "$(ls "$T/iso")" ]
    existing_untouched
}

@test "VM: failed installation inside the guest is rolled back" {
    FAKE_GUEST_STATUS=nestyx-failed vm
    [ "$status" -ne 0 ]
    called "qm destroy 101"
    existing_untouched
}

@test "a finished guest survives when only its description cannot be changed" {
    FAKE_FAIL="--description Nestyx" vm
    [ "$status" -eq 0 ]
    [[ "$output" == *"the guest itself is ready"* ]]
    not_called "destroy"
}

@test "LXC: failed capability probe is rolled back, template download undone" {
    FAKE_FAIL="unshare --net" lxc
    [ "$status" -ne 0 ]
    called "pct destroy 101"
    called "pvesm free local:vztmpl/debian-13-standard_13.1-2_amd64.tar.zst"
    existing_untouched
}

@test "create fails because someone else took the id: their guest survives" {
    # The id is free during preflight, then taken before 'qm create' runs.
    sed -i 's/^case "$cmd" in$/[[ "$cmd" == create ]] \&\& echo "foreign guest" >"$STATE\/guests\/$id"\ncase "$cmd" in/' "$FAKES/qm"
    vm
    [ "$status" -ne 0 ]
    [[ "$output" == *"left untouched"* ]]
    not_called "qm destroy"
    [ "$(cat "$STATE/guests/101")" = "foreign guest" ]
}

@test "--keep-on-failure leaves the guest" {
    FAKE_FAIL="qm resize" vm --keep-on-failure
    [ "$status" -ne 0 ]
    not_called "destroy"
    [ -e "$STATE/guests/101" ]
}

@test "static address and VLAN reach the VM" {
    vm --ip 192.0.2.10/24 --gateway 192.0.2.1 --vlan 30 --dns 192.0.2.53
    [ "$status" -eq 0 ]
    called "bridge=vmbr0,tag=30"
    grep -q 'addresses: \["192.0.2.10/24"\]' "$T/seed/network-config"
    grep -q 'via: "192.0.2.1"' "$T/seed/network-config"
    grep -q '192.0.2.53' "$T/seed/network-config"
}

@test "static address and VLAN reach the container" {
    lxc --ip 192.0.2.10/24 --gateway 192.0.2.1 --vlan 30 --dns 192.0.2.53
    [ "$status" -eq 0 ]
    called "name=eth0,bridge=vmbr0,ip=192.0.2.10/24,gw=192.0.2.1,tag=30,type=veth"
    called "--nameserver 192.0.2.53"
}

@test "bad addresses, VLAN, bridge and hostname are refused" {
    vm --ip 192.0.2.999/24 --gateway 192.0.2.1
    [ "$status" -ne 0 ]
    vm --ip 192.0.2.10/24
    [ "$status" -ne 0 ]
    vm --vlan 5000
    [ "$status" -ne 0 ]
    vm --bridge vmbr9
    [ "$status" -ne 0 ]
    vm --hostname 'a;reboot'
    [ "$status" -ne 0 ]
    no_changes
}

@test "unsupported Proxmox version" {
    FAKE_PVE=8.2.1 vm
    [ "$status" -ne 0 ]
    no_changes
}

@test "LXC: missing module is explained, not silently loaded" {
    rmdir "$T/sys/module/wireguard"
    lxc
    [ "$status" -ne 0 ]
    [[ "$output" == *"modprobe -a wireguard"* ]]
    not_called "modprobe -a"
    not_called "pct create"
}

@test "LXC: --load-modules loads only what is missing" {
    rmdir "$T/sys/module/nft_ct"
    lxc --load-modules
    [ "$status" -eq 0 ]
    grep -qx 'modprobe -a nft_ct' "$CALLS"
}

@test "dry run prints the commands and changes nothing" {
    vm --dry-run
    echo "$output"
    [ "$status" -eq 0 ]
    [[ "$output" == *"+ qm create 101"* ]]
    [[ "$output" == *"+ qm start 101"* ]]
    [[ "$output" == *"+ curl"* ]]
    no_changes
    lxc --dry-run
    [ "$status" -eq 0 ]
    [[ "$output" == *"+ pct create 101"* ]]
    [[ "$output" == *"+ pveam download"* ]]
    no_changes
    [ -z "$(ls "$T/iso")" ]
}

@test "without --yes and without a terminal nothing happens" {
    run bash "$PROXMOX/create-vm.sh" --release "$RELEASE" --storage local-lvm </dev/null
    [ "$status" -ne 0 ]
    no_changes
}

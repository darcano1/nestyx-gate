#!/usr/bin/env bash
# shellcheck disable=SC2034 # several variables are read by the sourcing script
# Shared code for create-vm.sh and create-lxc.sh. Sourced, never run.
#
# Contract: nothing that existed before this run is modified. Every object the
# run creates is recorded, and only recorded objects are removed on failure. A
# guest is destroyed only if its configuration carries this run's random token.

SYSFS="${NESTYX_SYSFS:-/sys}"
# An installation takes some minutes, on a slow disk more than ten.
WAIT_SECONDS="${NESTYX_WAIT_SECONDS:-1800}"
POLL_SECONDS="${NESTYX_POLL_SECONDS:-5}"

CTID="" HOSTNAME_="nestyx-gate" STORAGE="" CORES=2 MEMORY=2048 DISK=12 BRIDGE="vmbr0"
IP="dhcp" GATEWAY="" VLAN="" DNS="" SSH_KEY="" RELEASE="" CHECKSUMS=""
ASSUME_YES=0 DRY_RUN=0 KEEP_ON_FAILURE=0

KIND=""          # qm or pct, set by the caller
TOKEN=""
WORKDIR=""
GUEST_ATTEMPTED=0
CREATED_FILES=() # host files written by this run
CREATED_VOLUMES=() # storage volumes downloaded by this run

log() { printf '==> %s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die() {
    printf 'ERROR: %s\n' "$1" >&2
    if [[ -n "${2:-}" ]]; then printf 'REMEDY: %s\n' "$2" >&2; fi
    exit 1
}

# Every command that changes something goes through run.
run() {
    local shown
    printf -v shown ' %q' "$@"
    printf '+%s\n' "$shown"
    if ((DRY_RUN)); then return 0; fi
    "$@"
}

common_usage() {
    cat <<'EOF'
  --release FILE     Release tarball nestyx-gate-<version>-linux-amd64.tar.gz (required)
  --checksums FILE   SHA256SUMS of the release (default: next to the tarball)
  --id N             Guest id (default: next free)
  --hostname NAME    Default: nestyx-gate
  --storage NAME     Storage for the guest disk (required when not interactive)
  --cores N          Default: 2
  --memory MIB       Default: 2048
  --disk GIB         Default: 12
  --bridge NAME      Default: vmbr0
  --ip dhcp|CIDR     Default: dhcp
  --gateway IP       Required with a static CIDR
  --vlan TAG         Optional
  --dns IP           Optional
  --ssh-key FILE     SSH public key for the guest (optional)
  --yes              Do not prompt
  --dry-run          Print every command, change nothing
  --keep-on-failure  Leave a failed guest in place for debugging
EOF
}

# Returns the number of arguments consumed in PARSED.
parse_common() {
    PARSED=2
    case "$1" in
        --yes) ASSUME_YES=1 PARSED=1 ;;
        --dry-run) DRY_RUN=1 PARSED=1 ;;
        --keep-on-failure) KEEP_ON_FAILURE=1 PARSED=1 ;;
        --id | --hostname | --storage | --cores | --memory | --disk | --bridge | --ip | \
            --gateway | --vlan | --dns | --ssh-key | --release | --checksums)
            [[ -n "${2:-}" ]] || die "$1 needs a value."
            case "$1" in
                --id) CTID="$2" ;;
                --hostname) HOSTNAME_="$2" ;;
                --storage) STORAGE="$2" ;;
                --cores) CORES="$2" ;;
                --memory) MEMORY="$2" ;;
                --disk) DISK="$2" ;;
                --bridge) BRIDGE="$2" ;;
                --ip) IP="$2" ;;
                --gateway) GATEWAY="$2" ;;
                --vlan) VLAN="$2" ;;
                --dns) DNS="$2" ;;
                --ssh-key) SSH_KEY="$2" ;;
                --release) RELEASE="$2" ;;
                --checksums) CHECKSUMS="$2" ;;
            esac
            ;;
        *) die "Unknown option: $1" "Run with --help." ;;
    esac
}

interactive() { ((!ASSUME_YES)) && [[ -t 0 ]]; }

ask() { # variable prompt
    local answer current="${!1}"
    read -r -p "$2 [${current}]: " answer
    if [[ -n "$answer" ]]; then printf -v "$1" '%s' "$answer"; fi
}

prompt_common() {
    interactive || return 0
    if [[ -z "$CTID" ]]; then CTID="$(pvesh get /cluster/nextid | tr -dc '0-9')"; fi
    ask CTID "Guest id"
    ask HOSTNAME_ "Hostname"
    ask STORAGE "Storage for the disk"
    ask CORES "CPU cores"
    ask MEMORY "Memory (MiB)"
    ask DISK "Disk (GiB)"
    ask BRIDGE "Network bridge"
    ask IP "Address: dhcp or IPv4 CIDR"
    if [[ "$IP" != dhcp ]]; then ask GATEWAY "Gateway"; fi
    ask VLAN "VLAN tag (empty for none)"
    ask DNS "DNS server (empty for default)"
    ask SSH_KEY "SSH public key file (empty for none)"
    ask RELEASE "Release tarball"
}

# --- validation --------------------------------------------------------------

valid_ipv4() {
    local IFS=. part
    [[ "$1" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || return 1
    for part in $1; do
        ((10#$part <= 255)) || return 1
    done
}

valid_cidr() {
    [[ "$1" == */* ]] || return 1
    local prefix="${1#*/}"
    valid_ipv4 "${1%/*}" && [[ "$prefix" =~ ^[0-9]{1,2}$ ]] && ((10#$prefix >= 1 && 10#$prefix <= 32))
}

valid_name() { [[ "$1" =~ ^[A-Za-z][A-Za-z0-9_.-]*$ ]]; }

int_between() { [[ "$1" =~ ^[0-9]{1,9}$ ]] && ((10#$1 >= $2 && 10#$1 <= $3)); }

validate_syntax() {
    [[ -z "$CTID" ]] || int_between "$CTID" 100 999999999 || die "Invalid id: $CTID"
    [[ "$HOSTNAME_" =~ ^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$ ]] ||
        die "Invalid hostname: $HOSTNAME_"
    [[ -n "$STORAGE" ]] || die "No storage given." "Use --storage NAME (see: pvesm status)."
    valid_name "$STORAGE" || die "Invalid storage name: $STORAGE"
    valid_name "$BRIDGE" || die "Invalid bridge name: $BRIDGE"
    int_between "$CORES" 1 512 || die "Invalid core count: $CORES"
    int_between "$MEMORY" 1024 4194304 || die "Memory must be at least 1024 MiB."
    int_between "$DISK" 8 65536 || die "Disk must be at least 8 GiB."
    if [[ "$IP" == dhcp ]]; then
        [[ -z "$GATEWAY" ]] || die "--gateway is only valid with a static --ip."
    else
        valid_cidr "$IP" || die "Invalid address: $IP" "Use dhcp or a CIDR such as 192.0.2.10/24."
        valid_ipv4 "$GATEWAY" || die "A static address needs a valid --gateway."
    fi
    [[ -z "$VLAN" ]] || int_between "$VLAN" 1 4094 || die "Invalid VLAN tag: $VLAN"
    [[ -z "$DNS" ]] || valid_ipv4 "$DNS" || die "Invalid DNS server: $DNS"
    if [[ -n "$SSH_KEY" ]]; then
        [[ -f "$SSH_KEY" ]] || die "SSH key file not found: $SSH_KEY"
        head -n1 "$SSH_KEY" | grep -Eq '^(ssh-(ed25519|rsa)|ecdsa-sha2-|sk-)' ||
            die "Not an SSH public key: $SSH_KEY"
    fi
}

# --- preflight ---------------------------------------------------------------

verify_release() {
    [[ -n "$RELEASE" && -f "$RELEASE" ]] || die "Release tarball not found: ${RELEASE:-<none>}" \
        "Download it and SHA256SUMS, then pass --release FILE."
    local name expected actual
    name="$(basename "$RELEASE")"
    [[ "$name" =~ ^nestyx-gate-[0-9][0-9A-Za-z.+-]*-linux-amd64\.tar\.gz$ ]] ||
        die "Unexpected release file name: $name" "Use the linux-amd64 tarball, not renamed."
    CHECKSUMS="${CHECKSUMS:-$(dirname "$RELEASE")/SHA256SUMS}"
    [[ -f "$CHECKSUMS" ]] || die "Checksum file not found: $CHECKSUMS"
    expected="$(awk -v n="$name" '$2 == n || $2 == "*" n {print $1}' "$CHECKSUMS")"
    [[ "$expected" =~ ^[0-9a-f]{64}$ ]] || die "$name is not listed in $CHECKSUMS."
    actual="$(sha256sum "$RELEASE" | awk '{print $1}')"
    [[ "$actual" == "$expected" ]] || die "Checksum mismatch for $name." "Download it again."
    RELEASE_DIR="${name%.tar.gz}"
    log "Release checksum verified: $name"
}

check_node() {
    [[ "$(id -u)" -eq 0 ]] || die "Run this as root on the Proxmox VE node."
    command -v pveversion >/dev/null || die "pveversion not found." "This must run on Proxmox VE."
    local version
    version="$(pveversion | sed -n 's#^pve-manager/\([0-9]*\.[0-9]*\).*#\1#p')"
    case "$version" in
        8.[4-9] | 9.*) ;;
        *) die "Proxmox VE ${version:-unknown} is not supported." "Use 8.4 or 9." ;;
    esac
    [[ "$(uname -m)" == x86_64 ]] || die "Only amd64 nodes are supported."
}

check_bridge() {
    ip -d link show dev "$BRIDGE" 2>/dev/null | grep -Eq '^[[:space:]]+(bridge|openvswitch)\b' ||
        die "Bridge $BRIDGE does not exist on this node." "List bridges with: ip link show type bridge"
}

# storage content required_gib
check_storage() {
    local line available
    line="$(pvesm status 2>/dev/null | awk -v s="$1" '$1 == s')"
    [[ -n "$line" ]] || die "Storage $1 does not exist." "See: pvesm status"
    [[ "$(awk '{print $3}' <<<"$line")" == active ]] || die "Storage $1 is not active."
    pvesm status --content "$2" 2>/dev/null | awk -v s="$1" '$1 == s {found=1} END {exit !found}' ||
        die "Storage $1 does not accept content type '$2'." \
            "Choose another storage (pvesm status --content $2)."
    available="$(awk '{print $6}' <<<"$line")"
    [[ "$available" =~ ^[0-9]+$ ]] || die "Cannot determine free space on $1."
    ((available >= $3 * 1024 * 1024)) || die "Storage $1 has less than $3 GiB free."
}

check_id_free() {
    if [[ -z "$CTID" ]]; then
        CTID="$(pvesh get /cluster/nextid | tr -dc '0-9')"
        [[ -n "$CTID" ]] || die "Could not obtain a free guest id."
    fi
    # nextid fails for an id used anywhere in the cluster.
    pvesh get /cluster/nextid --vmid "$CTID" >/dev/null 2>&1 ||
        die "Id $CTID is already in use." "Choose another with --id."
    if qm status "$CTID" >/dev/null 2>&1 || pct status "$CTID" >/dev/null 2>&1; then
        die "Id $CTID is already in use on this node." "Choose another with --id."
    fi
}

confirm_plan() {
    local address="$IP"
    [[ -z "$GATEWAY" ]] || address="$IP via $GATEWAY"
    cat <<EOF

  Guest:    $1 $CTID ($HOSTNAME_), $CORES vCPU, $MEMORY MiB, $DISK GiB on $STORAGE
  Network:  $BRIDGE ${VLAN:+VLAN $VLAN }$address ${DNS:+DNS $DNS}
  Release:  $(basename "$RELEASE")

EOF
    if ((DRY_RUN || ASSUME_YES)); then return 0; fi
    [[ -t 0 ]] || die "No terminal for confirmation." "Add --yes."
    local answer
    read -r -p "Create it? [y/N] " answer
    [[ "$answer" == [yY] ]] || die "Cancelled."
}

new_run() {
    TOKEN="ngrun$(od -An -N12 -tx1 /dev/urandom | tr -d ' \n')"
    WORKDIR="$(mktemp -d "${TMPDIR:-/var/tmp}/nestyx-gate.XXXXXXXX")"
    trap cleanup EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
}

# True only for a guest created by this run.
guest_is_ours() {
    "$KIND" config "$CTID" 2>/dev/null | grep -qF "$TOKEN"
}

destroy_own_guest() {
    ((GUEST_ATTEMPTED)) || return 0
    if ! guest_is_ours; then
        warn "Guest $CTID does not carry this run's marker; it is left untouched."
        return 0
    fi
    warn "Removing guest $CTID created by this run."
    "$KIND" stop "$CTID" >/dev/null 2>&1 || true
    run "$KIND" destroy "$CTID" || warn "Could not destroy guest $CTID; remove it manually."
}

# The run succeeded: replace its marker with something for people to read.
release_marker() { # kind of guest
    run "$KIND" set "$CTID" --description "Nestyx Gate ($1). Dashboard on port 8443, MCP on port 8444." ||
        warn "Could not change the description of guest $CTID; the guest itself is ready."
}

cleanup() {
    local status=$? item
    trap - EXIT INT TERM
    set +e
    if ((status != 0)); then
        if ((KEEP_ON_FAILURE && GUEST_ATTEMPTED)); then
            warn "Keeping guest $CTID for inspection (--keep-on-failure)."
        else
            destroy_own_guest
            for item in "${CREATED_VOLUMES[@]+"${CREATED_VOLUMES[@]}"}"; do
                run pvesm free "$item"
            done
            for item in "${CREATED_FILES[@]+"${CREATED_FILES[@]}"}"; do
                run rm -f -- "$item"
            done
        fi
    fi
    [[ -z "$WORKDIR" ]] || rm -rf -- "${WORKDIR:?}"
    exit "$status"
}

wait_for() { # description command...
    local what="$1" deadline=$((SECONDS + WAIT_SECONDS))
    shift
    log "Waiting for $what"
    if ((DRY_RUN)); then return 0; fi
    while ((SECONDS <= deadline)); do
        if "$@" >/dev/null 2>&1; then return 0; fi
        sleep "$POLL_SECONDS"
    done
    die "Timed out waiting for $what." \
        "Retry with --keep-on-failure and look at the console of the guest."
}

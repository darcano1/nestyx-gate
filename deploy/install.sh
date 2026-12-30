#!/usr/bin/env bash
# Nestyx Gate native installer: Debian 13, Ubuntu 24.04 and 26.04.
# Run from an extracted, checksum-verified release tarball.
# Release and snapshot directory names are generated here, so parsing ls is safe.
# shellcheck disable=SC2012
set -euo pipefail

# NESTYX_ROOT relocates every path the installer touches. It exists for the test
# suite; leave it unset on a real host.
ROOT="${NESTYX_ROOT:-}"
OPT="$ROOT/opt/nestyx-gate"
ETC="$ROOT/etc/nestyx-gate"
VAR="$ROOT/var/lib/nestyx-gate"
UNIT_DIR="$ROOT/etc/systemd/system"
BIN_LINK="$ROOT/usr/local/bin/nestyx-gate"
OS_RELEASE="$ROOT/etc/os-release"
LOCK_FILE="$ROOT/run/nestyx-gate-install.lock"
PYTHON="${NESTYX_PYTHON:-/usr/bin/python3}"
HEALTH_TIMEOUT="${NESTYX_HEALTH_TIMEOUT:-90}"
KEEP=3

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
APT_PACKAGES=(python3-venv wireguard-tools openvpn nftables iproute2 ca-certificates)
UNITS=(nestyx-gate-netd.service nestyx-gate-executor.service nestyx-gate-control.service
    nestyx-gate-mcp.service)
DATA_UNITS=(nestyx-gate-mcp.service nestyx-gate-control.service nestyx-gate-executor.service)
USERS=(nestyx-control nestyx-mcp nestyx-exec nestyx-ovpn)
DB_FILES=(control/control.db control/control.db-wal control/control.db-shm
    executor/vault.db executor/vault.db-wal executor/vault.db-shm)

UNDO=()           # first install: "kind|argument", replayed in reverse on failure
RECOVER_VERSION="" # upgrade and rollback: release to restore on failure
RECOVER_SNAPSHOT=""
RESTART_ON_FAILURE=0 # services are stopped, but nothing has changed yet
NEW_RELEASE=""    # release directory to discard if it never becomes current

log() { printf '==> %s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die() {
    printf 'ERROR: %s\n' "$1" >&2
    if [[ -n "${2:-}" ]]; then printf 'REMEDY: %s\n' "$2" >&2; fi
    exit 1
}

usage() {
    cat <<'EOF'
Usage: install.sh COMMAND [options]

  install [--host NAME]...  Install from this release directory
  upgrade                   Upgrade to this release; restores the old one on failure
  rollback [--yes]          Return to the previous release and its database snapshot
  uninstall [--purge] [--yes]
                            Remove the program; --purge also removes keys and data
  status                    Show versions, services and health
EOF
}

# --- small helpers -----------------------------------------------------------

valid_version() { [[ "$1" =~ ^[0-9][0-9A-Za-z.+-]*$ ]]; }

src_version() {
    [[ -f "$SRC/VERSION" ]] || die "No VERSION file next to install.sh." \
        "Run install.sh from an extracted release tarball."
    local v
    v="$(tr -d '[:space:]' <"$SRC/VERSION")"
    valid_version "$v" || die "Invalid VERSION file."
    printf '%s\n' "$v"
}

current_version() {
    local target
    [[ -L "$OPT/current" ]] || return 0
    target="$(readlink "$OPT/current")"
    printf '%s\n' "${target##*/}"
}

require_root() {
    [[ "$(id -u)" -eq 0 ]] || die "This command must run as root." "Run it with sudo."
}

take_lock() {
    mkdir -p "$(dirname "$LOCK_FILE")"
    exec 9>"$LOCK_FILE"
    flock -n 9 || die "Another Nestyx Gate installer is running." "Wait for it to finish."
}

free_kib() {
    local path="$1"
    while [[ ! -e "$path" ]]; do path="$(dirname "$path")"; done
    df -Pk "$path" | awk 'NR==2 {print $4}'
}

# Files stay in memory for a while after they were written. Wait for the disk, so
# that a power cut cannot leave empty files behind something reported as done.
to_disk() { sync -f "$@" || warn "Could not confirm that everything is on the disk."; }

# --- preflight ---------------------------------------------------------------

check_os() {
    [[ -r "$OS_RELEASE" ]] || die "Cannot read $OS_RELEASE."
    local id version
    # shellcheck disable=SC1090
    id="$(. "$OS_RELEASE" && printf '%s' "${ID:-}")"
    # shellcheck disable=SC1090
    version="$(. "$OS_RELEASE" && printf '%s' "${VERSION_ID:-}")"
    case "$id:$version" in
        debian:13 | ubuntu:24.04 | ubuntu:26.04) ;;
        *) die "Unsupported system: ${id:-unknown} ${version:-unknown}." \
            "Use Debian 13, Ubuntu 24.04 or Ubuntu 26.04." ;;
    esac
}

check_arch() {
    local host package
    host="$(dpkg --print-architecture)"
    case "$host" in
        amd64 | arm64) ;;
        *) die "Unsupported architecture: $host." "Use amd64 or arm64." ;;
    esac
    [[ -f "$SRC/ARCH" ]] || die "No ARCH file in the release."
    package="$(tr -d '[:space:]' <"$SRC/ARCH")"
    [[ "$package" == "$host" ]] || die "This release is for $package, the host is $host." \
        "Download the linux-$host tarball."
}

check_python() {
    [[ -x "$PYTHON" ]] || die "$PYTHON not found." "apt-get install python3"
    local v
    v="$("$PYTHON" -I -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
    case "$v" in
        3.12 | 3.13 | 3.14) ;;
        *) die "Python $v is not supported." "Python 3.12, 3.13 or 3.14 is required." ;;
    esac
}

check_systemd() {
    [[ -d "$ROOT/run/systemd/system" ]] || die "systemd is not running as init." \
        "Install on a system booted with systemd."
}

check_disk() {
    local path
    for path in "$OPT" "$VAR"; do
        [[ "$(free_kib "$path")" -ge 512000 ]] ||
            die "Less than 500 MiB free for $path." "Free disk space and retry."
    done
}

check_ports() {
    local port
    for port in 8443 8444; do
        if [[ -n "$(ss -H -ltn "sport = :$port")" ]]; then
            die "TCP port $port is already in use." "Find the process with: ss -ltnp 'sport = :$port'"
        fi
    done
}

check_bundle() {
    local f
    for f in requirements.lock MANIFEST.sha256 wheels systemd web; do
        [[ -e "$SRC/$f" ]] || die "The release is incomplete: $f is missing." \
            "Download the tarball again and verify SHA256SUMS."
    done
    (cd "$SRC" && sha256sum --quiet --check MANIFEST.sha256) ||
        die "Files in the release do not match its manifest." "Extract a freshly verified tarball."
}

# Needs the apt packages, so it runs after ensure_packages.
check_kernel() {
    [[ -c "$ROOT/dev/net/tun" ]] || die "/dev/net/tun is missing." \
        "Load the module (modprobe tun); in a container, pass the device through."
    unshare --net true 2>/dev/null || die "Cannot create a network namespace." \
        "In an LXC container enable nesting; in Docker use the documented capabilities."
    unshare --net ip link add ngprobe type wireguard 2>/dev/null ||
        die "The kernel cannot create a WireGuard interface." \
            "Run 'modprobe wireguard' on the host (for LXC, on the Proxmox node)."
    # shellcheck disable=SC2016
    unshare --net sh -c 'printf "%s\n" "add table inet ngprobe" \
        "add chain inet ngprobe c { type filter hook input priority 0; policy drop; }" \
        "add rule inet ngprobe c ct state established accept" | nft -f -' 2>/dev/null ||
        die "nftables with connection tracking is not usable." \
            "Run 'modprobe nft_ct' on the host (for LXC, on the Proxmox node)."
}

preflight() {
    check_os
    check_arch
    check_python
    check_systemd
    check_disk
    check_bundle
}

package_installed() {
    [[ "$(dpkg-query -W -f='${Status}' "$1" 2>/dev/null || true)" == *"ok installed"* ]]
}

ensure_packages() {
    local missing=() p openvpn_was_present=1
    for p in "${APT_PACKAGES[@]}"; do
        package_installed "$p" || missing+=("$p")
    done
    if ((${#missing[@]} == 0)); then return 0; fi
    package_installed openvpn || openvpn_was_present=0
    log "Installing system packages: ${missing[*]}"
    if ! DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "${missing[@]}"; then
        apt-get update || die "apt-get update failed." "Check network access or your apt mirror."
        DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "${missing[@]}" ||
            die "Could not install: ${missing[*]}" "Install them manually and retry."
    fi
    # The distribution's openvpn unit is never used. If this run installed the
    # package, undo the automatic enablement; an existing setup is left alone.
    if ((openvpn_was_present == 0)); then
        systemctl disable --now openvpn.service >/dev/null 2>&1 || true
    fi
}

# --- accounts and directories ------------------------------------------------

ensure_accounts() {
    local user
    if ! getent group nestyx-tls >/dev/null; then
        groupadd --system nestyx-tls
        UNDO+=("group|nestyx-tls")
    fi
    for user in "${USERS[@]}"; do
        if ! getent passwd "$user" >/dev/null; then
            useradd --system --user-group --no-create-home --home-dir /nonexistent \
                --shell /usr/sbin/nologin "$user"
            UNDO+=("user|$user")
        fi
    done
    usermod -aG nestyx-tls nestyx-control
    usermod -aG nestyx-tls nestyx-mcp
}

owned_dir() { # path mode owner group
    mkdir -p "$1"
    chmod "$2" "$1"
    chown "$3:$4" "$1"
}

ensure_directories() {
    [[ -e "$OPT" ]] || UNDO+=("tree|$OPT")
    [[ -e "$ETC" ]] || UNDO+=("tree|$ETC")
    [[ -e "$VAR" ]] || UNDO+=("tree|$VAR")
    owned_dir "$OPT" 0755 root root
    owned_dir "$OPT/releases" 0755 root root
    owned_dir "$ETC" 0755 root root
    owned_dir "$VAR" 0755 root root
    owned_dir "$VAR/control" 0700 nestyx-control nestyx-control
    owned_dir "$VAR/executor" 0700 nestyx-exec nestyx-exec
}

# init and migrate run as root: give the results to the processes that need them.
fix_permissions() {
    chown -R nestyx-control:nestyx-control "$VAR/control"
    chown -R nestyx-exec:nestyx-exec "$VAR/executor"
    if [[ -f "$ETC/master.key" && ! -L "$ETC/master.key" ]]; then
        chown nestyx-exec:nestyx-exec "$ETC/master.key"
        chmod 0400 "$ETC/master.key"
    fi
    if [[ -d "$ETC/tls" ]]; then
        chown -R root:nestyx-tls "$ETC/tls"
        chmod 0750 "$ETC/tls"
        find "$ETC/tls" -type f ! -name 'ca.key*' -exec chmod 0640 {} +
        # Who has this key, or a copy that a restore kept, can impersonate the
        # gateway: the web services must not.
        find "$ETC/tls" -type f -name 'ca.key*' -exec chown root:root {} + -exec chmod 0400 {} +
    fi
}

# --- releases ----------------------------------------------------------------

build_release() { # version
    local version="$1" release="$OPT/releases/$1"
    [[ "$(current_version)" != "$version" ]] || die "Release $version is already active."
    rm -rf "${release:?}"
    NEW_RELEASE="$release"
    log "Creating release $version"
    mkdir -p "$release"
    "$PYTHON" -m venv "$release/venv"
    "$release/venv/bin/pip" --isolated --disable-pip-version-check install \
        --no-index --find-links "$SRC/wheels" --only-binary=:all: --require-hashes \
        -r "$SRC/requirements.lock"
    cp -R "$SRC/web" "$SRC/systemd" "$release/"
    cp "$SRC/VERSION" "$SRC/ARCH" "$SRC/install.sh" "$release/"
    for f in LICENSE NOTICE; do
        if [[ -f "$SRC/$f" ]]; then cp "$SRC/$f" "$release/"; fi
    done
    chmod -R u=rwX,go=rX "$release"
    chmod 0755 "$release/install.sh"
    date +%s%N >"$release/.installed-at"
    to_disk "$release"
}

activate() { # version
    ln -sfn "releases/$1" "$OPT/current.new"
    mv -T "$OPT/current.new" "$OPT/current"
}

install_units() { # version
    local unit source="$OPT/releases/$1/systemd"
    mkdir -p "$UNIT_DIR"
    for unit in "${UNITS[@]}" nestyx-gate.target; do
        [[ -f "$source/$unit" ]] || die "Release $1 does not contain $unit."
        cp "$source/$unit" "$UNIT_DIR/$unit"
        chmod 0644 "$UNIT_DIR/$unit"
    done
    to_disk "$OPT" "$UNIT_DIR"
    systemctl daemon-reload
}

gate() { # version args...
    local version="$1"
    shift
    (cd / && "$OPT/releases/$version/venv/bin/nestyx-gate" "$@")
}

prune() {
    local active stamp name i=0
    active="$(current_version)"
    while read -r stamp name; do
        [[ -n "$stamp" ]] || continue
        i=$((i + 1))
        if ((i > KEEP)) && [[ "$name" != "$active" ]]; then
            log "Removing old release $name"
            rm -rf "${OPT:?}/releases/${name:?}"
        fi
    done < <(for f in "$OPT"/releases/*/.installed-at; do
        [[ -f "$f" ]] && printf '%s %s\n' "$(cat "$f")" "$(basename "$(dirname "$f")")"
    done | sort -rn)
    i=0
    while read -r name; do
        [[ -n "$name" ]] || continue
        i=$((i + 1))
        if ((i > KEEP)); then rm -rf "${VAR:?}/upgrade-backups/${name:?}"; fi
    done < <(ls -1 "$VAR/upgrade-backups" 2>/dev/null | sort -r)
}

# --- database snapshots ------------------------------------------------------

# Ids of the master keys in use, newest first. An id is not secret.
key_ids() { [[ ! -f "$ETC/master.key" ]] || cut -d ' ' -f 1 "$ETC/master.key"; }

# Callers stop every writer first, so plain copies of db, wal and shm are consistent.
snapshot() { # from to  -> sets SNAPSHOT
    local rel
    owned_dir "$VAR/upgrade-backups" 0700 root root
    SNAPSHOT="$VAR/upgrade-backups/$(date -u +%Y%m%dT%H%M%S.%NZ)"
    mkdir -m 0700 "$SNAPSHOT"
    for rel in "${DB_FILES[@]}"; do
        # A service account must not be able to make root copy or write elsewhere.
        [[ ! -L "$VAR/$rel" ]] || die "$VAR/$rel is a symbolic link." "Investigate before retrying."
        if [[ -f "$VAR/$rel" ]]; then
            mkdir -p "$SNAPSHOT/$(dirname "$rel")"
            cp -p "$VAR/$rel" "$SNAPSHOT/$rel"
        fi
    done
    printf 'from=%s\nto=%s\nkey=%s\n' "$1" "$2" "$(key_ids | sed -n 1p)" >"$SNAPSHOT/meta"
    to_disk "$SNAPSHOT"
}

restore_snapshot() { # dir
    local rel
    for rel in "${DB_FILES[@]}"; do
        rm -f "${VAR:?}/$rel"
        if [[ -f "$1/$rel" ]]; then cp -p "$1/$rel" "$VAR/$rel"; fi
    done
    to_disk "$VAR"
}

# --- services and health -----------------------------------------------------

stop_units() { systemctl stop "$@" >/dev/null 2>&1 || true; }

start_all() {
    systemctl restart nestyx-gate-netd.service &&
        systemctl restart nestyx-gate-executor.service &&
        systemctl restart nestyx-gate-control.service &&
        systemctl restart nestyx-gate-mcp.service
}

http_ok() { # port
    "$PYTHON" -I -c '
import json, ssl, sys, urllib.request
ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE  # loopback probe of the self-signed certificate
opener = urllib.request.build_opener(
    urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ctx))
with opener.open(sys.argv[1], timeout=3) as r:
    sys.exit(0 if r.status == 200 and json.load(r) == {"status": "ok"} else 1)
' "https://127.0.0.1:$1/healthz" 2>/dev/null
}

healthy_now() {
    local unit
    for unit in "${UNITS[@]}"; do
        systemctl is-active --quiet "$unit" || return 1
    done
    http_ok 8443 && http_ok 8444
}

health_check() {
    local deadline=$((SECONDS + HEALTH_TIMEOUT))
    log "Waiting for the services to answer"
    while ((SECONDS <= deadline)); do
        if healthy_now; then return 0; fi
        sleep 1
    done
    warn "Health check failed. See: journalctl -u 'nestyx-gate-*' -n 100"
    return 1
}

# --- failure handling --------------------------------------------------------

undo_first_install() {
    local i kind arg
    warn "Installation failed; removing what this run created."
    for ((i = ${#UNDO[@]} - 1; i >= 0; i--)); do
        kind="${UNDO[i]%%|*}"
        arg="${UNDO[i]#*|}"
        case "$kind" in
            tree) rm -rf "${arg:?}" ;;
            file) rm -f "${arg:?}" ;;
            user) userdel "$arg" || warn "Could not remove user $arg" ;;
            group) groupdel "$arg" || warn "Could not remove group $arg" ;;
            units)
                stop_units "${UNITS[@]}"
                systemctl disable nestyx-gate.target "${UNITS[@]}" >/dev/null 2>&1 || true
                local u
                for u in "${UNITS[@]}" nestyx-gate.target; do rm -f "$UNIT_DIR/$u"; done
                systemctl daemon-reload || true
                ;;
            db) restore_snapshot "$arg" ;;
        esac
    done
}

recover_previous() {
    warn "Restoring release $RECOVER_VERSION and its databases."
    stop_units "${UNITS[@]}"
    restore_snapshot "$RECOVER_SNAPSHOT"
    activate "$RECOVER_VERSION"
    install_units "$RECOVER_VERSION"
    fix_permissions
    if start_all && health_check; then
        warn "Release $RECOVER_VERSION is running again."
    else
        warn "Release $RECOVER_VERSION did not come back healthy. Snapshot: $RECOVER_SNAPSHOT"
    fi
}

on_exit() {
    local status=$?
    trap - EXIT INT TERM
    ((status != 0)) || return 0
    set +e
    if [[ -n "$RECOVER_VERSION" ]]; then
        recover_previous
    elif ((RESTART_ON_FAILURE)); then
        # Stopped, but nothing was changed yet, for example because the snapshot failed.
        warn "Starting release $(current_version) again; nothing was changed."
        start_all || warn "The services did not start. See: journalctl -u 'nestyx-gate-*' -n 100"
    fi
    if ((${#UNDO[@]} > 0)); then undo_first_install; fi
    if [[ -n "$NEW_RELEASE" && "$(current_version)" != "${NEW_RELEASE##*/}" ]]; then
        rm -rf "${NEW_RELEASE:?}"
    fi
    exit "$status"
}

# --- commands ----------------------------------------------------------------

primary_address() {
    ip -4 route get 192.0.2.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -n1
}

print_next_steps() { # [name given with --host]
    local address="${1:-}"
    [[ -n "$address" ]] || address="$(primary_address)"
    [[ "$address" != *:* ]] || address="[$address]"
    cat <<EOF

Nestyx Gate $(current_version) is running.

  Dashboard:  https://${address:-<this-host>}:8443
  MCP:        https://${address:-<this-host>}:8444

The certificate is self-signed; see docs/installation.md to verify or replace it.
Print the one-time setup token for the first administrator with:

  sudo nestyx-gate setup-token
EOF
}

cmd_install() {
    local hosts=() version current
    while (($#)); do
        case "$1" in
            --host)
                [[ -n "${2:-}" ]] || die "--host needs a value."
                hosts+=(--host "$2")
                shift 2
                ;;
            *) die "Unknown option: $1" ;;
        esac
    done
    require_root
    take_lock
    version="$(src_version)"
    current="$(current_version)"
    if [[ -n "$current" ]]; then
        [[ "$current" == "$version" ]] || die "Release $current is already installed." \
            "Use: install.sh upgrade"
        log "Release $version is already installed; checking health."
        health_check || die "The installed release is not healthy." "Run: sudo nestyx-gate doctor"
        return 0
    fi
    preflight
    check_ports
    ensure_packages
    check_kernel

    ensure_accounts
    ensure_directories
    build_release "$version"
    UNDO+=("tree|$OPT/releases/$version")

    # A reinstall over preserved data must be able to put it back.
    if [[ -f "$VAR/control/control.db" || -f "$VAR/executor/vault.db" ]]; then
        snapshot "$version" "$version"
        UNDO+=("db|$SNAPSHOT")
    fi

    log "Initialising configuration and databases"
    gate "$version" init "${hosts[@]+"${hosts[@]}"}" >/dev/null
    gate "$version" migrate
    fix_permissions

    UNDO+=("file|$OPT/current")
    activate "$version"
    UNDO+=("units|")
    install_units "$version"
    if [[ ! -e "$BIN_LINK" && ! -L "$BIN_LINK" ]]; then
        mkdir -p "$(dirname "$BIN_LINK")"
        UNDO+=("file|$BIN_LINK")
        ln -s "$OPT/current/venv/bin/nestyx-gate" "$BIN_LINK"
    fi
    systemctl enable nestyx-gate.target "${UNITS[@]}" >/dev/null 2>&1
    start_all || die "A service failed to start." "See: journalctl -u 'nestyx-gate-*' -n 100"
    systemctl start nestyx-gate.target
    health_check || die "The services did not become healthy." \
        "Check the journal output above this run and retry."
    to_disk "$OPT" "$ETC" "$VAR" "$UNIT_DIR" "$(dirname "$BIN_LINK")"
    UNDO=()
    NEW_RELEASE=""
    # The certificate covers the names given, not necessarily the address.
    print_next_steps "${hosts[1]:-}"
}

cmd_upgrade() {
    (($# == 0)) || die "upgrade takes no options."
    require_root
    take_lock
    local version current
    version="$(src_version)"
    current="$(current_version)"
    [[ -n "$current" ]] || die "Nestyx Gate is not installed." "Use: install.sh install"
    if [[ "$current" == "$version" ]]; then
        log "Release $version is already active; nothing to do."
        return 0
    fi
    [[ "$(printf '%s\n%s\n' "$current" "$version" | sort -V | tail -n1)" == "$version" ]] ||
        die "$version is older than the active release $current." "Use: install.sh rollback"
    preflight
    ensure_packages
    check_kernel
    ensure_accounts
    build_release "$version"
    UNDO=() # accounts created for a new release are harmless if the upgrade fails

    log "Stopping services (netd stays up until the switch)"
    RESTART_ON_FAILURE=1
    stop_units "${DATA_UNITS[@]}"
    snapshot "$current" "$version"
    RECOVER_VERSION="$current"
    RECOVER_SNAPSHOT="$SNAPSHOT"
    RESTART_ON_FAILURE=0
    log "Migrating databases (snapshot: $SNAPSHOT)"
    gate "$version" migrate
    fix_permissions
    activate "$version"
    install_units "$version"
    systemctl enable nestyx-gate.target "${UNITS[@]}" >/dev/null 2>&1
    start_all || die "A service of release $version failed to start."
    health_check || die "Release $version is not healthy."
    RECOVER_VERSION=""
    NEW_RELEASE=""
    prune
    log "Upgraded from $current to $version."
}

confirm() { # assume_yes question
    [[ "$1" == 1 ]] && return 0
    [[ -t 0 ]] || die "Confirmation required." "Add --yes to proceed without a terminal."
    local answer
    read -r -p "$2 [y/N] " answer
    [[ "$answer" == [yY] ]] || die "Cancelled."
}

cmd_rollback() {
    local yes=0 current meta dir from="" source="" key
    while (($#)); do
        case "$1" in
            --yes) yes=1 ;;
            *) die "Unknown option: $1" ;;
        esac
        shift
    done
    require_root
    take_lock
    current="$(current_version)"
    [[ -n "$current" ]] || die "Nestyx Gate is not installed."
    while read -r dir; do
        meta="$VAR/upgrade-backups/$dir/meta"
        [[ -f "$meta" ]] || continue
        if [[ "$(sed -n 's/^to=//p' "$meta")" == "$current" ]]; then
            from="$(sed -n 's/^from=//p' "$meta")"
            if [[ "$from" != "$current" ]] && valid_version "$from" &&
                [[ -d "$OPT/releases/$from" ]]; then
                source="$VAR/upgrade-backups/$dir"
                break
            fi
        fi
    done < <(ls -1 "$VAR/upgrade-backups" 2>/dev/null | sort -r)
    [[ -n "$source" ]] || die "No upgrade snapshot leads back from release $current." \
        "Restore a backup with: nestyx-gate restore FILE"
    # The copy of the vault can only be read with the key of its time.
    key="$(sed -n 's/^key=//p' "$source/meta")"
    [[ -z "$key" ]] || key_ids | grep -Fxq -- "$key" ||
        die "The master key was replaced after the upgrade; the old vault cannot be read any more." \
            "Restore a backup made before the key was replaced: nestyx-gate restore FILE"
    confirm "$yes" "Return to $from? Changes made since the upgrade to $current will be lost."

    RESTART_ON_FAILURE=1
    stop_units "${UNITS[@]}"
    snapshot rollback-from "$current"
    RECOVER_VERSION="$current"
    RECOVER_SNAPSHOT="$SNAPSHOT"
    RESTART_ON_FAILURE=0
    restore_snapshot "$source"
    activate "$from"
    install_units "$from"
    fix_permissions
    start_all || die "A service of release $from failed to start."
    health_check || die "Release $from is not healthy."
    RECOVER_VERSION=""
    mv "$source/meta" "$source/meta.rolled-back"
    prune
    log "Rolled back to $from. The state before the rollback is kept in $SNAPSHOT."
}

cmd_uninstall() {
    local purge=0 yes=0 unit user
    while (($#)); do
        case "$1" in
            --purge) purge=1 ;;
            --yes) yes=1 ;;
            *) die "Unknown option: $1" ;;
        esac
        shift
    done
    require_root
    take_lock
    if ((purge)); then
        confirm "$yes" "Permanently delete the master key, vault, policies and audit log?"
    fi
    log "Stopping and removing services"
    stop_units nestyx-gate.target "${UNITS[@]}"
    systemctl disable nestyx-gate.target "${UNITS[@]}" >/dev/null 2>&1 || true
    for unit in "${UNITS[@]}" nestyx-gate.target; do rm -f "$UNIT_DIR/$unit"; done
    systemctl daemon-reload
    if [[ -L "$BIN_LINK" && "$(readlink "$BIN_LINK")" == "$OPT/current/venv/bin/nestyx-gate" ]]; then
        rm -f "$BIN_LINK"
    fi
    rm -rf "${OPT:?}"
    if ((purge)); then
        rm -rf "${ETC:?}" "${VAR:?}"
        for user in "${USERS[@]}"; do
            if getent passwd "$user" >/dev/null; then
                userdel "$user" || warn "Could not remove user $user"
            fi
        done
        if getent group nestyx-tls >/dev/null; then
            groupdel nestyx-tls || warn "Could not remove group nestyx-tls"
        fi
        log "Removed, including all data. System packages were left installed."
    else
        log "Removed. Keys and data are kept in $ETC and $VAR (use --purge to delete)."
    fi
}

cmd_status() {
    local current unit state port
    current="$(current_version)"
    if [[ -z "$current" ]]; then
        printf 'Nestyx Gate is not installed.\n'
        return 3
    fi
    printf 'Active release: %s\nInstalled releases: %s\n' "$current" \
        "$(ls -1 "$OPT/releases" | tr '\n' ' ')"
    local status=0
    for unit in "${UNITS[@]}"; do
        state="$(systemctl is-active "$unit" 2>/dev/null || true)"
        printf '  %-30s %s\n' "$unit" "${state:-unknown}"
        [[ "$state" == active ]] || status=1
    done
    for port in 8443 8444; do
        if http_ok "$port"; then
            printf '  healthz :%s                  ok\n' "$port"
        else
            printf '  healthz :%s                  FAILED\n' "$port"
            status=1
        fi
    done
    return "$status"
}

main() {
    local command="${1:-}"
    if (($#)); then shift; fi
    umask 022
    trap on_exit EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    case "$command" in
        install) cmd_install "$@" ;;
        upgrade) cmd_upgrade "$@" ;;
        rollback) cmd_rollback "$@" ;;
        uninstall) cmd_uninstall "$@" ;;
        status)
            trap - EXIT
            cmd_status
            ;;
        -h | --help | help) usage ;;
        *)
            usage >&2
            exit 2
            ;;
    esac
}

main "$@"

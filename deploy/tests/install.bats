#!/usr/bin/env bats
# shellcheck disable=SC2012,SC2016,SC2094 # fake command bodies are quoted on purpose
# install.sh logic against a relocated root (NESTYX_ROOT) and fake system tools.
# No package, user or service on the machine running the tests is touched.

setup() {
    T="$BATS_TEST_TMPDIR"
    FAKES="$T/bin"
    CALLS="$T/calls"
    R="$T/root"
    mkdir -p "$FAKES" "$R/etc" "$R/run/systemd/system" "$R/dev/net" "$T/accounts"
    : >"$CALLS"
    ln -s /dev/null "$R/dev/net/tun"
    printf 'ID=debian\nVERSION_ID="13"\n' >"$R/etc/os-release"
    make_fakes
    export PATH="$FAKES:$PATH" CALLS FAKE_T="$T" NESTYX_ROOT="$R"
    export NESTYX_PYTHON="$FAKES/fakepython" NESTYX_HEALTH_TIMEOUT=1
    make_bundle 0.1.0
    make_bundle 0.2.0
}

fake() {
    { printf '#!/usr/bin/env bash\necho "%s $*" >>"$CALLS"\n' "$1"; cat; } >"$FAKES/$1"
    chmod +x "$FAKES/$1"
}

make_fakes() {
    fake id <<<'echo "${FAKE_UID:-0}"'
    fake dpkg <<<'echo amd64'
    fake dpkg-query <<<'echo "install ok installed"'
    fake apt-get <<<'exit 0'
    fake ss <<<'[[ -n "${FAKE_BUSY_PORT:-}" && "$*" == *"$FAKE_BUSY_PORT"* ]] && echo LISTEN; exit 0'
    fake unshare <<<'[[ -z "${FAKE_NO_WG:-}" || "$*" != *wireguard* ]]'
    fake ip <<<'echo "192.0.2.1 dev eth0 src 192.0.2.10"'
    fake chown <<<'exit 0'
    fake getent <<<'[[ -e "$FAKE_T/accounts/$1-$2" ]]'
    fake useradd <<<'n="${@: -1}"; touch "$FAKE_T/accounts/passwd-$n"'
    fake userdel <<<'rm -f "$FAKE_T/accounts/passwd-$1"'
    fake groupadd <<<'touch "$FAKE_T/accounts/group-${@: -1}"'
    fake groupdel <<<'rm -f "$FAKE_T/accounts/group-$1"'
    fake usermod <<<'exit 0'
    fake sync <<<'exit 0'
    fake systemctl <<'EOF'
# A release is "broken" when a marker names the version the symlink points to.
if [[ "$1" == is-active ]]; then echo active; exit 0; fi
exit 0
EOF
    fake fakepython <<'EOF'
if [[ "$1" == -m && "$2" == venv ]]; then
    mkdir -p "$3/bin"
    printf '#!/usr/bin/env bash\nexit 0\n' >"$3/bin/pip"
    cat >"$3/bin/nestyx-gate" <<'GATE'
#!/usr/bin/env bash
version="$(basename "$(dirname "$(dirname "$(dirname "$0")")")")"
echo "gate $version $*" >>"$CALLS"
case "$1" in
    init)
        mkdir -p "$NESTYX_ROOT/etc/nestyx-gate/tls"
        [[ -e "$NESTYX_ROOT/etc/nestyx-gate/master.key" ]] || echo "aaaaaaaa synthetic" >"$NESTYX_ROOT/etc/nestyx-gate/master.key"
        ;;
    migrate)
        echo "schema $version" >>"$NESTYX_ROOT/var/lib/nestyx-gate/control/control.db"
        echo "schema $version" >>"$NESTYX_ROOT/var/lib/nestyx-gate/executor/vault.db"
        [[ "${FAKE_MIGRATE_FAIL:-}" != "$version" ]]
        ;;
esac
GATE
    chmod +x "$3/bin/pip" "$3/bin/nestyx-gate"
    exit 0
fi
case "$*" in
    *version_info*) echo "${FAKE_PY:-3.13}" ;;
    *healthz*)
        active="$(readlink "$NESTYX_ROOT/opt/nestyx-gate/current")"
        [[ "${active##*/}" != "${FAKE_UNHEALTHY:-}" ]]
        ;;
esac
EOF
}

make_bundle() {
    local d="$T/bundle-$1"
    mkdir -p "$d/wheels" "$d/web" "$d/systemd"
    cp "$BATS_TEST_DIRNAME/../install.sh" "$d/"
    cp "$BATS_TEST_DIRNAME"/../systemd/nestyx-gate* "$d/systemd/"
    echo "$1" >"$d/VERSION"
    echo amd64 >"$d/ARCH"
    echo "# synthetic" >"$d/requirements.lock"
    echo ok >"$d/web/index.html"
    (cd "$d" && find . -type f ! -name MANIFEST.sha256 -print0 | xargs -0 sha256sum >MANIFEST.sha256)
}

inst() { # version command...
    local v="$1"
    shift
    run bash "$T/bundle-$v/install.sh" "$@"
}

active() { basename "$(readlink "$R/opt/nestyx-gate/current")"; }
db() { cat "$R/var/lib/nestyx-gate/control/control.db"; }

@test "install creates accounts, release, units and runs init and migrate" {
    inst 0.1.0 install --host gate.example.com
    echo "$output"
    [ "$status" -eq 0 ]
    [ "$(active)" = 0.1.0 ]
    [ -f "$R/etc/systemd/system/nestyx-gate-netd.service" ]
    [ -L "$R/usr/local/bin/nestyx-gate" ]
    grep -q 'gate 0.1.0 init --host gate.example.com' "$CALLS"
    grep -q 'gate 0.1.0 migrate' "$CALLS"
    grep -q 'systemctl enable nestyx-gate.target' "$CALLS"
    [ -e "$T/accounts/passwd-nestyx-ovpn" ]
    [ -e "$T/accounts/group-nestyx-tls" ]
    [[ "$output" == *"https://gate.example.com:8443"* ]]
    [[ "$output" == *"setup-token"* ]]
    [ "$(grep -c '^systemctl.*openvpn' "$CALLS")" -eq 0 ]
}

@test "everything is on the disk before it is used and before it is called done" {
    line() { grep -n "$1" "$CALLS" | "$2" -n1 | cut -d: -f1; }
    inst 0.1.0 install
    [ "$status" -eq 0 ]
    [ "$(line "^sync -f $R/opt/nestyx-gate/releases/0.1.0" head)" -lt "$(line '^gate 0.1.0 init' head)" ]
    [ "$(line "^sync -f $R/opt/nestyx-gate $R/etc/systemd/system" head)" -lt "$(line '^systemctl restart' head)" ]
    [ "$(line "^sync -f .*$R/etc/nestyx-gate .*$R/usr/local/bin" tail)" -gt "$(line '^systemctl restart' tail)" ]
    : >"$CALLS"
    inst 0.2.0 upgrade
    [ "$status" -eq 0 ]
    [ "$(line "^sync -f $R/var/lib/nestyx-gate/upgrade-backups/" head)" -lt "$(line '^gate 0.2.0 migrate' head)" ]
    [ "$(line "^sync -f $R/opt/nestyx-gate $R/etc/systemd/system" head)" -lt "$(line '^systemctl restart' head)" ]
    : >"$CALLS"
    inst 0.2.0 rollback --yes
    [ "$status" -eq 0 ]
    [ "$(line "^sync -f $R/var/lib/nestyx-gate\$" head)" -lt "$(line '^systemctl restart' head)" ]
}

@test "install is idempotent" {
    inst 0.1.0 install
    : >"$CALLS"
    inst 0.1.0 install
    [ "$status" -eq 0 ]
    [ "$(grep -Ec '^(useradd|gate|systemctl (restart|enable))' "$CALLS")" -eq 0 ]
}

@test "failed first install removes only what it created" {
    mkdir -p "$R/etc/systemd/system"
    echo keep >"$R/etc/systemd/system/other.service"
    touch "$T/accounts/passwd-nestyx-ovpn"
    FAKE_UNHEALTHY=0.1.0 inst 0.1.0 install
    echo "$output"
    [ "$status" -ne 0 ]
    [ ! -e "$R/opt/nestyx-gate" ]
    [ ! -e "$R/etc/nestyx-gate" ]
    [ ! -e "$R/var/lib/nestyx-gate" ]
    [ ! -e "$R/etc/systemd/system/nestyx-gate-netd.service" ]
    [ ! -L "$R/usr/local/bin/nestyx-gate" ]
    [ ! -e "$T/accounts/passwd-nestyx-exec" ]
    [ -e "$T/accounts/passwd-nestyx-ovpn" ] # existed before
    [ -e "$R/etc/systemd/system/other.service" ]
}

@test "preflight failures change nothing" {
    FAKE_BUSY_PORT=8444 inst 0.1.0 install
    [[ "$output" == *"port 8444"* ]]
    FAKE_NO_WG=1 inst 0.1.0 install
    [[ "$output" == *"WireGuard"* ]]
    FAKE_PY=3.11 inst 0.1.0 install
    [[ "$output" == *"Python 3.11"* ]]
    FAKE_UID=1000 inst 0.1.0 install
    [[ "$output" == *"as root"* ]]
    printf 'ID=debian\nVERSION_ID="12"\n' >"$R/etc/os-release"
    inst 0.1.0 install
    [[ "$output" == *"Unsupported system"* ]]
    [ ! -e "$R/opt/nestyx-gate" ]
    [ "$(grep -c '^useradd' "$CALLS")" -eq 0 ]
}

@test "modified release file is refused" {
    echo tampered >>"$T/bundle-0.1.0/web/index.html"
    inst 0.1.0 install
    [ "$status" -ne 0 ]
    [[ "$output" == *"manifest"* ]]
}

@test "upgrade switches release and keeps a snapshot" {
    inst 0.1.0 install
    inst 0.2.0 upgrade
    echo "$output"
    [ "$status" -eq 0 ]
    [ "$(active)" = 0.2.0 ]
    [ "$(db | tail -n1)" = "schema 0.2.0" ]
    grep -q '^from=0.1.0$' "$R"/var/lib/nestyx-gate/upgrade-backups/*/meta
}

@test "the web services never get the CA key, not even an old copy" {
    inst 0.1.0 install
    tls="$R/etc/nestyx-gate/tls"
    touch "$tls/server.key" "$tls/ca.key" "$tls/ca.key.before-restore-1"
    chmod 0600 "$tls"/*
    inst 0.2.0 upgrade
    [ "$status" -eq 0 ]
    [ "$(stat -c %a "$tls/server.key")" = 640 ]
    [ "$(stat -c %a "$tls/ca.key")" = 400 ]
    [ "$(stat -c %a "$tls/ca.key.before-restore-1")" = 400 ]
    grep -Eq '^chown root:root .*ca.key.before-restore-1' "$CALLS"
}

@test "upgrade restores release and databases when the health check fails" {
    inst 0.1.0 install
    FAKE_UNHEALTHY=0.2.0 inst 0.2.0 upgrade
    echo "$output"
    [ "$status" -ne 0 ]
    [ "$(active)" = 0.1.0 ]
    [ "$(db)" = "schema 0.1.0" ]
    [ ! -e "$R/opt/nestyx-gate/releases/0.2.0" ]
    [[ "$output" == *"running again"* ]]
}

@test "upgrade restores when the migration fails" {
    inst 0.1.0 install
    FAKE_MIGRATE_FAIL=0.2.0 inst 0.2.0 upgrade
    [ "$status" -ne 0 ]
    [ "$(active)" = 0.1.0 ]
    [ "$(db)" = "schema 0.1.0" ]
}

@test "a refused snapshot leaves the running release running" {
    inst 0.1.0 install
    db="$R/var/lib/nestyx-gate/control/control.db"
    mv "$db" "$T/elsewhere"
    ln -s "$T/elsewhere" "$db"
    : >"$CALLS"
    inst 0.2.0 upgrade
    echo "$output"
    [ "$status" -ne 0 ]
    [ "$(active)" = 0.1.0 ]
    grep -q '^systemctl stop .*nestyx-gate-control' "$CALLS"
    # Started again after the stop, and the data was left alone.
    [ "$(grep -E '^systemctl (stop|restart) .*nestyx-gate-control' "$CALLS" | tail -n1)" = "systemctl restart nestyx-gate-control.service" ]
    [ "$(cat "$T/elsewhere")" = "schema 0.1.0" ]
}

@test "manual rollback returns to the previous release and data" {
    inst 0.1.0 install
    inst 0.2.0 upgrade
    inst 0.2.0 rollback --yes
    echo "$output"
    [ "$status" -eq 0 ]
    [ "$(active)" = 0.1.0 ]
    [ "$(db)" = "schema 0.1.0" ]
}

@test "rollback is refused when the master key was replaced since" {
    # Like the gateway: a new file, because nobody may write to the old one.
    replace_key() { printf '%s synthetic\n' "$@" >"$T/key" && mv -f "$T/key" "$R/etc/nestyx-gate/master.key"; }
    inst 0.1.0 install
    inst 0.2.0 upgrade
    replace_key bbbbbbbb
    : >"$CALLS"
    inst 0.2.0 rollback --yes
    echo "$output"
    [ "$status" -ne 0 ]
    [[ "$output" == *"master key was replaced"* ]]
    [ "$(active)" = 0.2.0 ]
    [ "$(grep -c '^systemctl' "$CALLS")" -eq 0 ] # nothing was stopped
    # While both keys are present the copy is still readable.
    replace_key bbbbbbbb aaaaaaaa
    inst 0.2.0 rollback --yes
    [ "$status" -eq 0 ]
    [ "$(active)" = 0.1.0 ]
}

@test "rollback without an upgrade, and downgrade through upgrade, are refused" {
    inst 0.2.0 install
    inst 0.2.0 rollback --yes
    [ "$status" -ne 0 ]
    inst 0.1.0 upgrade
    [ "$status" -ne 0 ]
    [ "$(active)" = 0.2.0 ]
}

@test "only the last three releases are kept" {
    inst 0.1.0 install
    for v in 0.2.0 0.3.0 0.4.0; do
        make_bundle "$v"
        inst "$v" upgrade
        [ "$status" -eq 0 ]
    done
    [ "$(ls "$R/opt/nestyx-gate/releases" | tr '\n' ' ')" = "0.2.0 0.3.0 0.4.0 " ]
}

@test "uninstall keeps data; purge removes it" {
    inst 0.1.0 install
    inst 0.1.0 uninstall
    [ "$status" -eq 0 ]
    [ ! -e "$R/opt/nestyx-gate" ]
    [ -e "$R/etc/nestyx-gate/master.key" ]
    [ -e "$R/var/lib/nestyx-gate/executor/vault.db" ]
    inst 0.1.0 uninstall --purge
    [ "$status" -ne 0 ] # no terminal and no --yes
    inst 0.1.0 uninstall --purge --yes
    [ "$status" -eq 0 ]
    [ ! -e "$R/etc/nestyx-gate" ]
    [ ! -e "$R/var/lib/nestyx-gate" ]
    [ ! -e "$T/accounts/passwd-nestyx-exec" ]
}

@test "status reports the active release" {
    inst 0.1.0 status
    [ "$status" -eq 3 ]
    inst 0.1.0 install
    inst 0.1.0 status
    [ "$status" -eq 0 ]
    [[ "$output" == *"Active release: 0.1.0"* ]]
}

#!/usr/bin/env bash
# Start two throwaway gateways, one with content and one empty, and run the
# dashboard tests against them. Needs lab/setup.sh and a built dashboard.
# Arguments go to Playwright. SEEDED and EMPTY choose the lab instances (ports).
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
venv="${NESTYX_LAB_VENV:-/opt/nestyx-lab-venv}"
work="$(mktemp -d)"
seeded="${SEEDED:-0}" empty="${EMPTY:-1}"
root=()
((EUID == 0)) || root=(sudo)

[[ -f "$repo/frontend/dist/index.html" ]] || { echo "build the dashboard first: npm run build" >&2; exit 1; }

stop() {
    local pid
    for pid in "$work"/*.pid; do
        [[ -f "$pid" ]] || continue
        "${root[@]}" kill -TERM "$(cat "$pid")" 2>/dev/null || true
    done
    wait
    rm -rf "$work"
}
trap stop EXIT

start() { # instance, arguments of lab.py
    local instance="$1" suffix="${1#0}"
    shift
    "${root[@]}" rm -f "/srv/nestyx-lab$suffix/lab.json"
    # shellcheck disable=SC2016 # expanded by the inner shell
    "${root[@]}" env NESTYX_LAB_INSTANCE="$instance" bash -c 'echo $$ >"$1"; shift; exec "$@"' _ \
        "$work/$instance.pid" "$venv/bin/python" -u "$repo/lab/lab.py" up "$@" >"$work/$instance.log" 2>&1 &
}

ready() { # instance
    local file="/srv/nestyx-lab${1#0}/lab.json" i
    for ((i = 0; i < 120; i++)); do
        [[ -f "$file" ]] && return
        sleep 1
    done
    echo "lab $1 did not start:" >&2
    cat "$work/$1.log" >&2
    exit 1
}

start "$seeded" --seed
start "$empty"
ready "$seeded"
ready "$empty"

cd "$repo/frontend"
NESTYX_GATE_LAB="/srv/nestyx-lab${seeded#0}/lab.json" NESTYX_GATE_EMPTY_LAB="/srv/nestyx-lab${empty#0}/lab.json" \
    npx playwright test "$@"

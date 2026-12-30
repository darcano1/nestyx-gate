#!/usr/bin/env bash
# Build the releases that lifecycle.py installs: the committed state, and three
# synthetic successors. Only for tests; the results must never be published.
#
#   deploy/tests/lifecycle-releases.sh DIRECTORY [amd64|arm64]
#
# current  the version in pyproject.toml
# .1       adds a table
# .2       adds a table, then has a migration that fails
# .3       migrates, but the control service does not start
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
out="${1:?directory for the releases}"
arch="${2:-$(dpkg --print-architecture)}"
[[ -f "$repo/frontend/dist/index.html" ]] || { echo "build the dashboard first" >&2; exit 1; }

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
mkdir -p "$out"
SOURCE_DATE_EPOCH="$(git -C "$repo" log -1 --format=%ct)"
export SOURCE_DATE_EPOCH
current="$(sed -n 's/^version = "\(.*\)"/\1/p' "$repo/backend/pyproject.toml")"

build() { # version kind
    local tree="$work/$1" migrations next after
    mkdir -p "$tree/frontend"
    git -C "$repo" archive HEAD | tar -x -C "$tree"
    cp -R "$repo/frontend/dist" "$tree/frontend/dist"
    sed -i "s/^version = \"$current\"/version = \"$1\"/" "$tree/backend/pyproject.toml"
    sed -i "s/$current/$1/" "$tree/backend/src/nestyx_gate/__init__.py"
    migrations="$tree/backend/src/nestyx_gate/control/migrations"
    # Numbers must follow each other without a gap.
    next="$(printf '%04d' $(($(find "$migrations" -name '*.sql' | wc -l) + 1)))"
    after="$(printf '%04d' $((10#$next + 1)))"
    if [[ "$2" != plain ]]; then
        echo "CREATE TABLE upgrade_probe (id INTEGER PRIMARY KEY);" >"$migrations/${next}_probe.sql"
    fi
    case "$2" in
        broken_migration)
            printf 'CREATE TABLE half_done (id INTEGER);\nINSERT INTO does_not_exist VALUES (1);\n' \
                >"$migrations/${after}_broken.sql"
            ;;
        broken_service)
            echo "CREATE TABLE after_probe (id INTEGER PRIMARY KEY);" >"$migrations/${after}_after.sql"
            echo 'raise RuntimeError("synthetic failure at start")' >>"$tree/backend/src/nestyx_gate/control/app.py"
            ;;
    esac
    DIST_DIR="$out" bash "$tree/deploy/build-release.sh" --arch "$arch" >/dev/null
    rm -rf "$tree"
    echo "built $1 ($2)"
}

build "$current" plain
build "$current.1" schema_change
build "$current.2" broken_migration
build "$current.3" broken_service

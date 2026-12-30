#!/usr/bin/env bash
# Build dist/nestyx-gate-<version>-linux-<arch>.tar.gz, its SBOM and SHA256SUMS.
# Needs network access to PyPI, python3 with venv, and a built frontend/dist.
#
#   deploy/build-release.sh [--arch amd64|arm64]... [--allow-missing-web]
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
DIST="${DIST_DIR:-$REPO/dist}"
PYTHON_VERSIONS=(3.12 3.13 3.14)
ARCHES=()
ALLOW_MISSING_WEB=0

die() {
    printf 'ERROR: %s\n' "$*" >&2
    exit 1
}

while (($#)); do
    case "$1" in
        --arch)
            case "${2:-}" in
                amd64 | arm64) ARCHES+=("$2") ;;
                *) die "--arch must be amd64 or arm64" ;;
            esac
            shift 2
            ;;
        --allow-missing-web)
            ALLOW_MISSING_WEB=1 # development only: the dashboard will be empty
            shift
            ;;
        *) die "unknown option: $1" ;;
    esac
done
((${#ARCHES[@]})) || ARCHES=(amd64 arm64)

[[ -f "$REPO/backend/pyproject.toml" ]] || die "backend/pyproject.toml not found"
[[ -d "$REPO/backend/src/nestyx_gate" ]] || die "backend/src/nestyx_gate not found"
if [[ ! -f "$REPO/frontend/dist/index.html" ]] && ((!ALLOW_MISSING_WEB)); then
    die "frontend/dist is missing: run 'npm ci && npm run build' in frontend/"
fi

if [[ -z "${SOURCE_DATE_EPOCH:-}" ]]; then
    SOURCE_DATE_EPOCH="$(git -C "$REPO" log -1 --format=%ct 2>/dev/null || true)"
    [[ -n "$SOURCE_DATE_EPOCH" ]] || die "set SOURCE_DATE_EPOCH (no git history available)"
fi
export SOURCE_DATE_EPOCH
export LC_ALL=C TZ=UTC
umask 022

VERSION="$(python3 -I -c 'import sys, tomllib
print(tomllib.load(open(sys.argv[1], "rb"))["project"]["version"])' "$REPO/backend/pyproject.toml")"
[[ "$VERSION" =~ ^[0-9][0-9A-Za-z.+-]*$ ]] || die "invalid version: $VERSION"

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# Build tools live in a throwaway environment, never in the release.
python3 -m venv "$WORK/tools"
"$WORK/tools/bin/pip" --disable-pip-version-check install -q "uv>=0.9" "pip>=25"

# Build the project wheel from a clean copy so nothing is written into the tree.
mkdir -p "$WORK/src"
tar -C "$REPO/backend" --exclude=.venv --exclude=__pycache__ --exclude='.*_cache' \
    --exclude=tests --exclude=dist --exclude=build -cf - . | tar -C "$WORK/src" -xf -
"$WORK/tools/bin/pip" --disable-pip-version-check wheel -q --no-deps -w "$WORK/project" "$WORK/src"
WHEEL="$(find "$WORK/project" -name 'nestyx_gate-*.whl')"
[[ -f "$WHEEL" ]] || die "the project wheel was not built"

mkdir -p "$DIST"
for arch in "${ARCHES[@]}"; do
    case "$arch" in
        amd64) machine=x86_64 ;;
        arm64) machine=aarch64 ;;
    esac
    name="nestyx-gate-$VERSION-linux-$arch"
    stage="$WORK/$name"
    mkdir -p "$stage/wheels"
    # Oldest supported glibc is 2.39 (Ubuntu 24.04).
    platforms=()
    for tag in manylinux2014 manylinux_2_17 manylinux_2_24 manylinux_2_26 manylinux_2_27 \
        manylinux_2_28 manylinux_2_31 manylinux_2_34 manylinux_2_35 manylinux_2_39; do
        platforms+=(--platform "${tag}_$machine")
    done
    pins=()
    for py in "${PYTHON_VERSIONS[@]}"; do
        tag="${py/./}"
        # Resolve for the target interpreter: pip evaluates markers against the
        # build host, so it cannot do this step itself.
        "$WORK/tools/bin/uv" pip compile -q --no-header --no-annotate \
            --python-version "$py" --python-platform "$machine-manylinux_2_39" \
            --only-binary :all: "$WORK/src/pyproject.toml" -o "$WORK/req-$arch-$tag.txt"
        grep -E '^[A-Za-z0-9]' "$WORK/req-$arch-$tag.txt" | sed 's/ *;.*//' >"$WORK/pins-$arch-$tag.txt"
        "$WORK/tools/bin/pip" --disable-pip-version-check download -q --no-deps \
            --only-binary=:all: --implementation cp --python-version "$py" \
            --abi "cp$tag" --abi abi3 --abi none "${platforms[@]}" \
            -d "$stage/wheels" -r "$WORK/pins-$arch-$tag.txt"
        pins+=("$py=$WORK/pins-$arch-$tag.txt")
    done
    cp "$WHEEL" "$stage/wheels/"

    python3 -I "$REPO/deploy/release-metadata.py" \
        --stage "$stage" --arch "$arch" --version "$VERSION" \
        --epoch "$SOURCE_DATE_EPOCH" --frontend-lock "$REPO/frontend/package-lock.json" \
        --sbom "$DIST/$name.cdx.json" "${pins[@]}"

    if [[ -d "$REPO/frontend/dist" ]]; then
        cp -R "$REPO/frontend/dist" "$stage/web"
    else
        mkdir "$stage/web"
        echo '<!doctype html><title>Nestyx Gate</title><p>Built without the dashboard.</p>' \
            >"$stage/web/index.html"
    fi
    mkdir "$stage/systemd" "$stage/proxmox" "$stage/docker" "$stage/connector"
    cp "$REPO/connector/src/nestyx_gate_connect.py" "$REPO/connector/README.md" "$stage/connector/"
    cp "$REPO/deploy/docker/Dockerfile" "$REPO/deploy/docker/compose.yaml" "$stage/docker/"
    cp "$REPO"/deploy/systemd/nestyx-gate* "$stage/systemd/"
    cp "$REPO"/deploy/proxmox/*.sh "$stage/proxmox/"
    cp "$REPO/deploy/install.sh" "$REPO/LICENSE" "$stage/"
    if [[ -f "$REPO/NOTICE" ]]; then cp "$REPO/NOTICE" "$stage/"; fi
    printf '%s\n' "$VERSION" >"$stage/VERSION"
    printf '%s\n' "$arch" >"$stage/ARCH"
    cp "$DIST/$name.cdx.json" "$stage/sbom.cdx.json"

    # Shell scripts and units must be LF even when built from a Windows checkout.
    find "$stage/systemd" "$stage/proxmox" "$stage/docker" "$stage/connector" "$stage/install.sh" -type f -exec sed -i 's/\r$//' {} +
    find "$stage" -type d -exec chmod 0755 {} +
    find "$stage" -type f -exec chmod 0644 {} +
    chmod 0755 "$stage/install.sh" "$stage"/proxmox/create-*.sh
    # The manifest is excluded from its own input.
    # shellcheck disable=SC2094
    (cd "$stage" && find . -type f ! -name MANIFEST.sha256 -print0 | sort -z |
        xargs -0 sha256sum >MANIFEST.sha256)
    chmod 0644 "$stage/MANIFEST.sha256"

    tar -C "$WORK" --sort=name --format=gnu --mtime="@$SOURCE_DATE_EPOCH" \
        --owner=0 --group=0 --numeric-owner -cf - "$name" | gzip -n -9 >"$DIST/$name.tar.gz"
    echo "built $DIST/$name.tar.gz"
done

# The connector is also offered on its own: client machines do not need the rest.
sed 's/\r$//' "$REPO/connector/src/nestyx_gate_connect.py" >"$DIST/nestyx_gate_connect.py"

(cd "$DIST" && find . -maxdepth 1 -type f \
    \( -name 'nestyx-gate-*.tar.gz' -o -name 'nestyx-gate-*.cdx.json' -o -name 'nestyx_gate_connect.py' \) \
    -printf '%f\n' | sort | xargs sha256sum >SHA256SUMS)
echo "wrote $DIST/SHA256SUMS"

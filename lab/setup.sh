#!/usr/bin/env bash
# Prepare a disposable Debian or Ubuntu machine for lab/lab.py. Run as root.
# The Python environment goes to /opt/nestyx-lab-venv.
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
venv="${NESTYX_LAB_VENV:-/opt/nestyx-lab-venv}"

((EUID == 0)) || { echo "run as root" >&2; exit 1; }

export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -qy --no-install-recommends \
    python3-venv openssh-server wireguard-tools openvpn nftables iproute2 git
[[ -x "$venv/bin/python" ]] || python3 -m venv "$venv"
"$venv/bin/pip" install -q --disable-pip-version-check -e "$repo/backend[dev]"
# The services run under their own users and load the code from the repository.
directory="$repo"
while [[ "$directory" != / ]]; do
    chmod o+x "$directory"
    directory="$(dirname "$directory")"
done
echo "ready: sudo $venv/bin/python $repo/lab/lab.py up --seed"

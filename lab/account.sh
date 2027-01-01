#!/usr/bin/env bash
# Make a disposable Mac or Linux machine a server for backend/tests/servers: start its
# sshd and create an account with the given shell, a password and a key. What the tests
# need to know goes to the given file.
# Usage: sudo lab/account.sh SHELL FILE
set -euo pipefail

(($# == 2)) || { echo "usage: sudo $0 SHELL FILE" >&2; exit 1; }
((EUID == 0)) || { echo "run as root" >&2; exit 1; }
[[ -n "${CI:-}${NESTYX_DISPOSABLE:-}" ]] || {
    echo "This creates an account and opens the machine for SSH." >&2
    echo "Set NESTYX_DISPOSABLE=1 if you can throw it away afterwards." >&2
    exit 1
}
shell="$1" file="$2" user="nestyx-$(openssl rand -hex 4)" password="$(openssl rand -hex 16)"
directory="$user has spaces in its path"

if [[ "$(uname -s)" == Darwin ]]; then
    platform=macos home="/Users/$directory"
    sysadminctl -addUser "$user" -home "$home" -shell "$shell" -password "$password" 2>/dev/null
    launchctl enable system/com.openssh.sshd
    launchctl bootstrap system /System/Library/LaunchDaemons/ssh.plist 2>/dev/null || true
    # If Remote Login was ever switched on in the settings, only members may log in.
    dseditgroup -o edit -a "$user" -t user com.apple.access_ssh 2>/dev/null || true
else
    platform=linux home="/home/$directory"
    useradd --home-dir "$home" --shell "$shell" "$user"
    chpasswd <<<"$user:$password"
    echo "PasswordAuthentication yes" >/etc/ssh/sshd_config.d/00-nestyx-test.conf
    systemctl restart ssh
fi

mkdir -p "$home/.ssh"
ssh-keygen -q -t ed25519 -N '' -C '' -f "$file.key"
mv "$file.key.pub" "$home/.ssh/authorized_keys"
# No news and no questions at the login: zsh has some for new users, Ubuntu adds another.
touch "$home/.hushlogin" "$home/.zshrc"
echo "skip_global_compinit=1" >"$home/.zshenv"
chown -R "$user" "$home"
chmod -R go= "$home"

cat >"$file" <<JSON
{"platform": "$platform", "host": "127.0.0.1", "port": 22, "user": "$user", "password": "$password",
 "auth": "key", "key_file": "$file.key", "shell": "$shell", "home": "$home"}
JSON
chown "${SUDO_UID:-0}" "$file" "$file.key"
chmod 600 "$file" "$file.key"
echo "ready: NESTYX_SERVER=$file pytest tests/servers"

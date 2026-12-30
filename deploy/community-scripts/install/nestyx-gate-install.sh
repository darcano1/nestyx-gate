#!/usr/bin/env bash

# Copyright (c) 2021-2026 community-scripts ORG
# Author: Danilo Arcano (darcano1)
# License: MIT | https://github.com/community-scripts/DevScripts/raw/main/LICENSE
# Source: https://github.com/darcano1/nestyx-gate

source /dev/stdin <<<"$FUNCTIONS_FILE_PATH"
color
verb_ip6
catch_errors
setting_up_container
network_check
update_os

msg_info "Installing Dependencies"
$STD apt install -y \
  python3-venv \
  wireguard-tools \
  openvpn \
  nftables \
  iproute2
# Nestyx Gate starts its own openvpn processes; the distribution unit is unused.
systemctl disable -q --now openvpn.service
msg_ok "Installed Dependencies"

fetch_and_deploy_gh_release "nestyx-gate" "darcano1/nestyx-gate" "prebuild" "latest" "/opt/nestyx-gate-release" "nestyx-gate-*-linux-$(arch_resolve).tar.gz"

msg_info "Installing Nestyx Gate"
$STD /opt/nestyx-gate-release/install.sh install
msg_ok "Installed Nestyx Gate"

motd_ssh
customize
cleanup_lxc

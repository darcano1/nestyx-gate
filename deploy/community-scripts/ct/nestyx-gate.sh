#!/usr/bin/env bash
# shellcheck disable=SC1090
_CS_DEFAULT_URL="https://raw.githubusercontent.com/community-scripts/DevScripts/main"
_cs_boot="${COMMUNITY_SCRIPTS_CORE_DIR:-$(dirname "${BASH_SOURCE[0]}")/../../core}/core/build.func"
source "$_cs_boot" 2>/dev/null || source <(curl -fsSL "${COMMUNITY_SCRIPTS_CORE_URL:-https://raw.githubusercontent.com/community-scripts/core/main}/core/build.func")

# Copyright (c) 2021-2026 community-scripts ORG
# Author: Danilo Arcano (darcano1)
# License: MIT | https://github.com/community-scripts/DevScripts/raw/main/LICENSE
# Source: https://github.com/darcano1/nestyx-gate

APP="Nestyx-Gate"
var_tags="${var_tags:-security;automation}"
var_cpu="${var_cpu:-2}"
var_ram="${var_ram:-2048}"
var_disk="${var_disk:-12}"
var_os="${var_os:-debian}"
var_version="${var_version:-13}"
var_arm64="${var_arm64:-no}" # arm64 wheels are built but were never tested in a container
var_unprivileged="${var_unprivileged:-1}"
var_nesting="${var_nesting:-1}"
var_tun="${var_tun:-yes}"

header_info "$APP"
variables
color
catch_errors

function update_script() {
  header_info
  check_container_storage
  check_container_resources

  if [[ ! -d /opt/nestyx-gate ]]; then
    msg_error "No Nestyx Gate Installation Found!"
    exit
  fi

  if check_for_gh_release "nestyx-gate" "darcano1/nestyx-gate"; then
    CLEAN_INSTALL=1 fetch_and_deploy_gh_release "nestyx-gate" "darcano1/nestyx-gate" "prebuild" "latest" "/opt/nestyx-gate-release" "nestyx-gate-*-linux-$(arch_resolve).tar.gz"

    msg_info "Upgrading Nestyx Gate"
    $STD /opt/nestyx-gate-release/install.sh upgrade
    msg_ok "Upgraded Nestyx Gate"
    msg_ok "Updated successfully!"
  fi
  exit
}

start
build_container
description

msg_ok "Completed Successfully!\n"
echo -e "${CREATING}${GN}Nestyx Gate setup has been successfully initialized!${CL}"
echo -e "${INFO}${YW}Run 'nestyx-gate setup-token' in the container, then open:${CL}"
echo -e "${TAB}${GATEWAY}${BGN}https://${IP}:8443${CL}"

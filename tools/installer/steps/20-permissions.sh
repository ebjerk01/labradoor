# step: Proxmox user, role, pool (the token itself: 70-credentials.sh)
# Sourced by install-agent.sh (needs lib.sh). 

permissions() {
  step "Proxmox permissions"
  run_tool env STORAGE="$STORAGE" TSTORAGE="$SNIP" BRIDGE="$BRIDGE" ROTATE=0 ACCESS="$PVE_ACCESS" INSTALLER=1 bash "$T/pve-agent-setup.sh" \
    || die "pve-agent-setup.sh failed (output above)"
  if [ "$PVE_ACCESS" = pool ]; then ok "pool agent, user labagent@pve, role LabAgent; read-only on everything else"
  else ok "user labagent@pve: read-only everywhere (setup: Proxmox access read-only)"; fi
}

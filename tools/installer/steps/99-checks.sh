# step: read-only checks and the summary
# Sourced by install-agent.sh (needs lib.sh). 

validate() {
  step "Checks"
  VALID=0; CHECK_OUT="$(vmcheck --all ${LABAGENT_NO_SIGNIN:+--no-signin} 2>&1)" && VALID=1
  say "$(sed 's/^/    /' <<<"$CHECK_OUT")"
  [ -n "${TEMPLATE_VMID:-}" ] || TEMPLATE_VMID="${SAVED[TEMPLATE_VMID]:-9000}"
  if [ "$FULLTEST" = 1 ]; then
    info "dev test: creates and deletes test guests in pool agent"
    local other; other="$(guests | awk -F'\t' -v a="$AGENT_VMID" '$5!="agent" && $1!=a && $4!=1 {print $1; exit}')"
    if ! vm "OTHER_VMID=${other:-$AGENT_VMID} bash ~/$RDIR/tools/dev/pve-token-test.sh" | sed 's/^/    /'; then VALID=0; fi
  fi
}

check_report() {   # check: silent when everything passed; otherwise only what failed
  [ "${VALID:-0}" = 1 ] && [ "$VERBOSE" != 1 ] && exit 0
  if [ "${VALID:-0}" = 1 ]; then printf '\n  all checks passed\n'; exit 0; fi
  [ "$VERBOSE" = 1 ] || { printf 'agent check failed (VM %s):\n' "$AGENT_VMID"; grep -E '^ *FAIL' <<<"$CHECK_OUT" | sed 's/^ */  /'; }
  printf '  every line: bash %s check -v   repair: bash %s\n' "$0" "$0"; exit 1
}

summary() {
  local v; v="$(cli_versions)"
  printf '\n\033[1mSummary\033[0m\n'
  printf '  %-14s %s\n' "Proxmox" "VE $PVEVER, node $NODE, storage $STORAGE, bridge $BRIDGE" \
    "Agent VM" "$AGENT_VMID at $AGENT_ADDR, user $AGENT_USER$( [ "${REUSED:-0}" = 1 ] && echo ' (existing, reused)')" \
    "Setup" "$PRESET: $AI ($PRIMARY works, $( [ "$AUTH" = apikey ] && echo 'API key' || echo subscription)), permissions $PERMS, extras ${FEATURES:-none}" \
    "Start agent" "lab   (here on the host, or in the VM; e.g. lab 'install n8n')" \
    "Change setup" "labradoor-agent configure   (also: check, quick, update, allow ID, rotate-token)" \
    "Template" "$TEMPLATE_VMID (pool agent; new guests: VMIDs $VMID_MIN-$VMID_MAX)" \
    "CLIs" "$v" \
    "Checks" "$( [ "${VALID:-0}" = 1 ] && echo 'all passed' || echo 'FAILED: see the lines above')" \
    "Log / answers" "$LOG / $CONF"
  [ ${#WARNINGS[@]} = 0 ] || { printf '\n  Warnings:\n'; printf '   - %s\n' "${WARNINGS[@]}"; }
  [ "${VALID:-0}" = 1 ]
}

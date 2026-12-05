# step: Debian 13 cloud-init template
# Sourced by install-agent.sh (needs lib.sh). 

template() {
  step "Debian 13 template"
  local id="${TEMPLATE_VMID:-${SAVED[TEMPLATE_VMID]:-9000}}" line name tpl pool
  while :; do
    line="$(guests | awk -F'\t' -v id="$id" '$1==id')"
    [ -z "$line" ] && ! vmid_used "$id" && break
    name="$(cut -f3 <<<"$line")"; tpl="$(cut -f4 <<<"$line")"; pool="$(cut -f5 <<<"$line")"   # cut keeps empty fields
    if [ "$name" = debian13-template ] && [ "$tpl" = 1 ] && [ "$pool" = agent ]; then break; fi
    warn "VMID $id is used by '${name:-another guest}': not touching it, trying $((id+1))"; id=$((id+1))
  done
  save TEMPLATE_VMID "$id"
  if [ -n "$line" ]; then
    if qm config "$id" | grep -q '^cicustom:.*agent-vendor.yaml'; then ok "template $id exists (reused)"; return; fi
    info "template $id has no guest-agent vendor data: rebuilding it"
    run_tool env VMID="$id" STORAGE="$STORAGE" BRIDGE="$BRIDGE" SNIP="$SNIP" REBUILD=1 bash "$T/pve-make-template.sh" \
      || die "could not rebuild template $id" "it may have linked clones; remove them or set TEMPLATE_VMID=<free id>"
  else
    run_tool env VMID="$id" STORAGE="$STORAGE" BRIDGE="$BRIDGE" SNIP="$SNIP" bash "$T/pve-make-template.sh" \
      || die "could not build template $id"
  fi
  ok "template $id ready"
}


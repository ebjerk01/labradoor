# steps: Proxmox CA + env file on the VM; the API token
# Sourced by install-agent.sh (needs lib.sh). 

vm_env() {
  step "Proxmox address and certificate on the VM"
  [ -n "${TEMPLATE_VMID:-}" ] || TEMPLATE_VMID="${SAVED[TEMPLATE_VMID]:-9000}"
  local sans fqdn url hosts=""; fqdn="$(hostname -f 2>/dev/null || hostname)"
  sans="$(openssl x509 -in "$PVE_ETC/local/pve-ssl.pem" -noout -ext subjectAltName 2>/dev/null | tail -n +2 | tr ',' '\n' | sed 's/^ *//')"
  if grep -qx "IP Address:$HOST_IP" <<<"$sans"; then url="https://$HOST_IP:8006"
  elif grep -qx "DNS:$fqdn" <<<"$sans"; then url="https://$fqdn:8006"; hosts="$HOST_IP $fqdn"
  elif grep -qx "DNS:$NODE" <<<"$sans"; then url="https://$NODE:8006"; hosts="$HOST_IP $NODE"
  else die "the Proxmox certificate names neither $HOST_IP nor $fqdn" "pvecm updatecerts --force, then re-run"; fi
  [ -z "$hosts" ] || vm "grep -qxF '$hosts' /etc/hosts || echo '$hosts' | sudo -n tee -a /etc/hosts >/dev/null"
  vm 'umask 077; mkdir -p ~/.config/labagent && cat > ~/.config/labagent/pve-root-ca.pem' < "$PVE_ETC/pve-root-ca.pem" \
    || die "copying the CA certificate failed"
  # Static addresses for the guests the agent creates: a range outside the router's DHCP pool (asked once).
  local net="${HOST_IP%.*}"
  setting GUEST_IPS dhcp "Static IP range for new guests, outside your router's DHCP pool (e.g. $net.200-$net.249), or dhcp"
  if [ "$GUEST_IPS" != dhcp ]; then
    local a="${GUEST_IPS%%-*}" b="${GUEST_IPS#*-}"
    [[ "$GUEST_IPS" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}-([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] && [ "${a%.*}" = "${b%.*}" ] \
      && [ "${a##*.}" -le "${b##*.}" ] && [ "${b##*.}" -le 254 ] \
      || die "GUEST_IPS '$GUEST_IPS' is not a range like $net.200-$net.249 (same /24)" "GUEST_IPS=a.b.c.X-a.b.c.Y bash install-agent.sh, or GUEST_IPS=dhcp"
    [ "${a%.*}" = "$net" ] || warn "range $GUEST_IPS is not in the host's network $HOST_CIDR"
  fi
  printf '%s\n' "# written by install-agent.sh (no secrets)" "PVE_URL=$url" "PVE_NODE=$NODE" \
    'PVE_CACERT=$HOME/.config/labagent/pve-root-ca.pem' 'TOKEN_FILE=$HOME/.config/labagent/token' "POOL=agent" \
    "STORAGE=$STORAGE" "BRIDGE=$BRIDGE" "TEMPLATE_VMID=$TEMPLATE_VMID" "VMID_MIN=$VMID_MIN" "VMID_MAX=$VMID_MAX" \
    "GATEWAY=$GW_DEF" "DNS=${DNS_DEF:-}" "PREFIX=${HOST_CIDR#*/}" "GUEST_IPS=$GUEST_IPS" | vm 'umask 077; cat > ~/.config/labagent/env' || die "writing the agent env failed"
  ok "CA + env on the VM: $url, TLS verified with the Proxmox CA"
}

token() {   # a working token is kept; a new one (first install, rotate-token, or none that works) goes over ssh stdin
  step "Proxmox API token"
  [ -n "${TEMPLATE_VMID:-}" ] || TEMPLATE_VMID="${SAVED[TEMPLATE_VMID]:-9000}"
  if [ "$ROTATE" = 1 ]; then mint_token; ROTATE=0
  elif [ -s "$TOKEN_OUT" ]; then :
  elif pvesh get /access/users/labagent@pve/token/lab >/dev/null 2>&1; then
    if vmcheck --token >/dev/null 2>&1; then ok "existing token on the VM works (kept)"; return; fi
    warn "the VM has no working Proxmox token, and its secret cannot be read back from Proxmox"
    confirm "Create a new token (the old one stops working)?" y || die "no working token" "bash install-agent.sh rotate-token"
    mint_token
  else mint_token; fi
  push_token
  vmcheck --token | sed 's/^/      /' || die "the token does not work from the VM (checks above)" "bash install-agent.sh rotate-token"
  shred -u "$TOKEN_OUT" 2>/dev/null || rm -f "$TOKEN_OUT"
  ok "token works from the VM; host copy shredded"
}
mint_token() {
  run_tool env TOKEN_ONLY=1 ROTATE=1 INSTALLER=1 bash "$T/pve-agent-setup.sh" || die "creating the token failed" "run bash install-agent.sh once (it sets up the user)"
  [ -s "$TOKEN_OUT" ] || die "no new token in $TOKEN_OUT"
}
push_token() {
  vm 'umask 077; mkdir -p ~/.config/labagent && cat > ~/.config/labagent/token.new && mv ~/.config/labagent/token.new ~/.config/labagent/token' \
    < "$TOKEN_OUT" || die "copying the token to the VM failed" "the new token is still in $TOKEN_OUT; re-run"
  info "token copied over ssh (never shown)"
}

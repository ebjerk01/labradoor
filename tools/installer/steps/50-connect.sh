# step: ssh to the agent VM and prove it is the right machine
# Sourced by install-agent.sh (needs lib.sh). 

connect() {
  step "SSH to the agent VM"
  local i
  info "waiting for the VM's address (guest agent)"
  AGENT_ADDR=""
  for i in $(seq 1 60); do AGENT_ADDR="$(vm_ip)"; [ -n "$AGENT_ADDR" ] && break; sleep 5; done
  if [ -z "$AGENT_ADDR" ] && [ "${AGENT_IP:-dhcp}" != dhcp ]; then AGENT_ADDR="${AGENT_IP%/*}"; fi
  [ -n "$AGENT_ADDR" ] || die "no address for VM $AGENT_VMID after 5 min" "check the VM's console (qm terminal $AGENT_VMID); qemu-guest-agent must run in it"
  ok "VM $AGENT_VMID at $AGENT_ADDR"
  for i in $(seq 1 30); do vm true 2>/dev/null && break
    # check mode retries too (sshd may still be starting) but never adds keys
    if [ "$i" = 1 ] && [ "${REUSED:-0}" = 1 ] && [ "$MODE" != check ]; then add_key_via_agent; continue; fi; sleep 5; done
  vm true 2>/dev/null || die "ssh $AGENT_USER@$AGENT_ADDR with the installer key fails" "is AGENT_USER right? add $KEY.pub to ~$AGENT_USER/.ssh/authorized_keys in the VM"
  # Right machine? The VM reports the SMBIOS UUID Proxmox gave VM $AGENT_VMID (an IP conflict would show here).
  local want got; want="$(qmconf smbios1 | sed -n 's/.*uuid=\([0-9a-fA-F-]*\).*/\1/p')"
  got="$(vm 'sudo -n cat /sys/class/dmi/id/product_uuid' 2>/dev/null || true)"
  [ -n "$got" ] || die "user $AGENT_USER has no passwordless sudo on the VM" "in the VM: echo '$AGENT_USER ALL=(ALL) NOPASSWD:ALL' | sudo tee /etc/sudoers.d/$AGENT_USER"
  [ -z "$want" ] || [ "${want,,}" = "${got,,}" ] || die "$AGENT_ADDR is not VM $AGENT_VMID (SMBIOS UUID differs): IP conflict?" "fix the address conflict, then re-run"
  vm '[ ! -e /etc/pve ]' || die "$AGENT_ADDR is a Proxmox host, not the agent VM"
  ok "ssh $AGENT_USER@$AGENT_ADDR works and it is VM $AGENT_VMID"
}

add_key_via_agent() {   # existing VM: authorize the installer key through the guest agent (no password needed)
  local pub; pub="$(cat "$KEY.pub")"
  info "authorizing the installer key in VM $AGENT_VMID via the guest agent"
  qm guest exec "$AGENT_VMID" --timeout 30 -- sh -c "h=\$(getent passwd '$AGENT_USER' | cut -d: -f6); [ -n \"\$h\" ] || exit 3
    mkdir -p \"\$h/.ssh\"; touch \"\$h/.ssh/authorized_keys\"; grep -qxF '$pub' \"\$h/.ssh/authorized_keys\" || echo '$pub' >> \"\$h/.ssh/authorized_keys\"
    chown -R '$AGENT_USER': \"\$h/.ssh\"; chmod 700 \"\$h/.ssh\"; chmod 600 \"\$h/.ssh/authorized_keys\"" 2>&1 \
    | grep -q '"exitcode" *: *0' || warn "could not add the key via the guest agent (user $AGENT_USER exists?)"
}


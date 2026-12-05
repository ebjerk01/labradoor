# step: agent workspace ~/lab, extras, the host commands lab and labradoor-agent
# Sourced by install-agent.sh (needs lib.sh). 

workspace() {
  step "Agent workspace"
  # the VM's copy of the setup choices; setup.sh builds the workspace from it
  agent_conf | vm 'umask 077; mkdir -p ~/.config/labagent && cat > ~/.config/labagent/agent.conf' || die "writing the setup choices to the VM failed"
  # the Claude-app connection and the timers are user services: lingering lets them run with nobody logged in
  qm guest exec "$AGENT_VMID" --timeout 30 -- loginctl enable-linger "$AGENT_USER" >/dev/null 2>&1 \
    || warn "could not enable lingering for $AGENT_USER: the Claude-app connection and timers stop when nobody is logged in"
  vm "bash ~/$RDIR/tools/agent/setup.sh" 2>&1 | sed 's/^/      /' || die "setting up the agent workspace failed (output above)"
  ok "~/lab: runbook, permissions ($PERMS), commands, extras: ${FEATURES:-none}"
  # `lab` on the Proxmox host too: opens the agent in the VM over ssh (installer key), so no console login is needed
  local hl="$LAB_BIN_DIR/lab"
  if [ ! -e "$hl" ] || grep -q 'install-agent.sh' "$hl"; then
    cat > "$hl" <<EOF
#!/bin/sh
# written by install-agent.sh: start the homelab agent in VM $AGENT_VMID (lab, or lab "install n8n")
S="ssh -t -i $KEY -o UserKnownHostsFile=$KH -o StrictHostKeyChecking=accept-new $AGENT_USER@$AGENT_ADDR"
rc=0
if [ \$# -eq 0 ]; then \$S .local/bin/lab || rc=\$?
# the request travels base64-encoded: no quoting problems through ssh
else \$S ".local/bin/lab --b64 \$(printf '%s' "\$*" | base64 | tr -d '\\n')" || rc=\$?; fi
# if the session ended abruptly, the terminal can be left in mouse/paste mode (mouse moves type garbage): reset it
printf '\\033[?1000l\\033[?1002l\\033[?1003l\\033[?1006l\\033[?1015l\\033[?2004l\\033[?25h'; stty sane 2>/dev/null
exit \$rc
EOF
    chmod 755 "$hl" && ok "command 'lab' on this host opens the agent (VM $AGENT_VMID, $AGENT_ADDR)"
  else warn "$hl exists and is not ours: not replaced"; fi
  # `labradoor-agent` on the host: this installer, wherever it lives (labradoor-agent configure / check / allow ...)
  local ha="$LAB_BIN_DIR/labradoor-agent"
  if [ ! -e "$ha" ] || grep -q 'install-agent.sh' "$ha"; then
    printf '#!/bin/sh\n# written by install-agent.sh: the agent installer (labradoor-agent configure | check | quick | update | allow | rotate-token)\nexec bash %q "$@"\n' "$REPO/install-agent.sh" > "$ha"
    chmod 755 "$ha"
  fi
}


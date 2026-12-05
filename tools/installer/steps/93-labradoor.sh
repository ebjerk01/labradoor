# step: link the agent to Labradoor's module `agent` (extra "labradoor"): module key + status address
# Sourced by install-agent.sh (needs lib.sh). Touches only the module's own config in the Labradoor container:
# `lab-admin keygen agent` (only when there is no key yet), `lab-admin config agent url=...`, and the gateway restart
# lab-admin asks for after a config change.

STATUS_PORT=8377
# this installer runs with umask 077 and pct exec hands the umask on: inside the container it must be the usual 022,
# or files lab-admin creates there (the module key, group lab) come out unreadable for the gateway
ct() { ( umask 022; pct exec "$LAB_CT" -- "$@" ); }
dashboard() {
  step "Labradoor module"
  if [[ ",$FEATURES," != *",labradoor,"* ]]; then info "extra 'labradoor' is off: nothing linked"; return 0; fi
  local ids=() id n from url cur changed=0
  for id in $(pct list 2>/dev/null | awk 'NR>1 && $2=="running"{print $1}'); do
    if pct config "$id" 2>/dev/null | grep -Eq '^tags:.*(^|[ ,;])labradoor([ ,;]|$)'; then ids+=("$id"); fi; done
  n=${#ids[@]}
  if [ "$n" = 0 ]; then info "no running Labradoor container on this node: the agent works without it (re-run after installing Labradoor)"; return 0; fi
  LAB_CT="${LABRADOOR_CTID:-${SAVED[LABRADOOR_CTID]:-${ids[0]}}}"
  [ "$n" = 1 ] || [ -n "${LABRADOOR_CTID:-${SAVED[LABRADOOR_CTID]:-}}" ] || warn "several Labradoor containers (${ids[*]}): using $LAB_CT (other: LABRADOOR_CTID=<id>)"
  if ! ct lab-admin modules 2>/dev/null | grep -q '^agent '; then
    info "Labradoor in container $LAB_CT has no module 'agent' (older release): skipped, the agent works without it"; return 0; fi
  save LABRADOOR_CTID "$LAB_CT"
  from="$(ct sh -c "ip -4 -o addr show scope global | awk '{print \$4}' | cut -d/ -f1 | head -1" 2>/dev/null || true)"
  # the module key: made once in the container (an existing one is never replaced), piped to the VM over ssh when the
  # VM's copy differs. It never passes through a variable, an argument, the screen or the log.
  ct test -s /etc/lab/keys/agent.key || ct lab-admin keygen agent >/dev/null 2>&1 || die "lab-admin keygen agent failed in container $LAB_CT"
  # the gateway (user lab) must be able to read it: 0640 root:lab is what keygen means to write
  ct runuser -u lab -- test -r /etc/lab/keys/agent.key || ct chmod 640 /etc/lab/keys/agent.key \
    || warn "the gateway cannot read /etc/lab/keys/agent.key in container $LAB_CT"
  if [ "$(ct sh -c 'sha256sum < /etc/lab/keys/agent.key' | awk '{print $1}')" != "$(vm '[ ! -r ~/.config/labagent/labradoor.key ] || sha256sum < ~/.config/labagent/labradoor.key' | awk '{print $1}')" ]; then
    ct cat /etc/lab/keys/agent.key | vm 'umask 077; mkdir -p ~/.config/labagent && cat > ~/.config/labagent/labradoor.key.new && [ -s ~/.config/labagent/labradoor.key.new ] && mv ~/.config/labagent/labradoor.key.new ~/.config/labagent/labradoor.key' \
      || die "copying the module key to the VM failed"
    info "module key copied from container $LAB_CT to the VM (never shown)"
  fi
  printf '%s\n' "$from" | vm 'umask 077; cat > ~/.config/labagent/labradoor.from' || die "writing the gateway address to the VM failed"
  vm "bash ~/$RDIR/tools/agent/features/labradoor/enable.sh" 2>&1 | sed 's/^/      /' || warn "the status service did not start on the VM"
  url="http://$AGENT_ADDR:$STATUS_PORT"
  cur="$(ct lab-admin config agent 2>/dev/null | awk '$1=="url"{print $NF}')"
  if [ "$cur" != "$url" ]; then ct lab-admin config agent "url=$url" >/dev/null || die "lab-admin config agent failed in container $LAB_CT"; changed=1; fi
  if [ "$changed" = 1 ]; then ct systemctl restart lab || warn "could not restart the gateway in container $LAB_CT (systemctl restart lab)"; fi
  # proof, end to end: as the gateway's own user, sign a request with the key the way the gateway does; the VM must answer 200
  local code=""; for _ in 1 2 3 4 5; do
    code="$( ( umask 022; pct exec "$LAB_CT" -- runuser -u lab -- python3 -I - "$url" ) 2>/dev/null <<'PY' || true
import sys, urllib.request
sys.path.insert(0, "/opt/lab/sdk/python")
import labauth
try:
    key = labauth.load_key("/etc/lab/keys/agent.key")
    head = {"X-Lab-Auth": labauth.sign(key, {"u": "lab-admin", "n": "agent installer", "r": "owner", "g": [], "m": "agent"})}
    print(urllib.request.urlopen(urllib.request.Request(sys.argv[1] + "/api/status", headers=head), timeout=8).status)
except urllib.error.HTTPError as e:
    print(e.code)
except PermissionError:
    print("nokey")
except OSError:
    print("unreachable")
PY
)"; [ "$code" = 200 ] && break; sleep 2; done
  case "$code" in
    200) ok "Labradoor (container $LAB_CT) shows the agent: module 'agent' -> $url (signed requests only)";;
    nokey) warn "the gateway's user cannot read the module key in container $LAB_CT (/etc/lab/keys/agent.key should be 0640 root:lab)";;
    401|403) warn "the status page on the VM refuses container $LAB_CT's signed request ($code): keys or the gateway address differ; re-run";;
    *) warn "container $LAB_CT cannot reach $url (${code:-no answer}): check a firewall between them";;
  esac
}

# step: find or create the agent VM
# Sourced by install-agent.sh (needs lib.sh). 

agent_vm() {
  step "Agent VM"
  [ -s "$KEY" ] || ssh-keygen -q -t ed25519 -N '' -C "labradoor-installer@$NODE" -f "$KEY"
  local id="${AGENT_VMID:-${SAVED[AGENT_VMID]:-}}" found n line
  if [ -z "$id" ]; then
    found="$(guests | awk -F'\t' '$2=="qemu" && ($3=="labradoor-agent" || $6 ~ /(^|;)labradoor-agent(;|$)/){print $1}')"
    n="$(wc -w <<<"$found")"
    [ "$n" -le 1 ] || die "several agent VMs found: $(tr '\n' ' ' <<<"$found")" "pick one: AGENT_VMID=<id> bash install-agent.sh"
    if [ "$n" = 1 ]; then
      confirm "Found agent VM $found ($(guests | awk -F'\t' -v id="$found" '$1==id{print $3}')). Use it (nothing in it is reset)?" y \
        || die "not using VM $found" "AGENT_VMID=<new free id> to create another"
      id="$found"
    fi
  fi
  if [ -n "$id" ] && qm status "$id" >/dev/null 2>&1; then
    line="$(guests | awk -F'\t' -v id="$id" '$1==id')"
    [ "$(cut -f2 <<<"$line")" = qemu ] || die "guest $id is not a VM" "AGENT_VMID=<the agent VM>"
    # Identity is checked every run, saved id or not: a deleted agent VM's id may belong to another guest now.
    if [ "$(cut -f3 <<<"$line")" != labradoor-agent ] && ! [[ "$(cut -f6 <<<"$line")" =~ (^|;)labradoor-agent(;|$) ]]; then
      die "VMID $id is '$(cut -f3 <<<"$line")', not an agent VM" "choose a free AGENT_VMID, or name/tag that VM labradoor-agent"
    fi
    save AGENT_VMID "$id"; REUSED=1
    AGENT_USER="${AGENT_USER:-${SAVED[AGENT_USER]:-$(qmconf ciuser)}}"
    setting AGENT_USER "${AGENT_USER:-agent}" "Login user on VM $id"
    if [ "$(qm status "$id" | awk '{print $2}')" != running ]; then
      [ "$MODE" != check ] || die "VM $id is not running (check mode changes nothing)" "qm start $id, then re-run check"
      [ "$MODE" = install ] || die "VM $id is not running" "qm start $id, then re-run"
      info "starting VM $id"; qm start "$id" >/dev/null
    fi
    ok "using existing VM $id ($(cut -f3 <<<"$line")), user $AGENT_USER"
    return
  fi
  [ -z "$id" ] || ! vmid_used "$id" || die "VMID $id is used on another node" "choose another AGENT_VMID"
  [ "$MODE" = install ] || die "no agent VM found" "run bash install-agent.sh (no command) to create one"

  REUSED=0
  setting AGENT_VMID "${id:-$(pvesh get /cluster/nextid)}" "VMID for the new agent VM"
  vmid_used "$AGENT_VMID" && die "VMID $AGENT_VMID is already used" "AGENT_VMID=<free id>"
  setting AGENT_NAME labradoor-agent "VM name"
  setting AGENT_USER agent "Login user (cloud-init, passwordless sudo)"
  [[ "$AGENT_USER" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] || die "invalid user name '$AGENT_USER'"
  setting AGENT_IP dhcp "Address: 'dhcp', or static a.b.c.d/${HOST_CIDR#*/}"
  local ipcfg=ip=dhcp
  if [ "$AGENT_IP" != dhcp ]; then
    [[ "$AGENT_IP" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}(/[0-9]{1,2})?$ ]] || die "'$AGENT_IP' is not an IPv4 address" "AGENT_IP=dhcp or a.b.c.d/nn"
    [[ "$AGENT_IP" == */* ]] || save AGENT_IP "$AGENT_IP/${HOST_CIDR#*/}"
    setting AGENT_GW "$GW_DEF" "Gateway"; setting AGENT_DNS "${DNS_DEF:-$AGENT_GW}" "DNS server"
    check_ip_free "${AGENT_IP%/*}"
    ipcfg="ip=$AGENT_IP,gw=$AGENT_GW"
  fi
  setting AGENT_CORES 2 "CPU cores"; setting AGENT_MEM 4096 "Memory (MB)"; setting AGENT_DISK 32 "Disk (GB)"
  [ -z "${MEM_FREE_MB:-}" ] || [ "$MEM_FREE_MB" -ge $((AGENT_MEM + 512)) ] || warn "only ${MEM_FREE_MB} MB RAM available for a ${AGENT_MEM} MB VM"
  [ -z "${STORE_FREE_GB:-}" ] || [ "$STORE_FREE_GB" -ge $((AGENT_DISK + 10)) ] \
    || die "storage $STORAGE has ${STORE_FREE_GB} GB free, need $((AGENT_DISK + 10))" "AGENT_DISK=<smaller> or STORAGE=<other>"

  local keys="$STATE/agent-keys.pub" src="${SSH_PUBKEYS:-/root/.ssh/authorized_keys}"
  { cat "$KEY.pub"; [ ! -r "$src" ] || grep -E '^(ssh-|ecdsa-|sk-)' "$src" || true; } | sort -u > "$keys"
  info "ssh keys for the VM: installer key + $(($(wc -l < "$keys") - 1)) from $src"
  run_tool env VMID="$AGENT_VMID" NAME="$AGENT_NAME" CIUSER="$AGENT_USER" SSHKEY="$keys" IPCFG="$ipcfg" \
    NAMESERVER="${AGENT_DNS:-}" CORES="$AGENT_CORES" MEMORY="$AGENT_MEM" DISK="$AGENT_DISK" STORAGE="$STORAGE" \
    BRIDGE="$BRIDGE" SNIP="$SNIP" bash "$T/pve-create-agent-vm.sh" || die "could not create VM $AGENT_VMID"
  ok "VM $AGENT_VMID created and started"
}

check_ip_free() {   # before creating anything: not the host, not in any guest's config, not answering on the LAN
  local ip="$1" re hit; re="ip=${1//./\\.}(/|,|\$)"
  [ "$ip" != "$HOST_IP" ] || die "$ip is this Proxmox host" "AGENT_IP=<free address>"
  hit="$(grep -rlsE "$re" "$PVE_ETC"/nodes/*/qemu-server/ "$PVE_ETC"/nodes/*/lxc/ 2>/dev/null | xargs -rn1 basename | tr '\n' ' ' || true)"
  if [ -n "$hit" ]; then
    die "$ip is configured on another guest ($hit)" "AGENT_IP=<free address>"
  fi
  if ping -c 2 -W 1 "$ip" >/dev/null 2>&1 || ip neigh show "$ip" 2>/dev/null | grep -qE 'REACHABLE|STALE|DELAY'; then
    die "$ip already answers on the network" "AGENT_IP=<free address> (or reserve one in your router's DHCP)"
  fi
  ok "$ip is free"
}


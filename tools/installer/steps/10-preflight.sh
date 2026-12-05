# step: Proxmox host checks (root, version, bridge, storage); apt with the no-subscription fix
# Sourced by install-agent.sh (needs lib.sh). 

preflight() {
  step "Proxmox host"
  [ "$(id -u)" = 0 ] || die "must run as root" "sudo -i, then re-run"
  { command -v pveversion >/dev/null && [ -d "$PVE_ETC/nodes" ]; } \
    || die "this is not a Proxmox VE host" "run install-agent.sh on the Proxmox host itself (not in the agent VM or on your PC)"
  PVEVER="$(pveversion | sed -n 's#^pve-manager/\([0-9.]*\).*#\1#p')"; PVEMAJ="${PVEVER%%.*}"
  [ "${PVEMAJ:-0}" -ge 8 ] || die "Proxmox VE ${PVEVER:-?} is not supported" "upgrade to PVE 8 or 9"
  NODE="$(hostname -s)"; [ -d "$PVE_ETC/nodes/$NODE" ] || die "no node directory for '$NODE'" "hostname must match the Proxmox node name"
  ok "Proxmox VE $PVEVER, node $NODE"

  local need=() c; for c in curl perl openssl ssh ssh-keygen sha512sum tar; do command -v "$c" >/dev/null || need+=("$c"); done
  [ ${#need[@]} = 0 ] || apt_host curl perl openssl openssh-client coreutils tar
  perl -MJSON::PP -e1 2>/dev/null || apt_host perl-modules
  ok "host tools present"

  local br brs; br="$(ip -4 route show default | awk '{for(i=1;i<NF;i++) if($i=="dev") {print $(i+1); exit}}')"
  brs="$(ip -o link show type bridge 2>/dev/null | awk -F': ' '{print $2}' | sed 's/@.*//' | grep '^vmbr' || true)"
  [[ "$br" == vmbr* ]] || br="$(head -1 <<<"$brs")"
  pick BRIDGE "$brs" "${br:-vmbr0}" "Network bridge for the agent and its guests ($(tr '\n' ' ' <<<"$brs"))"
  ip link show "$BRIDGE" >/dev/null 2>&1 || die "bridge $BRIDGE not found" "BRIDGE=<name> bash install-agent.sh"
  HOST_CIDR="$(ip -4 -o addr show dev "$BRIDGE" | awk '{print $4; exit}')"; HOST_IP="${HOST_CIDR%/*}"
  [ -n "$HOST_IP" ] || die "the host has no IPv4 address on $BRIDGE" "pick the bridge that carries the LAN: BRIDGE=..."
  GW_DEF="$(ip -4 route show default | awk '{print $3; exit}')"
  DNS_DEF="$(awk '/^nameserver/{print $2; exit}' /etc/resolv.conf 2>/dev/null || true)"
  ok "network: $BRIDGE, host $HOST_CIDR, gateway ${GW_DEF:-none}"

  local st; st="$(pvesm status -content images 2>/dev/null | awk 'NR>1 && $3=="active"{print $1}')"
  local def; def="$(grep -xE 'local-lvm|local-zfs' <<<"$st" | head -1 || true)"; def="${def:-$(head -1 <<<"$st")}"
  [ -n "$def" ] || die "no active storage for VM disks" "enable 'Disk image' content on a storage"
  pick STORAGE "$st" "$def" "Storage for VM disks ($(tr '\n' ' ' <<<"$st"))"
  grep -qx "$STORAGE" <<<"$st" || die "storage $STORAGE cannot hold VM disks" "STORAGE=<one of: $(tr '\n' ' ' <<<"$st")>"
  local dirs; dirs="$(pvesm status 2>/dev/null | awk 'NR>1 && $2=="dir" && $3=="active"{print $1}')"
  pick SNIP "$dirs" "$(grep -x local <<<"$dirs" || head -1 <<<"$dirs")" "Directory storage for cloud-init snippets ($(tr '\n' ' ' <<<"$dirs"))"
  [ -n "$SNIP" ] || die "no directory storage for cloud-init snippets" "SNIP=<a dir storage>"
  STORE_FREE_GB="$(pvesm status 2>/dev/null | awk -v s="$STORAGE" '$1==s{printf "%d", $6/1048576}')"
  MEM_FREE_MB="$(awk '/MemAvailable/{printf "%d", $2/1024}' /proc/meminfo 2>/dev/null || true)"
  ok "storage $STORAGE (${STORE_FREE_GB:-?} GB free), snippets on $SNIP, ${MEM_FREE_MB:-?} MB RAM available"
}

apt_host() {   # only when a host tool is missing; handles the no-subscription enterprise repo (HTTP 401)
  info "installing on the host: $*"
  if ! apt-get update -qq 2>"$STATE/apt.err"; then
    if grep -qiE '401|enterprise' "$STATE/apt.err"; then
      warn "apt cannot use the Proxmox enterprise repository (no subscription)"
      confirm "Switch this host to the pve-no-subscription repository?" y \
        || die "apt update failed (enterprise repo)" "disable the enterprise repo by hand, or install: $*"
      fix_repos; apt-get update -qq 2>"$STATE/apt.err" || die "apt update still fails: $(tail -1 "$STATE/apt.err")" "check /etc/apt/sources.list.d"
    else die "apt update failed: $(tail -1 "$STATE/apt.err")" "check the host's network and apt sources"; fi
  fi
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "$@" >/dev/null || die "apt install $* failed"
}
fix_repos() {
  local d=/etc/apt/sources.list.d f cn; cn="$(. /etc/os-release; echo "$VERSION_CODENAME")"
  for f in "$d"/*.list; do [ -f "$f" ] && grep -q enterprise.proxmox.com "$f" && sed -i '/enterprise.proxmox.com/s/^deb /# deb /' "$f"; done
  for f in "$d"/*.sources; do [ -f "$f" ] && grep -q enterprise.proxmox.com "$f" || continue
    if grep -q '^Enabled:' "$f"; then sed -i 's/^Enabled:.*/Enabled: no/' "$f"; else echo 'Enabled: no' >> "$f"; fi; done
  if ! grep -rqs 'pve-no-subscription' /etc/apt/sources.list "$d"; then
    if [ "$PVEMAJ" -ge 9 ]; then printf 'Types: deb\nURIs: http://download.proxmox.com/debian/pve\nSuites: %s\nComponents: pve-no-subscription\nSigned-By: /usr/share/keyrings/proxmox-archive-keyring.gpg\n' "$cn" > "$d/proxmox.sources"
    else echo "deb http://download.proxmox.com/debian/pve $cn pve-no-subscription" > "$d/pve-no-subscription.list"; fi
  fi
  ok "enterprise repo disabled, pve-no-subscription enabled"
}


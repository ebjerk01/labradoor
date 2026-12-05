#!/usr/bin/env bash
# DEV TEST: runs install-agent.sh against a fake Proxmox host (stub qm/pvesh/pvesm/ip/ssh ...) in a temp dir.
# Checks the orchestration: detection, reuse, conflicts, which scripts run with which settings. Touches nothing real.
#   bash tools/dev/test-installer.sh            all scenarios      bash tools/dev/test-installer.sh reuse   one
# Add a scenario here whenever an installation problem is found and fixed. The scenarios for each command, each
# wizard choice and each extra are in test-installer-commands.sh (sourced at the end).
set -uo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
ONLY="${1:-}"; PASS=0; FAILN=0

mkstubs() {   # $1 = scenario dir; fixtures in $1/fix
  local B="$1/bin"; mkdir -p "$B" "$1/tools"
  cat > "$B/id" <<'EOF'
#!/bin/bash
[ "$1" = -u ] && { echo 0; exit; }; [ "$1" = -un ] && { echo root; exit; }; exec /usr/bin/id "$@"
EOF
  cat > "$B/pveversion" <<'EOF'
#!/bin/bash
echo "pve-manager/9.2.2/0123456789abcdef (running kernel: 6.14.0-1-pve)"
EOF
  cat > "$B/hostname" <<'EOF'
#!/bin/bash
case "${1:-}" in -f) echo pve.lan;; *) echo pve;; esac
EOF
  cat > "$B/ip" <<'EOF'
#!/bin/bash
case "$*" in
  "-4 route show default") echo "default via 10.20.30.1 dev vmbr0 proto kernel onlink";;
  "-o link show type bridge") echo "5: vmbr0: <BROADCAST,MULTICAST,UP> mtu 1500";;
  "link show vmbr0") echo "5: vmbr0: <UP>";;
  "-4 -o addr show dev vmbr0") echo "5: vmbr0    inet 10.20.30.16/24 brd 10.20.30.255 scope global vmbr0";;
  neigh*) ;;
  *) exit 1;;
esac
EOF
  cat > "$B/pvesm" <<'EOF'
#!/bin/bash
echo "Name Type Status Total Used Available %"
case "$*" in
  "status -content images") if [ -f "$FIX/only-local" ]; then echo "local dir active 100000000 10000000 90000000 10%"; else echo "local-lvm lvmthin active 400000000 100000000 300000000 25%"; fi;;
  "status -content backup") echo "local dir active 100000000 10000000 90000000 10%";;
  status) echo "local dir active 100000000 10000000 90000000 10%"; echo "local-lvm lvmthin active 400000000 100000000 300000000 25%";;
esac
EOF
  cat > "$B/pvesh" <<'EOF'
#!/bin/bash
F="$FIX"; case "$*" in
  "get /cluster/resources --type vm --output-format json") cat "$F/resources.json";;
  "get /cluster/nextid") echo 100;;
  "get /cluster/backup --output-format json") cat "$F/backup.json" 2>/dev/null || echo "[]";;
  "get /access/users/labagent@pve/token/lab") [ -f "$F/pve-token-exists" ];;
  create\ /cluster/backup*|set\ /cluster/backup/*) echo "pvesh $*" >> "$CALLS";;
  *) exit 1;;
esac
EOF
  cat > "$B/qm" <<'EOF'
#!/bin/bash
F="$FIX"; echo "qm $*" >> "$CALLS"
case "$1" in
  status) [ -f "$F/qm-$2.conf" ] || exit 2; echo "status: $(cat "$F/qm-$2.status" 2>/dev/null || echo running)";;
  config) [ -f "$F/qm-$2.conf" ] || exit 2; cat "$F/qm-$2.conf";;
  start) ;;
  guest) case "$2" in cmd) cat "$F/guest-$3.json" 2>/dev/null || exit 1;;
                      exec) touch "$F/key-added"; echo '{"exitcode" : 0, "exited" : 1}';; esac;;
esac
EOF
  cat > "$B/pct" <<'EOF'
#!/bin/bash
echo "pct $* (umask $(umask))" >> "$CALLS"
case "$1" in
  list) echo "VMID Status Lock Name"; [ ! -f "$FIX/labradoor-ct" ] || echo "100 running labradoor";;
  config) [ "$2" = 100 ] && [ -f "$FIX/labradoor-ct" ] && echo "tags: labradoor";;
  exec) case "$*" in
    *"ip -4 -o addr"*) echo "10.20.30.$2";;
    *"lab-admin modules"*) [ ! -f "$FIX/labradoor-module" ] || echo "agent          AI agent                   1 routes  -   v2 NEEDS SETUP: url";;
    *"lab-admin keygen agent"*) touch "$FIX/ct-key"; printf '%064d\n' 7;;
    *"test -s /etc/lab/keys/agent.key"*) [ -f "$FIX/ct-key" ];;
    *"runuser -u lab -- test -r"*) [ ! -f "$FIX/key-unreadable" ];;
    *"cat /etc/lab/keys/agent.key"*) printf '%064d\n' 7;;
    *"python3 -I -"*) cat > /dev/null; echo "${STATUS_CODE:-200}";;
    *"lab-admin config agent url="*) : ;;
    *"lab-admin config agent"*) echo "url                  url     required (default None)";;
    *sha256sum*) echo "ct-hash -";;
    *"curl -s"*) printf 401;;
    *) cat > /dev/null 2>&1 < /dev/null;; esac;;
esac
EOF
  cat > "$B/ping" <<'EOF'
#!/bin/bash
for a; do :; done; grep -qx "$a" "$FIX/ping-used" 2>/dev/null
EOF
  cat > "$B/openssl" <<'EOF'
#!/bin/bash
echo "X509v3 Subject Alternative Name: "; echo "    IP Address:127.0.0.1, IP Address:10.20.30.16, DNS:pve, DNS:pve.lan, DNS:localhost"
EOF
  cat > "$B/shred" <<'EOF'
#!/bin/bash
[ "$1" = -u ] && shift; rm -f "$@"
EOF
  # ssh: logs user@host + remote command; stdin is consumed (and recorded for the token push)
  cat > "$B/ssh" <<'EOF'
#!/bin/bash
args=("$@"); n=${#args[@]}; cmd="${args[$((n-1))]}"; dest="${args[$((n-2))]}"
echo "ssh $dest :: ${cmd#*DISABLE_AUTOUPDATER=1; }" >> "$CALLS"
case "$cmd" in
  *"; true") [ ! -f "$FIX/need-key" ] || [ -f "$FIX/key-added" ];;
  *"--token </dev/null"*) cat > /dev/null; [ -f "$FIX/token-ok" ] || [ -f "$FIX/pushed-token" ];;
  *"cat ~/.ssh/labagent_ed25519.pub"*) echo "ssh-ed25519 AAAAtest labagent@vm";;
  *"cat > ~/.config/labagent/guests"*) cat > "$FIX/guests-file";;
  *"BEGIN labagent guests"*) cat > "$FIX/ssh-guests";;
  *product_uuid*) cat "$FIX/vm-uuid";;
  *"cat > ~/.config/labagent/token"*) cat > "$FIX/pushed-token";;
  *"vm-apikey.sh claude set"*) cat > "$FIX/apikey-claude"; rm -f "$FIX/claude-fails";;
  *"vm-apikey.sh codex set"*) cat > "$FIX/apikey-codex"; rm -f "$FIX/codex-fails";;
  *"cat > ~/.config/labagent/labradoor.key"*) cat > "$FIX/module-key";;
  *"cat > ~/.config/labagent/agent.conf"*) cat > "$FIX/agent.conf";;
  *"--claude </dev/null"*) cat > /dev/null; if [ -f "$FIX/claude-fails" ]; then echo "  FAIL  Claude not logged in (stub)"; exit 1; fi;;
  *"--codex </dev/null"*) cat > /dev/null; if [ -f "$FIX/codex-fails" ]; then echo "  FAIL  Codex not logged in with ChatGPT (stub)"; exit 1; fi;;
  *"--all </dev/null"*) cat > /dev/null; if [ -f "$FIX/check-fails" ]; then echo "  ok    Proxmox API"; echo "  FAIL  guard hook: stub failure"; exit 1; fi; echo "  ok    everything (stub)";;
  *sha256sum*) echo "vm-hash -";;
  *"cat >"*|*"tar -xzf"*) cat > /dev/null;;
  *"claude --version"*) echo "2.1.326 (Claude Code)";;
  *"codex --version"*) echo "codex-cli 0.164.0";;
  *) exit 0;;
esac
EOF
  chmod +x "$B"/*
  # fake tool scripts: record what the installer asked for
  for s in pve-agent-setup.sh pve-make-template.sh pve-create-agent-vm.sh; do
    cat > "$1/tools/$s" <<EOF
#!/bin/bash
echo "$s VMID=\${VMID:-} REBUILD=\${REBUILD:-} ROTATE=\${ROTATE:-} TOKEN_ONLY=\${TOKEN_ONLY:-} ACCESS=\${ACCESS:-} IPCFG=\${IPCFG:-} CIUSER=\${CIUSER:-} STORAGE=\${STORAGE:-} BRIDGE=\${BRIDGE:-} SNIP=\${SNIP:-}" >> "\$CALLS"
case "$s" in
  pve-agent-setup.sh) { [ -f "\$FIX/pve-token-exists" ] && [ "\${ROTATE:-0}" != 1 ]; } || echo "labagent@pve!lab=secret" > "\$LABAGENT_TOKEN_OUT";;
  pve-create-agent-vm.sh) printf 'name: x\nciuser: %s\nsmbios1: uuid=%s\n' "\$CIUSER" "\$(cat \$FIX/vm-uuid)" > "\$FIX/qm-\$VMID.conf"
                          cp "\$FIX/guest-new.json" "\$FIX/guest-\$VMID.json";;
esac
EOF
  done
  chmod +x "$1/tools"/*
  mkdir -p "$1/etc/nodes/pve/qemu-server" "$1/etc/nodes/pve/lxc" "$1/etc/local"
  echo "-----BEGIN CERTIFICATE-----" > "$1/etc/pve-root-ca.pem"; touch "$1/etc/local/pve-ssl.pem"
}

res() { local out="[" first=1 l; for l in "$@"; do [ $first = 1 ] || out="$out,"; out="$out$l"; first=0; done; echo "$out]"; }
EXISTING=(
  '{"vmid":101,"type":"qemu","name":"desktop","node":"pve","status":"running"}'
  '{"vmid":167,"type":"lxc","name":"media","node":"pve","status":"running"}'
  '{"vmid":168,"type":"lxc","name":"downloads","node":"pve","status":"running"}'
)
guestjson() { echo "[{\"name\":\"lo\",\"ip-addresses\":[{\"ip-address-type\":\"ipv4\",\"ip-address\":\"127.0.0.1\"}]},{\"name\":\"eth0\",\"ip-addresses\":[{\"ip-address-type\":\"ipv4\",\"ip-address\":\"$1\"}]}]"; }

run() {   # run NAME EXPECT_EXIT [ENV...]: runs the installer in scenario dir $D
  local name="$1" want="$2" m="" a; shift 2
  for a; do [[ "$a" == MODE_ARG=* ]] && m="${a#MODE_ARG=}"; done
  ( cd "$D" && env PATH="$D/bin:$PATH" FIX="$D/fix" CALLS="$D/calls" TOOLS_DIR="$D/tools" PVE_ETC="$D/etc" \
      LABAGENT_STATE="$D/state" LABAGENT_TOKEN_OUT="$D/fix/new-token" LAB_BIN_DIR="$D" YES=1 "$@" \
      bash "$REPO/install-agent.sh" $m -y </dev/null > "$D/out" 2>&1 ); GOT=$?
  [ "$GOT" = "$want" ] || { echo "    exit $GOT, wanted $want"; tail -15 "$D/out" | sed 's/^/    | /'; return 1; }
}
runi() {   # runi NAME EXPECT_EXIT ANSWERS [ENV...]: like run, but with a "terminal": the wizard reads ANSWERS (one per line)
  local name="$1" want="$2" m="" a; printf '%b' "$3" > "$D/answers"; shift 3
  for a; do [[ "$a" == MODE_ARG=* ]] && m="${a#MODE_ARG=}"; done
  ( cd "$D" && env PATH="$D/bin:$PATH" FIX="$D/fix" CALLS="$D/calls" TOOLS_DIR="$D/tools" PVE_ETC="$D/etc" \
      LABAGENT_STATE="$D/state" LABAGENT_TOKEN_OUT="$D/fix/new-token" LAB_BIN_DIR="$D" LABAGENT_TTY="$D/answers" LABAGENT_REEXEC=1 "$@" \
      bash "$REPO/install-agent.sh" $m </dev/null > "$D/out" 2>&1 ); GOT=$?
  [ "$GOT" = "$want" ] || { echo "    exit $GOT, wanted $want"; tail -15 "$D/out" | sed 's/^/    | /'; return 1; }
}
has()  { grep -qF -- "$2" "$D/$1" || { echo "    missing in $1: $2"; return 1; }; }
hasnt(){ ! grep -qF -- "$2" "$D/$1" || { echo "    unexpected in $1: $2"; return 1; }; }
scenario() { local name="$1"; shift
  [ -z "$ONLY" ] || [ "$ONLY" = "$name" ] || return 0
  D="$(mktemp -d "${TMPDIR:-/tmp}/labagent-test.XXXXXX")"; mkstubs "$D"; mkdir -p "$D/fix"; : > "$D/calls"
  if "$@"; then echo "PASS $name"; PASS=$((PASS+1)); else echo "FAIL $name (dir $D)"; FAILN=$((FAILN+1)); return; fi
  [ -n "${KEEP:-}" ] || rm -rf "$D"
}

# ---- existing install: VM 200 + old template 9000 + working token -> reuse everything, rebuild template only
t_reuse() {
  res "${EXISTING[@]}" '{"vmid":200,"type":"qemu","name":"labradoor-agent","tags":"labradoor","node":"pve","status":"running"}' \
      '{"vmid":9000,"type":"qemu","name":"debian13-template","template":1,"pool":"agent","node":"pve"}' > "$D/fix/resources.json"
  printf 'name: labradoor-agent\nciuser: alice\nsmbios1: uuid=AAAA-1111\n' > "$D/fix/qm-200.conf"
  printf 'name: debian13-template\ntemplate: 1\n' > "$D/fix/qm-9000.conf"
  guestjson 10.20.30.203 > "$D/fix/guest-200.json"; echo aaaa-1111 > "$D/fix/vm-uuid"; touch "$D/fix/token-ok" "$D/fix/pve-token-exists" "$D/fix/need-key"
  run reuse 0 || return 1
  has calls "pve-make-template.sh VMID=9000 REBUILD=1" && hasnt calls "pve-create-agent-vm.sh" \
    && has calls "ssh alice@10.20.30.203" && hasnt calls "ROTATE=1" && has state/install.conf "AGENT_VMID=200" \
    && has state/install.conf "AGENT_USER=alice" && has out "existing token on the VM works (kept)" \
    && has calls "qm guest exec 200" && hasnt calls "qm start" && has lab "alice@10.20.30.203" \
    && has calls "--comment labradoor-agent: agent VM 200 --vmid 200" && has calls "--comment labradoor-agent: pool agent --pool agent" \
    && has calls "keep-last=3"
}

# ---- fresh host, static IP: template 9000 built, VM at nextid, token pushed and host copy removed
t_fresh() {
  res "${EXISTING[@]}" > "$D/fix/resources.json"; guestjson 10.20.30.50 > "$D/fix/guest-new.json"; echo bbbb-2222 > "$D/fix/vm-uuid"
  run fresh 0 AGENT_IP=10.20.30.50 || return 1
  has calls "pve-make-template.sh VMID=9000 REBUILD= " \
    && has calls "pve-create-agent-vm.sh VMID=100 REBUILD= ROTATE= TOKEN_ONLY= ACCESS= IPCFG=ip=10.20.30.50/24,gw=10.20.30.1 CIUSER=agent STORAGE=local-lvm BRIDGE=vmbr0 SNIP=local" \
    && has fix/pushed-token "labagent@pve!lab=secret" && [ ! -e "$D/fix/new-token" ] && hasnt state/install.log "=secret"
}

# ---- static IP already configured on CT 167: abort before creating anything
t_ipconflict() {
  res "${EXISTING[@]}" > "$D/fix/resources.json"; echo "net0: name=eth0,bridge=vmbr0,ip=10.20.30.167/24" > "$D/etc/nodes/pve/lxc/167.conf"
  run ipconflict 1 AGENT_IP=10.20.30.167/24 || return 1
  has out "is configured on another guest (167.conf" && hasnt calls "pve-create-agent-vm.sh"
}

# ---- static IP answering ping: abort
t_ipalive() {
  res "${EXISTING[@]}" > "$D/fix/resources.json"; echo 10.20.30.77 > "$D/fix/ping-used"
  run ipalive 1 AGENT_IP=10.20.30.77 || return 1
  has out "already answers on the network" && hasnt calls "pve-create-agent-vm.sh"
}

# ---- VMID 9000 belongs to someone else: template goes to 9001, 9000 untouched
t_tplconflict() {
  res "${EXISTING[@]}" '{"vmid":9000,"type":"qemu","name":"windows","node":"pve"}' > "$D/fix/resources.json"
  printf 'name: windows\n' > "$D/fix/qm-9000.conf"; guestjson 10.20.30.60 > "$D/fix/guest-new.json"; echo cccc > "$D/fix/vm-uuid"
  run tplconflict 0 || return 1
  has calls "pve-make-template.sh VMID=9001" && hasnt calls "pve-make-template.sh VMID=9000" && has state/install.conf "TEMPLATE_VMID=9001"
}

# ---- AGENT_VMID points at an unrelated guest: refuse
t_vmidconflict() {
  res "${EXISTING[@]}" > "$D/fix/resources.json"; printf 'name: desktop\n' > "$D/fix/qm-101.conf"
  run vmidconflict 1 AGENT_VMID=101 || return 1
  has out "not an agent VM" && hasnt calls "pve-create-agent-vm.sh" && hasnt calls "qm start"
}

# ---- the IP answers SSH but it is another machine (UUID differs): stop before copying anything
t_wrongmachine() {
  res "${EXISTING[@]}" '{"vmid":200,"type":"qemu","name":"labradoor-agent","node":"pve","status":"running"}' \
      '{"vmid":9000,"type":"qemu","name":"debian13-template","template":1,"pool":"agent","node":"pve"}' > "$D/fix/resources.json"
  printf 'name: labradoor-agent\nciuser: alice\nsmbios1: uuid=AAAA-1111\n' > "$D/fix/qm-200.conf"
  printf 'name: debian13-template\ntemplate: 1\ncicustom: vendor=local:snippets/agent-vendor.yaml\n' > "$D/fix/qm-9000.conf"
  guestjson 10.20.30.203 > "$D/fix/guest-200.json"; echo ffff-9999 > "$D/fix/vm-uuid"
  run wrongmachine 1 || return 1
  has out "is not VM 200" && hasnt calls "tar -xzf" && has out "template 9000 exists (reused)"
}

# ---- no working token on the VM and no secret on the host: rotate (YES=1 accepts), push, verify
t_rotate() {
  res "${EXISTING[@]}" '{"vmid":200,"type":"qemu","name":"labradoor-agent","node":"pve","status":"running"}' \
      '{"vmid":9000,"type":"qemu","name":"debian13-template","template":1,"pool":"agent","node":"pve"}' > "$D/fix/resources.json"
  printf 'name: labradoor-agent\nciuser: alice\nsmbios1: uuid=AAAA-1111\n' > "$D/fix/qm-200.conf"
  printf 'name: debian13-template\ntemplate: 1\ncicustom: vendor=local:snippets/agent-vendor.yaml\n' > "$D/fix/qm-9000.conf"
  guestjson 10.20.30.203 > "$D/fix/guest-200.json"; echo aaaa-1111 > "$D/fix/vm-uuid"
  touch "$D/fix/pve-token-exists"   # token exists in Proxmox, but the VM has no working copy
  run rotate 0 || return 1
  has calls "ROTATE=1" && has fix/pushed-token "labagent@pve!lab=secret" && [ ! -e "$D/fix/new-token" ]
}

# ---- saved AGENT_VMID now belongs to another VM (agent VM deleted, id reused): refuse, touch nothing
t_staleid() {
  res "${EXISTING[@]}" '{"vmid":250,"type":"qemu","name":"gaming","node":"pve","status":"stopped"}' \
      '{"vmid":9000,"type":"qemu","name":"debian13-template","template":1,"pool":"agent","node":"pve"}' > "$D/fix/resources.json"
  printf 'name: gaming\n' > "$D/fix/qm-250.conf"
  printf 'name: debian13-template\ntemplate: 1\ncicustom: vendor=local:snippets/agent-vendor.yaml\n' > "$D/fix/qm-9000.conf"
  mkdir -p "$D/state"; echo "AGENT_VMID=250" > "$D/state/install.conf"
  run staleid 1 || return 1
  has out "not an agent VM" && hasnt calls "qm start" && hasnt calls "qm guest exec"
}

# ---- check mode: stopped VM is reported, not started; no key injection
t_checkmode() {
  res "${EXISTING[@]}" '{"vmid":200,"type":"qemu","name":"labradoor-agent","node":"pve","status":"stopped"}' > "$D/fix/resources.json"
  printf 'name: labradoor-agent\nciuser: alice\nsmbios1: uuid=AAAA-1111\n' > "$D/fix/qm-200.conf"
  echo stopped > "$D/fix/qm-200.status"
  run checkmode 1 MODE_ARG=check || return 1
  has out "is not running (check mode changes nothing)" && hasnt calls "qm start" && hasnt calls "pve-agent-setup.sh"
}

# ---- run in the agent VM (no pveversion, not root): clear message naming the Proxmox host, nothing written
t_onvm() {
  rm -f "$D/bin/pveversion"; printf '#!/bin/bash\n[ "$1" = -u ] && { echo 1000; exit; }; exec /usr/bin/id "$@"\n' > "$D/bin/id"
  mkdir -p "$D/home/.config/labagent"; echo "PVE_URL=https://10.20.30.16:8006" > "$D/home/.config/labagent/env"
  run onvm 1 HOME="$D/home" || return 1
  has out "runs on the Proxmox VE host" && has out "It looks like the agent VM" && has out "ssh root@10.20.30.16" \
    && [ ! -d "$D/state" ]
}

# ---- --allow=167: key + sshd set up in CT 167 via pct exec, guest list and ssh config written on the VM; 168 untouched
reuse_fixture() {
  res "${EXISTING[@]}" '{"vmid":200,"type":"qemu","name":"labradoor-agent","node":"pve","status":"running"}'       '{"vmid":9000,"type":"qemu","name":"debian13-template","template":1,"pool":"agent","node":"pve"}'       '{"vmid":100,"type":"lxc","name":"labradoor","tags":"labradoor","node":"pve","status":"running"}' > "$D/fix/resources.json"
  printf 'name: labradoor-agent
ciuser: alice
smbios1: uuid=AAAA-1111
' > "$D/fix/qm-200.conf"
  printf 'name: debian13-template
template: 1
cicustom: vendor=local:snippets/agent-vendor.yaml
' > "$D/fix/qm-9000.conf"
  guestjson 10.20.30.203 > "$D/fix/guest-200.json"; echo aaaa-1111 > "$D/fix/vm-uuid"; touch "$D/fix/token-ok" "$D/fix/pve-token-exists"
}
t_allow() {
  reuse_fixture
  run allow 0 ALLOW_GUESTS=167 || return 1
  has calls "pct exec 167 -- env K=ssh-ed25519 AAAAtest labagent@vm sh -c" && hasnt calls "pct exec 168"     && has fix/guests-file "167 media 10.20.30.167 root" && has fix/ssh-guests "167 media 10.20.30.167 root"     && has state/install.conf "ALLOW_GUESTS=167" && has calls "--comment labradoor-agent: Labradoor CT 100 --vmid 100"
}
# ---- narrowing the list revokes the dropped guest; the agent VM itself is never opened
t_revoke() {
  reuse_fixture; mkdir -p "$D/state"; echo "ALLOW_GUESTS=167,168" > "$D/state/install.conf"
  run revoke 0 ALLOW_GUESTS=167,200 || return 1
  has calls "pct exec 168 -- env K= sh -c [ -f /root/.ssh/authorized_keys ] && sed" && has out "guest 200 is the agent VM"     && has state/install.conf "ALLOW_GUESTS=167" && hasnt state/install.conf "ALLOW_GUESTS=167,200"
}

# ---- static range for guests: accepted and written to the VM env
t_guestips() {
  reuse_fixture
  run guestips 0 GUEST_IPS=10.20.30.200-10.20.30.249 || return 1
  has state/install.conf "GUEST_IPS=10.20.30.200-10.20.30.249"
}
t_guestips_bad() {
  reuse_fixture
  run guestips_bad 1 GUEST_IPS=10.20.30.200-10.20.31.9 || return 1
  has out "is not a range like"
}
# ---- a host whose only storage is the directory storage "local" (Proxmox installed on plain Debian): it is used
t_onlylocal() {
  reuse_fixture; touch "$D/fix/only-local"
  run onlylocal 0 || return 1
  has state/install.conf "STORAGE=local" && has out "storage local ("
}
scenario onlylocal t_onlylocal
scenario guestips t_guestips
scenario guestips_bad t_guestips_bad
# ---- backup jobs already there (by comment): not created twice
t_backupexists() {
  reuse_fixture
  echo '[{"comment":"labradoor-agent: agent VM 200","id":"backup-a","prune-backups":"keep-last=7"},{"comment":"labradoor-agent: pool agent","id":"backup-b","prune-backups":"keep-last=3"},{"comment":"mine","id":"x"}]' > "$D/fix/backup.json"
  run backupexists 0 || return 1
  hasnt calls "create /cluster/backup --schedule 02:30 --storage local --mode snapshot --compress zstd --prune-backups keep-last=3 --enabled 1 --comment labradoor-agent: agent" \
    && has calls "set /cluster/backup/backup-a --prune-backups keep-last=3" && hasnt calls "set /cluster/backup/backup-b" \
    && has out "nightly backup exists: labradoor-agent: pool agent"
}
scenario backupexists t_backupexists
scenario allow t_allow
scenario revoke t_revoke
scenario onvm t_onvm
scenario staleid t_staleid
scenario checkmode t_checkmode
scenario reuse t_reuse
# ---- quick: only scripts + lab, no permissions/template/CLI work
t_quick() {
  reuse_fixture
  run quick 0 MODE_ARG=quick LABAGENT_REEXEC=1 || return 1   # no git pull in tests
  has out "scripts and lab updated on VM 200" && has out "[5/5]" && hasnt out "[6/" && hasnt calls "pve-agent-setup.sh" && hasnt calls "pve-make-template.sh"     && hasnt calls "vm-install-clis.sh" && has calls "setup.sh" && has calls "loginctl enable-linger alice" && has lab "alice@10.20.30.203"     && has lab "1000l" && has lab "stty sane"     && hasnt calls "/cluster/backup"
}
scenario quick t_quick
scenario fresh t_fresh
scenario ipconflict t_ipconflict
scenario ipalive t_ipalive
scenario tplconflict t_tplconflict
scenario vmidconflict t_vmidconflict
scenario wrongmachine t_wrongmachine
scenario rotate t_rotate
. "$REPO/tools/dev/test-installer-commands.sh"
echo "$PASS passed, $FAILN failed"
[ "$FAILN" = 0 ]

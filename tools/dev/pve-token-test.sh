#!/usr/bin/env bash
# DEV TEST (creates and deletes test guests). Run in the agent VM, or: install-agent.sh --full-test.
# Proves what the labagent token can and cannot do. After install-agent.sh no variables are needed:
#   OTHER_VMID=101 bash pve-token-test.sh      (else PVE_URL=https://<name in cert>:8006 NODE=<node> ...)
# Files: TOKEN_FILE (~/.config/labagent/token), PVE_CACERT (~/.config/labagent/pve-root-ca.pem, copied from the
# host's /etc/pve/pve-root-ca.pem; INSECURE=1 skips TLS checks, test only).
# Optional: STORAGE (local-lvm), TSTORAGE (local), BRIDGE (vmbr0), TEMPLATE (9000), VMID_MIN/VMID_MAX (300/399),
# LXC=0 to skip the container test. OTHER_VMID: an existing guest outside the pool; only its rights are READ.
# Creates test guests phase0-vm (clone of TEMPLATE) and phase0-ct in pool `agent`, then deletes them.
set -uo pipefail
CFG="$HOME/.config/labagent"
[ -r "$CFG/env" ] && . "$CFG/env"   # written by install-agent.sh: PVE_URL, PVE_NODE, TEMPLATE_VMID, STORAGE, BRIDGE
NODE="${NODE:-${PVE_NODE:-}}"; TEMPLATE="${TEMPLATE:-${TEMPLATE_VMID:-}}"
PVE_URL="${PVE_URL:?}"; NODE="${NODE:?}"
TOKEN_FILE="${TOKEN_FILE:-$CFG/token}"; PVE_CACERT="${PVE_CACERT:-$CFG/pve-root-ca.pem}"
STORAGE="${STORAGE:-local-lvm}"; TSTORAGE="${TSTORAGE:-local}"; BRIDGE="${BRIDGE:-vmbr0}"
TEMPLATE="${TEMPLATE:-9000}"; VMID_MIN="${VMID_MIN:-300}"; VMID_MAX="${VMID_MAX:-399}"; LXC="${LXC:-1}"
HERE="$(cd "$(dirname "$0")" && pwd)"; OUT="$HERE/results/pve-$(date +%Y%m%d-%H%M%S)"; mkdir -p "$OUT"; SUM="$OUT/summary.txt"
note() { echo "$*" | tee -a "$SUM"; }
[ -r "$TOKEN_FILE" ] || { echo "no token file $TOKEN_FILE"; exit 1; }
AUTH="Authorization: PVEAPIToken=$(head -1 "$TOKEN_FILE")"

if [ "${INSECURE:-0}" = 1 ]; then TLS=(-k); note "WARNING: INSECURE=1, TLS not verified"
elif [ -r "$PVE_CACERT" ]; then TLS=(--cacert "$PVE_CACERT")
else echo "no CA file $PVE_CACERT. On the PVE host: cat /etc/pve/pve-root-ca.pem  -> save it there (it is public)."; exit 1; fi

# api METHOD PATH [curl data args...] -> prints "HTTP <code> <body>"
api() { local m="$1" p="$2"; shift 2
  curl -sS "${TLS[@]}" -X "$m" -H "$AUTH" -w '\n%{http_code}' "$@" "$PVE_URL/api2/json$p" 2>&1 \
    | { body="$(cat)"; code="${body##*$'\n'}"; echo "HTTP $code ${body%$'\n'*}"; }; }
code() { echo "$1" | awk '{print $2}'; }
data() { echo "$1" | cut -d' ' -f3- | jq -r "$2" 2>/dev/null; }
err() { data "$1" '.errors // .message // empty' | tr '\n' ' ' | head -c 300; }
wait_task() { local upid="$1" r; for _ in $(seq 1 150); do
    r="$(api GET "/nodes/$NODE/tasks/$(jq -rn --arg u "$upid" '$u|@uri')/status")"
    [ "$(data "$r" .data.status)" = stopped ] && { data "$r" .data.exitstatus; return; }; sleep 2; done; echo timeout; }
# run_task LABEL METHOD PATH [args] -> 0 only if HTTP 200 AND the task ends OK
run_task() { local label="$1" r st; shift
  r="$(api "$@")"
  if [ "$(code "$r")" != 200 ]; then note "$label: HTTP $(code "$r") $(err "$r")"; return 1; fi
  st="$(wait_task "$(data "$r" .data)")"; note "$label: task $st"; [ "$st" = OK ]; }
call() { local label="$1" r; shift; r="$(api "$@")"; note "$label: HTTP $(code "$r") $(err "$r")"; [ "$(code "$r")" = 200 ]; }

r="$(api GET /version)"
if [ "$(code "$r")" != 200 ]; then
  note "API not reachable / TLS failed: $(echo "$r" | head -c 300)"
  note "If TLS: the URL host must be one of the PVE cert's names (pve-agent-setup.sh prints them)."
  exit 1
fi
note "PVE version $(data "$r" .data.version), TLS: ${TLS[*]}"
r="$(api GET /cluster/resources?type=vm)"
note "guests visible to token: $(data "$r" '[.data[].vmid]|sort|map(tostring)|join(",")')"

if [ -n "${OTHER_VMID:-}" ]; then
  r="$(api GET "/access/permissions?path=/vms/$OTHER_VMID")"
  P="$(data "$r" '.data["/vms/'"$OTHER_VMID"'"] | keys | join(",")')"
  [ "$(code "$r")" = 200 ] && [ -n "$P" ] || { note "!! could not read rights on $OTHER_VMID: $(code "$r")"; exit 1; }
  note "rights on guest $OTHER_VMID (outside pool): $P"
  echo "$P" | grep -q 'VM.Audit' || { note "!! token cannot read guest $OTHER_VMID (PVEAuditor on / missing?)"; exit 1; }
  if echo "$P" | grep -qE 'VM\.(Allocate|PowerMgmt|Config|Snapshot|Clone|Backup|Migrate|Console|GuestAgent\.(Unrestricted|File))'; then
    note "!! token can change guest $OTHER_VMID: fix the ACLs"; exit 1; fi
  note "guest $OTHER_VMID: read-only for the token (good)"
fi

# First free id in the agent range (cluster/nextid?vmid=N answers 200 only if N is free).
free_id() { local n; for n in $(seq "$VMID_MIN" "$VMID_MAX"); do
  [ "$(code "$(api GET "/cluster/nextid?vmid=$n")")" = 200 ] && { echo "$n"; return; }; done; }

# Cleanup: only guests this script created (recorded at creation) and still named phase0-*.
CREATED=()
cleanup() {
  local entry id kind cfg name r
  for entry in "${CREATED[@]}"; do
    kind="${entry%%:*}"; id="${entry#*:}"
    cfg="$(api GET "/nodes/$NODE/$kind/$id/config")"; name="$(data "$cfg" '.data.name // .data.hostname')"
    [[ "$name" == phase0-* ]] || { note "cleanup: $id is '$name', left alone"; continue; }
    if [ "$(data "$(api GET "/nodes/$NODE/$kind/$id/status/current")" .data.status)" = running ]; then
      r="$(api POST "/nodes/$NODE/$kind/$id/status/stop")"; note "cleanup stop $kind $id: $(wait_task "$(data "$r" .data)")"
    fi
    r="$(api DELETE "/nodes/$NODE/$kind/$id?purge=1&destroy-unreferenced-disks=1")"
    note "cleanup delete $kind $id: HTTP $(code "$r") $(wait_task "$(data "$r" .data)")"
    [ "$(code "$(api GET "/nodes/$NODE/$kind/$id/status/current")")" = 200 ] && note "!! $id still exists: delete it by hand"
  done
  CREATED=()
}
trap cleanup EXIT
trap 'exit 130' INT TERM

ssh-keygen -q -t ed25519 -N '' -C phase0-test -f "$OUT/key"
SSHO=(-i "$OUT/key" -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile="$OUT/known_hosts" -o ConnectTimeout=10 -o BatchMode=yes)

# ---- refused: creating outside the pool
ID="$(free_id)"; [ -n "$ID" ] || { note "no free VMID in $VMID_MIN-$VMID_MAX"; exit 1; }
note "== VMID range $VMID_MIN-$VMID_MAX, first free: $ID"
if call "create VM WITHOUT pool (want 403)" POST "/nodes/$NODE/qemu" --data-urlencode "vmid=$ID" \
     --data-urlencode "name=phase0-nopool" --data-urlencode "memory=512"; then
  CREATED+=("qemu:$ID"); note "!! token could create outside the pool"; exit 1; fi

# ---- VM: clone the template (the default way the agent makes guests)
r="$(api GET /cluster/resources?type=vm)"
T="$(data "$r" ".data[]|select(.vmid==$TEMPLATE)|{template,pool,name}" | jq -c . 2>/dev/null)"
note "== VM template $TEMPLATE: ${T:-not visible}"
if [ -z "$T" ] || [ "$(echo "$T" | jq -r .template)" != 1 ] || [ "$(echo "$T" | jq -r .pool)" != agent ]; then
  note "!! template $TEMPLATE missing, not a template, or not in pool agent: run pve-make-template.sh"; exit 1; fi
run_task "clone $TEMPLATE -> $ID in pool" POST "/nodes/$NODE/qemu/$TEMPLATE/clone" --data-urlencode "newid=$ID" \
  --data-urlencode "name=phase0-vm" --data-urlencode "pool=agent" || { note "cannot clone: fix rights and re-run"; exit 1; }
CREATED+=("qemu:$ID")
# Tags only once the guest is in the pool: PVE checks tag rights on /vms/<id> without the pool (that was the 403).
KEYENC="$(jq -rn --arg k "$(cat "$OUT/key.pub")" '$k|@uri')"   # PVE wants sshkeys URL-encoded inside the value
call "set tags + cloud-init on $ID" PUT "/nodes/$NODE/qemu/$ID/config" --data-urlencode "tags=agent" \
  --data-urlencode "ciuser=agent" --data-urlencode "sshkeys=$KEYENC" --data-urlencode "ipconfig0=ip=dhcp" || exit 1
run_task "start VM $ID" POST "/nodes/$NODE/qemu/$ID/status/start" || exit 1
IP=""; for _ in $(seq 1 60); do   # the template's vendor data installs the guest agent on first boot
  IP="$(data "$(api GET "/nodes/$NODE/qemu/$ID/agent/network-get-interfaces")" \
    '[.data.result[]?|select(.name!="lo")|."ip-addresses"[]?|select(."ip-address-type"=="ipv4")|."ip-address"]|first // empty')"
  [ -n "$IP" ] && break; sleep 5; done
note "VM ip (guest agent via API): ${IP:-not found after 5 min}"
[ -n "$IP" ] && note "ssh into VM: $(timeout 30 ssh "${SSHO[@]}" agent@"$IP" 'uname -sr; sudo -n id -u' 2>&1 | tr '\n' ' ')"
run_task "snapshot VM" POST "/nodes/$NODE/qemu/$ID/snapshot" --data-urlencode "snapname=phase0"
cleanup

# ---- LXC (optional): nesting is the only feature a non-root user may set; keyctl is root@pam only
if [ "$LXC" = 1 ]; then
  ID="$(free_id)"
  r="$(api GET "/nodes/$NODE/storage/$TSTORAGE/content?content=vztmpl")"
  CTT="$(data "$r" '[.data[].volid|select(test("debian-13"))]|sort|last // empty')"
  note "== LXC: debian-13 CT template on $TSTORAGE: ${CTT:-NONE (host: pveam update; pveam download $TSTORAGE debian-13-standard_<ver>_amd64.tar.zst)}"
  if [ -n "$CTT" ] && [ -n "$ID" ]; then
    ct() { run_task "$1" POST "/nodes/$NODE/lxc" --data-urlencode "vmid=$ID" --data-urlencode "ostemplate=$CTT" \
      --data-urlencode "hostname=phase0-ct" --data-urlencode "unprivileged=1" --data-urlencode "pool=agent" \
      --data-urlencode "cores=1" --data-urlencode "memory=512" --data-urlencode "rootfs=$STORAGE:4" \
      --data-urlencode "net0=name=eth0,bridge=$BRIDGE,ip=dhcp" --data-urlencode "ssh-public-keys@$OUT/key.pub" "${@:2}"; }
    NEST=no
    if ct "create CT $ID with nesting=1" --data-urlencode "features=nesting=1"; then NEST=yes
    else
      [ "$(code "$(api GET "/nodes/$NODE/lxc/$ID/status/current")")" = 200 ] && { CREATED+=("lxc:$ID"); cleanup; }
      ct "create CT $ID without features" || { note "cannot create CT"; exit 1; }
    fi
    CREATED+=("lxc:$ID")
    call "set tags on CT $ID" PUT "/nodes/$NODE/lxc/$ID/config" --data-urlencode "tags=agent"
    run_task "start CT $ID" POST "/nodes/$NODE/lxc/$ID/status/start"
    IP=""; for _ in $(seq 1 30); do
      IP="$(data "$(api GET "/nodes/$NODE/lxc/$ID/interfaces")" '[.data[]?|select(.name=="eth0")|.inet // empty]|first // empty' | cut -d/ -f1)"
      [ -n "$IP" ] && break; sleep 2; done
    note "CT ip: ${IP:-not found}"
    [ -n "$IP" ] && { sleep 3; note "ssh into CT: $(timeout 30 ssh "${SSHO[@]}" root@"$IP" 'uname -sr' 2>&1 | tr '\n' ' ')"; }
    note "CT nesting=1 allowed for the token: $NEST (Docker in unprivileged LXC needs it)"
    cleanup
  fi
fi
note "done -> $OUT"

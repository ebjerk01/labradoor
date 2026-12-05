#!/usr/bin/env bash
# Proxmox host, root, after pve-agent-setup.sh (needs pool `agent`). Normally run by install-agent.sh.
# Builds the template the agent clones new VMs from: Debian 13 cloud image (SHA512-checked), cloud-init drive,
# vendor data that installs qemu-guest-agent on first boot, in pool `agent`. No user, key or tags baked in: the agent
# sets ciuser/sshkeys/ipconfig per clone, and tags after the clone (PVE checks tag rights outside the pool).
#   bash pve-make-template.sh                 (VMID 9000; VMID, STORAGE, BRIDGE, SNIP override)
#   REBUILD=1 bash pve-make-template.sh       (replaces an existing template made by this script)
set -euo pipefail
. "$(dirname "$0")/pve-lib.sh"
VMID="${VMID:-9000}"; STORAGE="${STORAGE:-local-lvm}"; BRIDGE="${BRIDGE:-vmbr0}"; SNIP="${SNIP:-local}"
NAME=debian13-template

need_pve_root
pvesh get /pools/agent >/dev/null 2>&1 || { echo "pool agent missing: run pve-agent-setup.sh first"; exit 1; }
if qm status "$VMID" >/dev/null 2>&1; then
  CONF="$(qm config "$VMID")"
  if [ "${REBUILD:-0}" = 1 ] && grep -q "^name: $NAME$" <<<"$CONF" && grep -q '^template: 1$' <<<"$CONF"; then
    echo "removing old template $VMID ($NAME)"; qm destroy "$VMID" --purge 1
  else echo "VMID $VMID already exists (REBUILD=1 replaces it only if it is $NAME and a template)"; exit 1; fi
elif vmid_in_use "$VMID"; then
  echo "VMID $VMID is used on another node"; exit 1
fi

IMG="$(fetch_debian_image)"
VENDOR="$(ensure_vendor_snippet "$SNIP")"
qm create "$VMID" --name "$NAME" --cores 2 --memory 2048 --cpu host --ostype l26 \
  --net0 "virtio,bridge=$BRIDGE" --scsihw virtio-scsi-single --agent enabled=1 \
  --serial0 socket --vga serial0 --pool agent
qm set "$VMID" --scsi0 "$STORAGE:0,import-from=$IMG,discard=on,ssd=1"
qm resize "$VMID" scsi0 8G
qm set "$VMID" --ide2 "$STORAGE:cloudinit" --boot order=scsi0 --ipconfig0 ip=dhcp --cicustom "vendor=$VENDOR"
qm template "$VMID"
echo "template $VMID ($NAME) ready in pool agent"

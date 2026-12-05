#!/usr/bin/env bash
# Proxmox host, root. Normally run by install-agent.sh (which picks a free VMID and checks the IP first).
# Creates the VM the agent (and later Labradoor) runs in: Debian 13 cloud image (SHA512-checked), cloud-init user with
# the given ssh keys and passwordless sudo, static IP or DHCP through cloud-init (no manual netplan), guest agent
# installed on first boot. Not in pool `agent`, so the agent cannot delete its own VM.
#   VMID=... SSHKEY=keys.pub [CIUSER=agent] [IPCFG="ip=dhcp" | IPCFG="ip=192.168.1.50/24,gw=192.168.1.1"]
#   [NAMESERVER NAME CORES MEMORY DISK(GB) STORAGE BRIDGE SNIP] bash pve-create-agent-vm.sh
set -euo pipefail
. "$(dirname "$0")/pve-lib.sh"
VMID="${VMID:?set VMID to a free id}"
SSHKEY="${SSHKEY:?set SSHKEY to a file of public keys}"
NAME="${NAME:-labradoor-agent}"; CIUSER="${CIUSER:-agent}"; IPCFG="${IPCFG:-ip=dhcp}"
CORES="${CORES:-2}"; MEMORY="${MEMORY:-4096}"; DISK="${DISK:-32}"
STORAGE="${STORAGE:-local-lvm}"; BRIDGE="${BRIDGE:-vmbr0}"; SNIP="${SNIP:-local}"

need_pve_root
if qm status "$VMID" >/dev/null 2>&1 || vmid_in_use "$VMID"; then
  echo "VMID $VMID already exists: not touching it"; exit 1; fi
[ -s "$SSHKEY" ] || { echo "no key in $SSHKEY"; exit 1; }

IMG="$(fetch_debian_image)"
VENDOR="$(ensure_vendor_snippet "$SNIP")"
qm create "$VMID" --name "$NAME" --cores "$CORES" --memory "$MEMORY" --cpu host --ostype l26 \
  --net0 "virtio,bridge=$BRIDGE" --scsihw virtio-scsi-single --agent enabled=1 \
  --serial0 socket --vga serial0 --onboot 1 --tags labradoor-agent
qm set "$VMID" --scsi0 "$STORAGE:0,import-from=$IMG,discard=on,ssd=1"
qm resize "$VMID" scsi0 "${DISK}G"
qm set "$VMID" --ide2 "$STORAGE:cloudinit" --boot order=scsi0 --ciuser "$CIUSER" --sshkeys "$SSHKEY" \
  --ipconfig0 "$IPCFG" ${NAMESERVER:+--nameserver "$NAMESERVER"} --cicustom "vendor=$VENDOR"
qm start "$VMID"
echo "VM $VMID ($NAME) started"

## Tools
- `pve METHOD PATH [key=value ...]`: Proxmox API as `labagent@pve` (full rights in pool `agent`, read-only elsewhere).
  `pve get /cluster/resources type=vm` · `pve get /nodes/$PVE_NODE/qemu/301/status/current` ·
  `pve post /nodes/$PVE_NODE/qemu/301/status/reboot`. Settings: `. ~/.config/labagent/env` (PVE_NODE, BRIDGE, …).
- `pve-new-vm NAME [CORES] [MEM_MB] [DISK_GB]`: new Debian 13 VM from the template in pool `agent`, VMID 300–399,
  static IP from the owner's range (`GUEST_IPS` in the env; DHCP if `dhcp`), user `agent` with passwordless sudo.
  Prints `VMID IP`. Then `ssh agent@IP` (key is set up). Never change a guest's address afterwards without asking.

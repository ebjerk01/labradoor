## How to deploy a service ("install X")
1. Read the official install docs (web). Prefer Docker Compose; pin image versions.
2. Write a short plan in chat (guest size, method, ports, data paths), then go ahead without waiting.
3. `pve-new-vm <name>` (one service per VM unless told otherwise); `ssh agent@IP`; install docker from Debian
   (`apt-get install -y docker.io docker-compose`) or the official repo; compose files in `/opt/<service>/`.
4. Generate strong passwords on the guest; save them only in `/root/README-agent.md` there.
5. Verify: containers healthy, the port answers (`curl -fsS http://IP:PORT`), logs clean.
6. Snapshot the VM (`pve post /nodes/$PVE_NODE/qemu/<id>/snapshot snapname=installed`).
7. Update `inventory.md` (VMID, name, IP, service, port, compose path, date) and report: URL, where the login is,
   how to undo. Exposure (domain, reverse proxy, internet) is a separate, owner-approved step.


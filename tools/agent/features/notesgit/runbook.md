## Notes backup
`~/lab` is committed and pushed every 10 minutes (`lab-autobackup.timer`). A pre-commit hook refuses commits that
contain the Proxmox token or a private key. If it refuses, take the secret out of the file; never skip the hook.

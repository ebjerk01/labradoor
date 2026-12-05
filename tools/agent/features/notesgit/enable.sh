#!/usr/bin/env bash
# notesgit: commit ~/lab every 10 minutes and push it to NOTES_GIT_REMOTE (agent.conf). The remote must accept the
# VM's key ~/.ssh/lab_backup_ed25519 (made here: add its .pub as a deploy key with write access). A pre-commit hook
# refuses commits that contain the Proxmox token secret or a private key. An existing hook of your own is kept.
set -euo pipefail
. "$HOME/.config/labagent/agent.conf" 2>/dev/null || true
L="$HOME/lab"; B="$HOME/.local/bin"; U="$HOME/.config/systemd/user"; mkdir -p "$B" "$U"
K="$HOME/.ssh/lab_backup_ed25519"; [ -f "$K" ] || ssh-keygen -q -t ed25519 -N '' -C "lab-backup@$(hostname)" -f "$K"
if [ -n "${NOTES_GIT_REMOTE:-}" ]; then
  git -C "$L" remote get-url origin >/dev/null 2>&1 || git -C "$L" remote add origin "$NOTES_GIT_REMOTE"
  [ "$(git -C "$L" remote get-url origin)" = "$NOTES_GIT_REMOTE" ] \
    || echo "notes backup: ~/lab already pushes to $(git -C "$L" remote get-url origin): kept"
  git -C "$L" config core.sshCommand >/dev/null || git -C "$L" config core.sshCommand "ssh -i $K -o IdentitiesOnly=yes"
fi
H="$L/.git/hooks/pre-commit"
if [ ! -e "$H" ] || grep -q 'labradoor-agent notesgit' "$H"; then
  cat > "$H" <<'HOOK'
#!/bin/sh
# labradoor-agent notesgit: refuse commits that contain the Proxmox token secret or a private key
d="$(git diff --cached -U0)"
T="$HOME/.config/labagent/token"
if [ -r "$T" ]; then s="$(cut -d= -f2- "$T")"
  [ -n "$s" ] && printf '%s' "$d" | grep -qF -- "$s" && { echo "pre-commit: the Proxmox token is in this commit: refused" >&2; exit 1; }
fi
printf '%s' "$d" | grep -q 'PRIVATE KEY-----' && { echo "pre-commit: a private key is in this commit: refused" >&2; exit 1; }
exit 0
HOOK
  chmod 755 "$H"
fi
cat > "$B/lab-autobackup" <<'S'
#!/bin/sh
# labradoor-agent notesgit: commit ~/lab and push it (run by lab-autobackup.timer)
cd "$HOME/lab" || exit 1
exec 9>.git/autobackup.lock; flock -n 9 || exit 0
git add -A
git diff --cached --quiet || git commit -q -m "auto-backup $(date -Is)" || { echo "commit refused (pre-commit): changes left staged"; exit 1; }
git remote get-url origin >/dev/null 2>&1 || exit 0
git push -q origin HEAD
S
chmod 755 "$B/lab-autobackup"
printf '[Unit]\nDescription=Commit and push ~/lab\n[Service]\nType=oneshot\nExecStart=%%h/.local/bin/lab-autobackup\n' > "$U/lab-autobackup.service"
printf '[Unit]\nDescription=Back up ~/lab every 10 minutes\n[Timer]\nOnCalendar=*:0/10\nPersistent=true\n[Install]\nWantedBy=timers.target\n' > "$U/lab-autobackup.timer"
if systemctl --user daemon-reload 2>/dev/null; then systemctl --user enable --now lab-autobackup.timer >/dev/null 2>&1; fi
if [ -z "${NOTES_GIT_REMOTE:-}" ]; then echo "notes backup: local commits only (no NOTES_GIT_REMOTE set)"
else echo "notes backup to $NOTES_GIT_REMOTE every 10 min. Deploy key to add there (write access): $(cat "$K.pub")"; fi

#!/usr/bin/env bash
# notesgit off: remove our timer and script. A lab-autobackup made by someone else is left alone; the repo is kept.
B="$HOME/.local/bin/lab-autobackup"; U="$HOME/.config/systemd/user/lab-autobackup"
grep -qs 'labradoor-agent notesgit' "$B" || exit 0
systemctl --user disable --now lab-autobackup.timer >/dev/null 2>&1 || true
rm -f "$U.timer" "$U.service" "$B"; systemctl --user daemon-reload 2>/dev/null || true
echo "notes backup timer removed (~/lab and its remote are kept)"

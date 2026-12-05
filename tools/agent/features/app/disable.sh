#!/usr/bin/env bash
# app off: stop and remove the lab-app user service (nothing to do if it was never installed)
U="$HOME/.config/systemd/user/lab-app.service"
[ -f "$U" ] || exit 0
systemctl --user disable --now lab-app.service >/dev/null 2>&1 || true
rm -f "$U"; systemctl --user daemon-reload 2>/dev/null || true
echo "Claude app access removed"

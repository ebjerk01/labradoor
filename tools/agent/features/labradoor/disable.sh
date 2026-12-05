#!/usr/bin/env bash
# labradoor off: stop and remove the status service and forget the module key (nothing to do if it never ran)
U="$HOME/.config/systemd/user/lab-status.service"
rm -f "$HOME/.config/labagent/labradoor.key" "$HOME/.config/labagent/labradoor.from"
[ -f "$U" ] || exit 0
systemctl --user disable --now lab-status.service >/dev/null 2>&1 || true
rm -f "$U"; systemctl --user daemon-reload 2>/dev/null || true
echo "Labradoor status service removed"

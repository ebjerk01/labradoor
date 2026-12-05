#!/usr/bin/env bash
# labradoor: the read-only status page for Labradoor's module `agent` (status.py, user service lab-status, port 8377).
# It only runs once the installer has linked a Labradoor container (step "Labradoor module": module key in
# ~/.config/labagent/labradoor.key, the gateway's address in labradoor.from). Without one, nothing is started.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
U="$HOME/.config/systemd/user"; K="$HOME/.config/labagent/labradoor.key"
if [ ! -s "$K" ]; then echo "Labradoor status: no Labradoor linked yet (nothing started)"; exit 0; fi
mkdir -p "$U"
NEWUNIT="[Unit]
Description=Agent status for the Labradoor module (read-only, signed requests only)
After=network-online.target

[Service]
ExecStart=/usr/bin/python3 $HERE/status.py --port ${LAB_STATUS_PORT:-8377}
Restart=always
RestartSec=10
NoNewPrivileges=yes

[Install]
WantedBy=default.target"
if command -v systemctl >/dev/null && systemctl --user show-environment >/dev/null 2>&1; then
  [ "$(cat "$U/lab-status.service" 2>/dev/null)" = "$NEWUNIT" ] || { printf '%s\n' "$NEWUNIT" > "$U/lab-status.service"; systemctl --user daemon-reload; }
  systemctl --user enable lab-status.service >/dev/null 2>&1
  systemctl --user restart lab-status.service && echo "Labradoor status service running (port ${LAB_STATUS_PORT:-8377})"
else
  echo "no systemd user session: Labradoor status service not started"
fi

#!/usr/bin/env bash
# uplink: every minute ping 1.1.1.1 / 9.9.9.9; each outage of 2 min or more becomes a row in notes/network-events.md
set -euo pipefail
B="$HOME/.local/bin"; U="$HOME/.config/systemd/user"; N="$HOME/lab/notes/network-events.md"
mkdir -p "$B" "$U" "$(dirname "$N")"
[ -f "$N" ] || printf '# Network events\n\nInternet outages seen from the agent VM (UTC), written by uplink-monitor.\n\n| down | up | length |\n|---|---|---|\n' > "$N"
cat > "$B/uplink-monitor" <<'S'
#!/bin/sh
# labradoor-agent uplink: run every minute by uplink-monitor.timer
S=$HOME/.local/state/uplink-down; N=$HOME/lab/notes/network-events.md; mkdir -p "$(dirname "$S")"
up() { ping -c2 -W3 1.1.1.1 >/dev/null 2>&1 || ping -c2 -W3 9.9.9.9 >/dev/null 2>&1; }
now=$(date +%s)
if up; then
  [ -f "$S" ] || exit 0
  start=$(cat "$S"); rm -f "$S"; min=$(( (now - start) / 60 ))
  [ $min -lt 2 ] && exit 0
  echo "| $(date -u -d @$start '+%F %H:%M') | $(date -u -d @$now '+%F %H:%M') | $min min |" >>"$N"
  logger -t uplink-monitor "outage ${min} min recorded"
else
  [ -f "$S" ] || echo $now >"$S"
fi
S
chmod 755 "$B/uplink-monitor"
printf '[Unit]\nDescription=Record internet outages\n[Service]\nType=oneshot\nExecStart=%%h/.local/bin/uplink-monitor\n' > "$U/uplink-monitor.service"
printf '[Unit]\nDescription=Check internet every minute\n[Timer]\nOnBootSec=1min\nOnUnitActiveSec=1min\n[Install]\nWantedBy=timers.target\n' > "$U/uplink-monitor.timer"
if systemctl --user daemon-reload 2>/dev/null; then systemctl --user enable --now uplink-monitor.timer >/dev/null 2>&1; fi
echo "uplink monitor on (notes/network-events.md)"

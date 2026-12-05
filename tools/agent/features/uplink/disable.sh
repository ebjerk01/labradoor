#!/usr/bin/env bash
# uplink off: remove our timer and script (one made by someone else is left alone); the notes file is kept
B="$HOME/.local/bin/uplink-monitor"; U="$HOME/.config/systemd/user/uplink-monitor"
grep -qs 'labradoor-agent uplink' "$B" || exit 0
systemctl --user disable --now uplink-monitor.timer >/dev/null 2>&1 || true
rm -f "$U.timer" "$U.service" "$B"; systemctl --user daemon-reload 2>/dev/null || true
echo "uplink monitor removed (notes/network-events.md kept)"

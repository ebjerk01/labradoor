#!/usr/bin/env bash
# app: chats from the Claude app (desktop/phone). Claude Code Remote Control in ~/lab as the user service lab-app,
# inside its own tmux server (claude wants a terminal; the first start asks two questions: `lab --app` shows them).
# Needs lingering (install-agent.sh enables it as root) so it runs with nobody logged in.
set -euo pipefail
. "$HOME/.config/labagent/agent.conf" 2>/dev/null || true
L="$HOME/lab"
# Without origin's HEAD known, app sessions would commit to a generated branch instead of main.
if git -C "$L" remote get-url origin >/dev/null 2>&1; then git -C "$L" remote set-head origin -a >/dev/null 2>&1 || true; fi
# The app's permission mode follows the chosen permissions: edits without asking only for guarded/full.
case "${PERMS:-guarded}" in guarded|full) PM=acceptEdits;; *) PM=default;; esac
U="$HOME/.config/systemd/user"; mkdir -p "$U"
NEWUNIT="[Unit]
Description=Homelab agent in the Claude app (Claude Code Remote Control, ~/lab)
After=network-online.target

[Service]
Type=forking
WorkingDirectory=%h/lab
Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin
Environment=DISABLE_AUTOUPDATER=1
ExecStart=/usr/bin/tmux -L app new-session -d -s app '%h/.local/bin/claude remote-control --name ${APP_NAME:-homelab} --permission-mode $PM --spawn same-dir'
ExecStop=/usr/bin/tmux -L app kill-server
Restart=always
RestartSec=30

[Install]
WantedBy=default.target"
if command -v systemctl >/dev/null && systemctl --user show-environment >/dev/null 2>&1; then
  if [ "$(cat "$U/lab-app.service" 2>/dev/null)" != "$NEWUNIT" ]; then
    printf '%s\n' "$NEWUNIT" > "$U/lab-app.service"; systemctl --user daemon-reload
    systemctl --user enable lab-app.service >/dev/null 2>&1
    systemctl --user restart lab-app.service && echo "Claude app access (${APP_NAME:-homelab}) started"
  else
    systemctl --user enable --now lab-app.service >/dev/null 2>&1 && echo "Claude app access (${APP_NAME:-homelab}) running"
  fi
else
  echo "no systemd user session: Claude app access not started (run: lab --app)"
fi

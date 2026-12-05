#!/usr/bin/env bash
# Agent VM, as the login user (uses sudo for apt). Normally run by install-agent.sh over ssh.
# Installs: guest agent, curl/jq/git/python3/nodejs, Claude Code (official native installer, pinned) and Codex CLI
# (npm, pinned, into ~/.local: no sudo, no EACCES). Versions: tools/install/versions.env, or CLAUDE_VERSION /
# CODEX_VERSION. A CLI that is already installed is KEPT (working logins stay untouched) unless UPDATE=1.
# CLIS=both|claude|codex (the setup's choice): only those are installed; one that is not chosen is left alone.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
[ -f "$HERE/versions.env" ] && . "$HERE/versions.env"
: "${CLAUDE_VERSION:?}" "${CODEX_VERSION:?}"
UPDATE="${UPDATE:-0}"; CLIS="${CLIS:-both}"

# Wrong-machine guards: this belongs in the agent VM, not on the Proxmox host, not as root.
[ ! -e /etc/pve ] || { echo "this is the Proxmox host: run this in the agent VM"; exit 1; }
[ "$(id -u)" != 0 ] || { echo "run as the VM's login user, not root"; exit 1; }
sudo -n true 2>/dev/null || { echo "user $(id -un) needs passwordless sudo"; exit 1; }

# A new VM runs cloud-init (and its apt) on first boot: wait, or apt fails on the lock.
command -v cloud-init >/dev/null && { timeout 600 cloud-init status --wait >/dev/null 2>&1 || true; }
echo "apt packages"
sudo -n DEBIAN_FRONTEND=noninteractive apt-get update -qq
sudo -n DEBIAN_FRONTEND=noninteractive apt-get install -y -qq qemu-guest-agent curl jq git python3 nodejs npm iputils-ping tmux \
  ca-certificates openssh-client >/dev/null
sudo -n systemctl enable --now qemu-guest-agent >/dev/null 2>&1 || true

export PATH="$HOME/.local/bin:$PATH"
grep -qs 'HOME/.local/bin' ~/.bashrc || echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
# .bashrc returns early for non-interactive shells; ~/.profile covers ssh commands and logins
grep -qs 'HOME/.local/bin' ~/.profile || echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.profile

# Claude Code updates itself in the background (that is how 2.1.326 became 2.1.332 on first run): switch the updater
# off BEFORE installing, for interactive use (settings.json env) and for scripts (~/.profile, ~/.bashrc).
mkdir -p ~/.claude
S=~/.claude/settings.json; [ -s "$S" ] || echo '{}' > "$S"
jq '.env = ((.env // {}) + {"DISABLE_AUTOUPDATER": "1"})' "$S" > "$S.tmp" && mv "$S.tmp" "$S"
for f in ~/.bashrc ~/.profile; do grep -qs DISABLE_AUTOUPDATER "$f" || echo 'export DISABLE_AUTOUPDATER=1' >> "$f"; done
export DISABLE_AUTOUPDATER=1

HAVE="$(claude --version 2>/dev/null | awk '{print $1}' || true)"
if [ "$CLIS" = codex ]; then echo "Claude Code: not chosen in the setup"
elif [ -z "$HAVE" ] || { [ "$UPDATE" = 1 ] && [ "$HAVE" != "$CLAUDE_VERSION" ]; }; then
  echo "Claude Code ${HAVE:-none} -> $CLAUDE_VERSION"
  INST="$(mktemp)"; curl -fsSL --proto '=https' -o "$INST" https://claude.ai/install.sh
  bash "$INST" "$CLAUDE_VERSION" >/dev/null; rm -f "$INST"
else echo "Claude Code $HAVE kept (pinned: $CLAUDE_VERSION; update: install-agent.sh update)"; fi

# --prefix on the command itself: `npm config set prefix` was not enough on Debian 13's npm (EACCES on /usr/local).
HAVE="$(codex --version 2>/dev/null | awk '{print $NF}' || true)"
if [ "$CLIS" = claude ]; then echo "Codex: not chosen in the setup"
elif [ -z "$HAVE" ] || { [ "$UPDATE" = 1 ] && [ "$HAVE" != "$CODEX_VERSION" ]; }; then
  echo "Codex ${HAVE:-none} -> $CODEX_VERSION"
  npm install -g --prefix "$HOME/.local" "@openai/codex@$CODEX_VERSION" --no-fund --no-audit --loglevel=error >/dev/null
else echo "Codex $HAVE kept"; fi

# The CLIs must never use API billing: warn about API-key variables in the shell profile.
grep -sE '^[^#]*(ANTHROPIC_API_KEY|ANTHROPIC_AUTH_TOKEN|OPENAI_API_KEY|CODEX_API_KEY)' ~/.bashrc ~/.profile >/dev/null \
  && echo "WARNING: API-key variables in ~/.bashrc or ~/.profile: remove them (subscriptions only)"
echo "claude $(claude --version 2>/dev/null | awk '{print $1}'), codex $(codex --version 2>/dev/null | awk '{print $NF}')"

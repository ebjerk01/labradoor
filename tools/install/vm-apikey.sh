#!/usr/bin/env bash
# Agent VM, as the login user. Run by install-agent.sh when the setup says "sign in with an API key" (AUTH=apikey).
#   vm-apikey.sh claude set   < key     store the Anthropic key (0600) and point Claude Code at it (apiKeyHelper)
#   vm-apikey.sh codex  set   < key     hand the OpenAI key to `codex login --with-api-key`
#   vm-apikey.sh claude|codex clear     back to the subscription login: forget the key (safe when there is none)
# The key arrives on stdin only: never as an argument, never printed.
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH" DISABLE_AUTOUPDATER=1
CLI="${1:-}"; OP="${2:-}"; D="$HOME/.config/labagent"; S="$HOME/.claude/settings.json"
[ ! -e /etc/pve ] || { echo "this is the Proxmox host: run in the agent VM"; exit 1; }
umask 077; mkdir -p "$D" "$HOME/.claude"; [ -s "$S" ] || echo '{}' > "$S"
case "$CLI:$OP" in
  claude:set)
    head -n 1 | tr -d '[:space:]' > "$D/anthropic.key.new"
    [ -s "$D/anthropic.key.new" ] || { rm -f "$D/anthropic.key.new"; echo "no key on stdin"; exit 1; }
    mv "$D/anthropic.key.new" "$D/anthropic.key"
    jq --arg h "cat $D/anthropic.key" '.apiKeyHelper = $h' "$S" > "$S.tmp" && mv "$S.tmp" "$S"
    echo "Claude Code: API key stored (0600), used through apiKeyHelper";;
  claude:clear)
    if jq -e 'has("apiKeyHelper")' "$S" >/dev/null 2>&1; then jq 'del(.apiKeyHelper)' "$S" > "$S.tmp" && mv "$S.tmp" "$S"; echo "Claude Code: API key removed"; fi
    rm -f "$D/anthropic.key";;
  codex:set)
    command -v codex >/dev/null || { echo "Codex is not installed"; exit 1; }
    head -n 1 | tr -d '[:space:]' | codex login --with-api-key >/dev/null 2>&1 || { echo "codex login --with-api-key failed"; exit 1; }
    echo "Codex: API key stored by codex login";;
  codex:clear)
    if command -v codex >/dev/null && codex login status 2>&1 | grep -qi 'api key'; then codex logout >/dev/null 2>&1 || true; echo "Codex: API key removed"; fi;;
  *) echo "usage: vm-apikey.sh claude|codex set|clear"; exit 2;;
esac

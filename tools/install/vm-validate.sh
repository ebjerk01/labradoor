#!/usr/bin/env bash
# Agent VM. Read-only checks of a finished install; changes nothing. Run by install-agent.sh, or by hand:
#   bash vm-validate.sh            everything
#   bash vm-validate.sh --token    Proxmox API, TLS and token rights only
#   bash vm-validate.sh --claude   Claude Code logged in with a subscription (one tiny prompt)
#   bash vm-validate.sh --codex    Codex logged in with ChatGPT
#   bash vm-validate.sh --all --no-signin   everything except the sign-in itself and what needs it (test hosts where
#                                  nobody can log in; install-agent.sh passes it when LABAGENT_NO_SIGNIN=1)
# Exit 0 when nothing FAILed.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
export PATH="$HOME/.local/bin:$PATH" DISABLE_AUTOUPDATER=1
MODE="${1:---all}"; FAILS=0; NOSIGNIN=0; [ "${2:-}" != --no-signin ] || NOSIGNIN=1
AI=both AUTH=subscription PVE_ACCESS=pool FEATURES=app,advisor,designer,problemlog   # the setup's choices (written by install-agent.sh)
[ -r "$HOME/.config/labagent/agent.conf" ] && . "$HOME/.config/labagent/agent.conf"
ok()   { echo "  ok    $*"; }
bad()  { echo "  FAIL  $*"; FAILS=$((FAILS+1)); }
warn() { echo "  warn  $*"; }
want() { [ "$MODE" = "$1" ] || { [ "$MODE" = --all ] && case "$1" in --claude) [ "$AI" != codex ];; --codex) [ "$AI" != claude ];; esac; }; }

[ ! -e /etc/pve ] || { bad "this is the Proxmox host: run in the agent VM"; exit 1; }

if want --token; then
  ENVF="$HOME/.config/labagent/env"
  if [ ! -r "$ENVF" ]; then bad "$ENVF missing"; else
    . "$ENVF"; PVE="$HERE/pve"; [ -x "$PVE" ] || PVE="$HOME/.local/bin/pve"   # run from a temp copy: installed helper
    [ -r "$TOKEN_FILE" ] || bad "token file $TOKEN_FILE missing"
    [ -r "$PVE_CACERT" ] || bad "CA file $PVE_CACERT missing"
    if V="$("$PVE" get /version 2>&1)"; then ok "Proxmox API $PVE_URL, TLS verified, version $(jq -r .data.version <<<"$V")"
    else bad "Proxmox API: $(head -c 200 <<<"$V")"; fi
    P="$("$PVE" get /access/permissions path=/pool/agent 2>/dev/null | jq -r '.data["/pool/agent"] // {} | keys | join(" ")')"
    if [ "$PVE_ACCESS" = readonly ]; then
      if grep -qE 'VM\.(Allocate|PowerMgmt|Config)' <<<"$P"; then bad "token can change pool agent, but the setup says read-only; re-run install-agent.sh"
      else ok "token is read-only (setup: Proxmox access read-only)"; fi
    elif grep -q VM.Allocate <<<"$P" && grep -q VM.Clone <<<"$P"; then ok "token manages pool agent"
    else bad "token lacks rights on pool agent (got: ${P:-none}); re-run install-agent.sh"; fi
    R="$("$PVE" get /cluster/resources type=vm 2>/dev/null)"
    T="$(jq -c ".data[]|select(.vmid==${TEMPLATE_VMID:-9000})|{template,pool}" <<<"$R" 2>/dev/null)"
    [ "$(jq -r '.template' <<<"$T" 2>/dev/null)" = 1 ] && [ "$(jq -r '.pool' <<<"$T")" = agent ] \
      && ok "template ${TEMPLATE_VMID:-9000} in pool agent" || bad "template ${TEMPLATE_VMID:-9000} missing or not in pool agent"
    N=0
    for id in $(jq -r '.data[]|select((.pool // "") != "agent")|.vmid' <<<"$R" 2>/dev/null | head -20); do
      Q="$("$PVE" get /access/permissions path="/vms/$id" 2>/dev/null | jq -r ".data[\"/vms/$id\"] // {} | keys | join(\" \")")"
      if grep -qE 'VM\.(Allocate|PowerMgmt|Config|Snapshot|Clone|Backup|Migrate|Console|GuestAgent\.(Unrestricted|File))' <<<"$Q"; then
        bad "token can CHANGE guest $id outside the pool ($Q)"; fi
      N=$((N+1))
    done
    ok "$N guest(s) outside pool agent: read-only for the token"
  fi
fi

if want --claude; then
  V="$(claude --version 2>/dev/null | awk '{print $1}')"
  [ -n "$V" ] && ok "Claude Code $V" || bad "Claude Code not installed"
  jq -e '.env.DISABLE_AUTOUPDATER == "1"' ~/.claude/settings.json >/dev/null 2>&1 \
    && ok "Claude Code auto-update off" || bad "DISABLE_AUTOUPDATER not set in ~/.claude/settings.json"
  if [ "$NOSIGNIN" = 1 ]; then warn "Claude sign-in not checked (--no-signin)"
  elif [ -n "$V" ]; then
    E="$(mktemp)"; echo '{"mcpServers": {}}' > "$E"
    # stdin from /dev/null: over ssh, claude -p otherwise waits for piped input. stderr apart: only JSON goes to jq.
    OUT="$(env -i HOME="$HOME" PATH="$PATH" USER="$(id -un)" LANG=C.UTF-8 TERM=dumb DISABLE_AUTOUPDATER=1 \
      timeout 120 claude -p "Reply with exactly: ok" --output-format stream-json --verbose \
      --mcp-config "$E" --strict-mcp-config --tools "" </dev/null 2>"$E.err")"; ERRTXT="$(head -c 150 "$E.err")"; rm -f "$E" "$E.err"
    SRC="$(jq -r 'select(.type=="system" and .subtype=="init")|.apiKeySource' <<<"$OUT" 2>/dev/null | head -1)"
    ERR="$(jq -r 'select(.type=="result")|.is_error' <<<"$OUT" 2>/dev/null | head -1)"
    if [ "$AUTH" = apikey ]; then
      if [ "$ERR" = false ] && [ -n "$SRC" ] && [ "$SRC" != none ]; then ok "Claude: API key works (setup: sign in with an API key)"
      elif [ "$ERR" = false ]; then bad "Claude answers with a subscription login, but the setup says API key (not logged in with a key): install-agent.sh configure"
      else bad "Claude not logged in: API key missing or refused (${ERRTXT:-$(grep -v '^{' <<<"$OUT" | head -c 150)})"; fi
    elif [ "$ERR" = false ] && [ "$SRC" = none ]; then ok "Claude: subscription login works (apiKeySource none)"
    elif [ "$ERR" = false ]; then bad "Claude answers but apiKeySource=$SRC: it would bill an API key"
    else bad "Claude not logged in (${ERRTXT:-$(grep -v '^{' <<<"$OUT" | head -c 150)})"; fi
  fi
fi

if want --codex; then
  V="$(codex --version 2>/dev/null | awk '{print $NF}')"
  [ -n "$V" ] && ok "Codex $V" || bad "Codex not installed"
  S="$(env -i HOME="$HOME" PATH="$PATH" codex login status 2>&1 | head -2 | tr '\n' ' ')"
  if [ "$NOSIGNIN" = 1 ]; then warn "Codex sign-in not checked (--no-signin)"
  elif [ "$AUTH" = apikey ]; then
    grep -qi 'api key' <<<"$S" && ok "Codex: API key login (setup: sign in with an API key)" || bad "Codex not logged in with an API key ($S)"
  else grep -qi chatgpt <<<"$S" && ok "Codex: ChatGPT login" || bad "Codex not logged in with ChatGPT ($S)"; fi
fi

if [ "$MODE" = --all ]; then
  if [ "$NOSIGNIN" = 1 ]; then :
  elif [ "$AUTH" = apikey ]; then
    [ "$AI" = codex ] || { [ "$(stat -c %a "$HOME/.config/labagent/anthropic.key" 2>/dev/null)" = 600 ] && ok "API key file is private (0600)" || bad "~/.config/labagent/anthropic.key missing or not 0600"; }
  else
    env | grep -qE '^(ANTHROPIC_API_KEY|ANTHROPIC_AUTH_TOKEN|OPENAI_API_KEY|CODEX_API_KEY)=' \
      && warn "API-key variables in this shell: CLIs run without them, but remove them" || ok "no API-key variables"
  fi
  command -v pve >/dev/null && ok "pve helper on PATH" || warn "pve helper not on PATH"
  if [ "$AI" = codex ] && [ -f "$HOME/lab/AGENTS.md" ]; then
    command -v lab >/dev/null && ok "agent workspace ~/lab (Codex: AGENTS.md)" || bad "lab not on PATH"
  elif [ -f "$HOME/lab/.claude/guard.py" ]; then
    G="$(python3 "$HOME/lab/.claude/guard.py" --selftest 2>&1 | tail -1)"
    grep -q ' 0 failed' <<<"$G" && ok "guard hook: $G" || bad "guard hook: $G"
    C="lab"; [ "$PVE_ACCESS" = pool ] && C="$C pve-new-vm"
    [[ ",$FEATURES," =~ ,(advisor|designer), ]] && [ "$AI" = both ] && C="$C ask-codex"
    for c in $C; do command -v "$c" >/dev/null || bad "$c not on PATH"; done
    [ -r "$HOME/.ssh/labagent_ed25519.pub" ] && ok "agent workspace ~/lab, commands, guest ssh key" || bad "agent ssh key missing"
  else bad "agent workspace ~/lab not set up (run install-agent.sh)"; fi
  # extras that run as services: on when chosen (an extra that is switched off is not checked)
  unit_ok() { systemctl --user is-active --quiet "$1" 2>/dev/null; }
  for f in ${FEATURES//,/ }; do
    case "$f" in
      app)       if [ "$AI" != codex ] && [ "$AUTH" = subscription ] && [ "$NOSIGNIN" != 1 ]; then unit_ok lab-app.service && ok "extra app: Claude app connection running" || bad "extra app: service lab-app is not running (lab --app shows why)"; fi;;
      notesgit)  unit_ok lab-autobackup.timer && ok "extra notesgit: timer on" || bad "extra notesgit: lab-autobackup.timer is not active";;
      uplink)    unit_ok uplink-monitor.timer && ok "extra uplink: timer on" || bad "extra uplink: uplink-monitor.timer is not active";;
      labradoor) if [ -r "$HOME/.config/labagent/labradoor.key" ]; then unit_ok lab-status.service && ok "extra labradoor: status service running" || bad "extra labradoor: service lab-status is not running"
                 else ok "extra labradoor: waiting for a Labradoor with the agent module (nothing runs)"; fi;;
      problemlog) [ -f "$HOME/lab/CLAUDE.md" ] && { grep -q '^## Problem log' "$HOME/lab/CLAUDE.md" && ok "extra problemlog: in the runbook" || bad "extra problemlog: not in the runbook"; };;
    esac
  done
fi
[ "$FAILS" = 0 ]

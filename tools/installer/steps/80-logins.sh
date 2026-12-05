# step: sign-in for Claude Code / Codex: subscription login, or an API key (setup choice AUTH)
# Sourced by install-agent.sh (needs lib.sh). 

logins() {
  step "Sign-in ($( [ "$AUTH" = apikey ] && echo 'API key' || echo subscription))"
  if [ "$AUTH" = apikey ]; then
    [ "$AI" = codex ] || apikey_one "Claude Code" --claude claude ANTHROPIC_API_KEY_FILE "Anthropic API key (console.anthropic.com)"
    [ "$AI" = claude ] || apikey_one "Codex" --codex codex OPENAI_API_KEY_FILE "OpenAI API key (platform.openai.com)"
    return 0
  fi
  # back from API keys to the subscription: the stored keys go away first (nothing to do when there are none)
  vm "bash ~/$RDIR/tools/install/vm-apikey.sh claude clear; bash ~/$RDIR/tools/install/vm-apikey.sh codex clear" 2>&1 | sed 's/^/      /' || true
  [ "$AI" = codex ] || login_one "Claude Code" --claude 'claude' \
    "A Claude session opens on the agent VM. Type /login, choose your Claude subscription (not API key), open the link, paste the code back, then type /exit."
  [ "$AI" = claude ] || login_one "Codex" --codex 'codex login --device-auth' \
    "Codex shows a link and a code: open the link on any device, sign in with ChatGPT, enter the code."
}
login_one() { local what="$1" check="$2" cmd="$3" howto="$4" try
  local out
  if out="$(vmcheck "$check" 2>&1)"; then ok "$what: logged in with your subscription (kept)"; return; fi
  grep 'FAIL' <<<"$out" | sed 's/^ */      /'                    # always show why the check failed
  # Only a missing login is fixed by logging in; any other failure is reported, not answered with a login screen.
  if ! grep -q 'not logged in' <<<"$out"; then warn "$what check failed (lines above), not a login problem"; return; fi
  for try in 1 2; do
    if [ "$HAVE_TTY" != 1 ]; then warn "$what is not logged in. Later: ssh $AGENT_USER@$AGENT_ADDR, run: $cmd"; return; fi
    printf '\n  %s\n  %s\n' "$what login:" "$howto" >&3
    confirm "Start the $what login now?" y || { warn "$what login skipped: re-run install-agent.sh later"; return; }
    vm_tty "$cmd" || true
    info "checking the $what login (up to 2 min)"
    if out="$(vmcheck "$check" 2>&1)"; then ok "$what logged in"; return; fi
    grep 'FAIL' <<<"$out" | sed 's/^ */      /'
    warn "$what check still fails"
  done
}
# apikey_one WHAT CHECK cli FILEVAR LABEL: a working key on the VM is kept. Otherwise the key comes from the file
# named in $FILEVAR, or is typed (hidden). It travels over ssh stdin to a 0600 file on the VM: never an argument,
# never the log, never the screen.
apikey_one() { local what="$1" check="$2" cli="$3" fvar="$4" label="$5" out key="" f="${!4:-}"
  if [ -z "$f" ] && out="$(vmcheck "$check" 2>&1)"; then ok "$what: API key works (kept)"; return; fi
  if [ -n "$f" ]; then [ -r "$f" ] || die "$fvar=$f cannot be read"; key="$(head -n 1 "$f" | tr -d '[:space:]')"
  elif [ "$HAVE_TTY" = 1 ]; then
    printf '\n  %s: paste the %s. It is not shown and not logged.\n' "$what" "$label" >&3
    read -r -s -p "  key: " key <&5 || true; printf '\n' >&3; key="$(tr -d '[:space:]' <<<"$key")"
  fi
  if [ -z "$key" ]; then warn "$what has no API key yet. Later: $fvar=/path/to/keyfile bash install-agent.sh configure"; return; fi
  printf '%s\n' "$key" | vm "bash ~/$RDIR/tools/install/vm-apikey.sh $cli set" 2>&1 | sed 's/^/      /' \
    || die "storing the $what API key on the VM failed"
  key=""
  if out="$(vmcheck "$check" 2>&1)"; then ok "$what: API key stored on the VM and working"
  else grep 'FAIL' <<<"$out" | sed 's/^ */      /'; warn "$what: the API key was stored but the check fails (wrong key, or no credit?)"; fi
}

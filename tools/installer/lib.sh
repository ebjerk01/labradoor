# lib.sh: output, saved answers, Proxmox and agent-VM helpers
# Sourced by install-agent.sh (needs lib.sh). Functions only; nothing runs when sourced.

# ---------- output (check mode is quiet: only problems reach the screen, everything reaches the log)
STEP=0; NSTEPS=0; CUR=start; WARNINGS=(); DIED=""; PROBLEMS=()
QUIET=0; if [ "$MODE" = check ] && [ "$VERBOSE" != 1 ]; then QUIET=1; fi
say()  { if [ "$QUIET" = 1 ]; then printf '%b\n' "$*" >> "$LOG"; else printf '%b\n' "$*"; fi; }
step() { STEP=$((STEP+1)); CUR="$1"; say "\n\033[1m[$STEP/$NSTEPS] $1\033[0m"; }
ok()   { say "  \033[32mok\033[0m  $*"; }
info() { say "  ..  $*"; }
warn() { say "  \033[33m!!\033[0m  $*"; WARNINGS+=("$*"); }
die()  { DIED=1; printf '\n\033[31mERROR\033[0m in "%s": %s\n' "$CUR" "$1"; [ -z "${2:-}" ] || printf '  fix:  %s\n' "$2"
         printf '  then: bash %s   (re-running resumes; nothing done so far is repeated or lost)\n  log:  %s\n' "$0" "$LOG"; exit 1; }
trap 'rc=$?; [ $rc = 0 ] || [ -n "$DIED" ] || printf "\n\033[31mFAILED\033[0m in \"%s\" (exit %s). Re-run to resume. Log: %s\n" "$CUR" "$rc" "$LOG"' EXIT
# plan STEP...: run these steps in order (each one prints its own [n/N] header; `choices` has none)
plan() { local s; STEP=0; NSTEPS=0; for s in "$@"; do [ "$s" = choices ] || NSTEPS=$((NSTEPS+1)); done
  for s in "$@"; do "$s"; done; }
done_line() { printf '\n  Done: %s.\n' "$1"; [ ${#WARNINGS[@]} = 0 ] || { printf '  Warnings:\n'; printf '   - %s\n' "${WARNINGS[@]}"; }; }
ask_tty() { local __v="$1" __p="$2" __r=""; read -r -p "$__p" __r <&5 || true; printf -v "$__v" '%s' "$__r"; printf '%s%s\n' "$__p" "$__r" >> "$LOG"; }   # one answer from the terminal

# ---------- answers: env wins, then the saved answer, then the detected default (asked only with a terminal)
declare -A SAVED=()
if [ -f "$CONF" ]; then while IFS='=' read -r k v; do [[ "$k" =~ ^[A-Z_]+$ ]] && SAVED[$k]="$v"; done < "$CONF"; fi
save() { printf -v "$1" '%s' "$2"; SAVED[$1]="$2"; local k
  { for k in "${!SAVED[@]}"; do printf '%s=%s\n' "$k" "${SAVED[$k]}"; done; } > "$CONF.tmp" && mv "$CONF.tmp" "$CONF"; }
# details a preset answers itself (Enter-for-default questions only appear with the Custom setup)
QUIET_KEYS=" AGENT_VMID AGENT_NAME AGENT_USER AGENT_CORES AGENT_MEM AGENT_DISK AGENT_GW AGENT_DNS "
setting() { local k="$1" def="$2" q="$3" v
  if [ -n "${!k:-}" ]; then v="${!k}"
  elif [ -n "${SAVED[$k]:-}" ]; then v="${SAVED[$k]}"
  elif [ "${PRESET:-custom}" != custom ] && [[ "$QUIET_KEYS" == *" $k "* ]]; then v="$def"
  elif [ "$HAVE_TTY" = 1 ]; then ask_tty v "  $q [$def]: "; v="${v:-$def}"
  else v="$def"; fi
  save "$k" "$v"; }
# pick VAR "candidates" default question: asks only when there is a real choice (more than one candidate)
pick() { local k="$1" c="$2" def="$3" q="$4"
  if [ -z "${!k:-}" ] && [ -z "${SAVED[$k]:-}" ] && [ "$(wc -w <<<"$c")" -le 1 ]; then save "$k" "$def"; else setting "$k" "$def" "$q"; fi; }
confirm() { local q="$1" def="${2:-y}" a
  [ "$HAVE_TTY" = 1 ] || { [ "$def" = y ]; return; }
  ask_tty a "  $q [$( [ "$def" = y ] && echo Y/n || echo y/N )]: "
  a="${a:-$def}"; [[ "$a" =~ ^[Yy] ]]; }

# ---------- Proxmox helpers (host side; perl JSON::PP is always there on PVE, jq is not)
guests() { pvesh get /cluster/resources --type vm --output-format json | perl -MJSON::PP -0777 -ne \
  'for (@{decode_json($_)}) { print join("\t", map { $_ // "" } @$_{qw(vmid type name template pool tags node status)}), "\n" }'; }
vmid_used() { local f; guests | awk -F'\t' -v id="$1" '$1==id{f=1} END{exit !f}' && return 0
  for f in "$PVE_ETC"/nodes/*/qemu-server/"$1".conf "$PVE_ETC"/nodes/*/lxc/"$1".conf; do [ -e "$f" ] && return 0; done; return 1; }
qmconf() { qm config "$AGENT_VMID" 2>/dev/null | sed -n "s/^$1: //p" || true; }
vm_ip() { qm_ip "$AGENT_VMID"; }
qm_ip() { qm guest cmd "$1" network-get-interfaces 2>/dev/null | perl -MJSON::PP -0777 -ne '
  for my $i (@{decode_json($_)}) { next if $i->{name} =~ /^(lo|docker|br-|veth)/;
    for (@{$i->{"ip-addresses"}||[]}) { if ($_->{"ip-address-type"} eq "ipv4") { print $_->{"ip-address"}; exit } } }' 2>/dev/null || true; }
run_tool() { info "$*"; "$@" 2>&1 | sed 's/^/      /'; return "${PIPESTATUS[0]}"; }

# ---------- agent VM access (installer key; dedicated known_hosts; the remote side gets PATH + no auto-update)
SSHO=(-i "$KEY" -o UserKnownHostsFile="$KH" -o StrictHostKeyChecking=accept-new -o ConnectTimeout=8 -o LogLevel=ERROR)
vm()     { ssh "${SSHO[@]}" -o BatchMode=yes "$AGENT_USER@$AGENT_ADDR" "export PATH=\$HOME/.local/bin:\$PATH DISABLE_AUTOUPDATER=1; $*"; }
# vmcheck ARGS: the repo's CURRENT vm-validate.sh, streamed to the VM (check mode copies nothing, so an old copy
# on the VM must never be what runs)
vmcheck() { vm "f=\$(mktemp); cat > \$f; bash \$f $* </dev/null; r=\$?; rm -f \$f; exit \$r" < "$REPO/tools/install/vm-validate.sh"; }
vm_tty() { local rc=0   # full-screen programs (claude) can leave the terminal in raw mode: always restore it
  ssh -t "${SSHO[@]}" "$AGENT_USER@$AGENT_ADDR" "export PATH=\$HOME/.local/bin:\$PATH DISABLE_AUTOUPDATER=1; $*" <"$TTYDEV" >&3 2>&4 || rc=$?
  stty sane <"$TTYDEV" 2>/dev/null || true; printf '\n' >&3; return $rc; }
cli_versions() { local cv="-" xv="-"
  [ "$AI" = codex ] || cv="$(vm 'claude --version 2>/dev/null' | awk '{print $1}')"
  [ "$AI" = claude ] || xv="$(vm 'codex --version 2>/dev/null' | awk '{print $NF}')"
  echo "Claude Code ${cv:-?}, Codex ${xv:-?}"; }


# wizard.sh: the setup choices (which AI, sign-in, permissions, safeguards, Proxmox access, extras, backups). Sourced by
# install-agent.sh after preflight. Asks on the first install and on `install-agent.sh configure`; every other run
# reuses the saved answers in install.conf. Without a terminal (or with -y) it takes --preset (default: recommended).
# Uses whiptail menus when the host has whiptail (every Proxmox host does), plain numbered questions otherwise.

CHOICE_KEYS="PRESET AI PRIMARY AUTH PERMS SAFEGUARDS PVE_ACCESS FEATURES NOTES_GIT_REMOTE BACKUPS BACKUP_TIME KEEP_BACKUPS VMID_MIN VMID_MAX"
ALL_FEATURES="app advisor designer problemlog notesgit uplink labradoor"

preset() {   # preset NAME: the answers a preset stands for (custom starts from recommended)
  AUTH=subscription SAFEGUARDS=destructive,exposure,secrets
  case "$1" in
    recommended|custom) AI=both PRIMARY=claude PERMS=guarded PVE_ACCESS=pool FEATURES=app,advisor,designer,problemlog,labradoor BACKUPS=on;;
    cautious)    AI=claude PRIMARY=claude PERMS=ask PVE_ACCESS=pool FEATURES=problemlog,labradoor BACKUPS=on;;
    lookonly)    AI=claude PRIMARY=claude PERMS=readonly PVE_ACCESS=readonly FEATURES=problemlog,labradoor BACKUPS=on;;
    minimal)     AI=claude PRIMARY=claude PERMS=guarded PVE_ACCESS=pool FEATURES="" BACKUPS=off;;
    *) die "unknown preset '$1'" "--preset=recommended|cautious|lookonly|minimal";;
  esac
}

# ---------- small UI layer: whiptail if possible, else numbered questions on the terminal
UI=plain; { [ "$HAVE_TTY" = 1 ] && command -v whiptail >/dev/null && [ -z "${LABAGENT_PLAIN:-}" ] && [ -z "${LABAGENT_TTY:-}" ]; } && UI=whiptail
WT=(--backtitle "Labradoor agent setup" --title "Setup")
ui_menu() {   # ui_menu VAR "question" default key "label" key "label" ...
  local var="$1" q="$2" def="$3" r i n; shift 3
  if [ "$UI" = whiptail ]; then
    r="$(whiptail "${WT[@]}" --default-item "$def" --menu "$q" 20 78 8 "$@" 3>&1 1>/dev/tty 2>&3 </dev/tty)" \
      || die "setup cancelled" "run it again: bash install-agent.sh configure"
  else
    printf '\n  %s\n' "$q" >&3; n=0; local keys=()
    while [ $# -gt 0 ]; do n=$((n+1)); keys+=("$1"); printf '    %d) %s%s\n' "$n" "$2" "$( [ "$1" = "$def" ] && echo '   (default)')" >&3; shift 2; done
    ask_tty i "  choice [Enter = default]: "
    r="$def"; [[ "$i" =~ ^[0-9]+$ ]] && [ "$i" -ge 1 ] && [ "$i" -le "$n" ] && r="${keys[$((i-1))]}"
  fi
  printf -v "$var" '%s' "$r"; }
ui_check() {  # ui_check VAR "question" key "label" on|off ...   -> VAR=key1,key2
  local var="$1" q="$2" r="" i; shift 2
  if [ "$UI" = whiptail ]; then
    r="$(whiptail "${WT[@]}" --separate-output --checklist "$q" 20 78 9 "$@" 3>&1 1>/dev/tty 2>&3 </dev/tty)" \
      || die "setup cancelled" "run it again: bash install-agent.sh configure"
    r="$(tr '\n' ',' <<<"$r")"
  else
    printf '\n  %s\n' "$q" >&3
    while [ $# -gt 0 ]; do
      ask_tty i "    $2 [$( [ "$3" = on ] && echo Y/n || echo y/N )]: "
      i="${i:-$( [ "$3" = on ] && echo y || echo n)}"; [[ "$i" =~ ^[Yy] ]] && r+="$1,"; shift 3; done
  fi
  printf -v "$var" '%s' "${r%,}"; }
ui_input() {  # ui_input VAR "question" default
  local var="$1" q="$2" def="$3" r
  if [ "$UI" = whiptail ]; then
    r="$(whiptail "${WT[@]}" --inputbox "$q" 12 78 "$def" 3>&1 1>/dev/tty 2>&3 </dev/tty)" || die "setup cancelled"
  else ask_tty r "  $q [$def]: "; r="${r:-$def}"; fi
  printf -v "$var" '%s' "$r"; }
ui_yesno() {  # ui_yesno "text" -> 0 = yes
  if [ "$UI" = whiptail ]; then whiptail "${WT[@]}" --yesno "$1" 24 78 </dev/tty >/dev/tty 2>&1
  else printf '\n%s\n' "$1" >&3; confirm "Go ahead with these settings?" y; fi; }
onoff() { [[ ",$1," == *",$2,"* ]] && echo on || echo off; }

# ---------- the questions
ask_custom() {
  ui_menu AI "Which AI should run your homelab?" "${AI:-both}" \
    both   "Claude Code + Codex (Claude works, Codex advises/designs)" \
    claude "Claude Code only (Claude subscription)" \
    codex  "Codex only (ChatGPT subscription)"
  PRIMARY="$AI"
  if [ "$AI" = both ]; then
    ui_menu PRIMARY "Which one does 'lab' open (the one that does the work)?" "${PRIMARY:-claude}" \
      claude "Claude Code (recommended: has the guard hook)" codex "Codex (sandbox only, no guard hook)"
  fi
  ui_menu AUTH "How does the AI sign in?" "${AUTH:-subscription}" \
    subscription "With your subscription (Claude Pro/Max, ChatGPT): a login link, no keys" \
    apikey       "With an API key (pay per use); the Claude app extra needs a subscription"
  local note=""
  [ "$PRIMARY" = codex ] && note="

Codex has no guard hook: 'guarded' means its sandbox may write in ~/lab and use the network; anything else asks."
  ui_menu PERMS "How much may the agent do without asking you?$note" "${PERMS:-guarded}" \
    guarded  "Works on its own; asks before deleting, exposing or reading secrets" \
    ask      "Asks before every command or file change" \
    readonly "Look only: investigates and proposes; Proxmox token is read-only" \
    full     "Never asks (no safeguards; not recommended)"
  if { [ "$PERMS" = guarded ] || [ "$PERMS" = ask ]; } && [ "$PRIMARY" = claude ]; then
    ui_check SAFEGUARDS "Which safeguards should the guard hook ask you about?" \
      destructive "Deleting VMs, disks, volumes, databases, snapshots" "$(onoff "$SAFEGUARDS" destructive)" \
      exposure    "Making anything public (tunnels, Tailscale funnel, ...)" "$(onoff "$SAFEGUARDS" exposure)" \
      secrets     "Reading credential files (token, keys, CLI logins)" "$(onoff "$SAFEGUARDS" secrets)"
  fi
  if [ "$PERMS" = readonly ]; then PVE_ACCESS=readonly; else
    ui_menu PVE_ACCESS "What may the agent do in Proxmox?" "${PVE_ACCESS:-pool}" \
      pool     "Create and manage its own VMs (pool 'agent'); read-only for the rest" \
      readonly "Read-only everywhere (it cannot create VMs)"
  fi
  local args=() f
  for f in $ALL_FEATURES; do
    feature_fits "$f" || continue
    args+=("$f" "$DESC" "$(onoff "$FEATURES" "$f")")
  done
  ui_check FEATURES "Extras (space to toggle)" "${args[@]}"
  if [[ ",$FEATURES," == *",notesgit,"* ]]; then
    ui_input NOTES_GIT_REMOTE "Git remote for the notes backup (ssh URL, e.g. git@github.com:you/homelab-notes.git; empty = local commits only)" "${NOTES_GIT_REMOTE:-}"
  fi
  ui_menu BACKUPS "Nightly Proxmox backups of the agent VM, its guests and the Labradoor container?" "${BACKUPS:-on}" \
    on "Yes (vzdump, snapshot mode)" off "No"
  if [ "$BACKUPS" = on ]; then
    ui_input BACKUP_TIME "Backup time (HH:MM)" "${BACKUP_TIME:-02:30}"
    ui_input KEEP_BACKUPS "How many backups to keep per guest" "${KEEP_BACKUPS:-3}"
  fi
  ui_input VMID_RANGE "VMIDs for the VMs the agent creates (from-to)" "${VMID_MIN:-300}-${VMID_MAX:-399}"
  VMID_MIN="${VMID_RANGE%-*}"; VMID_MAX="${VMID_RANGE#*-}"
}

feature_fits() {   # feature_fits NAME: can this extra work with the chosen AI and sign-in? (sets DESC)
  DESC=""; NEEDS=""; NEEDS_AUTH=""; . "$REPO/tools/agent/features/$1/feature.conf"
  { [ -z "$NEEDS" ] || [ "$AI" = both ] || [ "$AI" = "$NEEDS" ]; } && { [ -z "$NEEDS_AUTH" ] || [ "$AUTH" = "$NEEDS_AUTH" ]; }
}

describe() {
  local pm; case "$PERMS" in guarded) pm="works on its own, asks for: ${SAFEGUARDS:-nothing}";; ask) pm="asks before every change";;
    readonly) pm="look only";; full) pm="never asks";; esac
  printf '%s\n' "AI:          $AI$( [ "$AI" = both ] && echo ", 'lab' opens $PRIMARY"), sign-in: $( [ "$AUTH" = apikey ] && echo 'API key' || echo subscription)" \
    "Permissions: $PERMS ($pm)" \
    "Proxmox:     $( [ "$PVE_ACCESS" = pool ] && echo "own VMs in pool 'agent' (VMIDs $VMID_MIN-$VMID_MAX), read-only elsewhere" || echo 'read-only')" \
    "Extras:      ${FEATURES:-none}$( [ -n "${NOTES_GIT_REMOTE:-}" ] && echo " (notes -> $NOTES_GIT_REMOTE)")" \
    "Backups:     $( [ "$BACKUPS" = on ] && echo "nightly $BACKUP_TIME, keep $KEEP_BACKUPS" || echo off)"
}

check_choices() {
  [[ "$AI" =~ ^(both|claude|codex)$ ]] || die "AI=$AI" "AI=both|claude|codex"
  [[ "$PRIMARY" =~ ^(claude|codex)$ ]] || die "PRIMARY=$PRIMARY" "PRIMARY=claude|codex"
  [ "$AI" = both ] || PRIMARY="$AI"
  [[ "$AUTH" =~ ^(subscription|apikey)$ ]] || die "AUTH=$AUTH" "AUTH=subscription|apikey"
  [[ "$PERMS" =~ ^(guarded|ask|readonly|full)$ ]] || die "PERMS=$PERMS" "PERMS=guarded|ask|readonly|full"
  [[ "$PVE_ACCESS" =~ ^(pool|readonly)$ ]] || die "PVE_ACCESS=$PVE_ACCESS" "PVE_ACCESS=pool|readonly"
  [ "$PERMS" != readonly ] || PVE_ACCESS=readonly
  [[ "$SAFEGUARDS" =~ ^((destructive|exposure|secrets)(,(destructive|exposure|secrets))*)?$ ]] || die "SAFEGUARDS=$SAFEGUARDS" "comma list of destructive,exposure,secrets"
  local f keep=""   # an extra that cannot work with this AI / sign-in is left out, the rest stays
  [ "$FEATURES" != none ] || FEATURES=""
  for f in ${FEATURES//,/ }; do [ -r "$REPO/tools/agent/features/$f/feature.conf" ] || die "unknown extra '$f'" "extras: $ALL_FEATURES"
    if feature_fits "$f"; then keep+="$f,"; else info "extra '$f' left out (needs${NEEDS:+ AI $NEEDS}${NEEDS_AUTH:+ sign-in $NEEDS_AUTH})"; fi; done
  FEATURES="${keep%,}"
  [[ "$BACKUPS" =~ ^(on|off)$ ]] || die "BACKUPS=$BACKUPS" "BACKUPS=on|off"
  [[ "$BACKUP_TIME" =~ ^([01][0-9]|2[0-3]):[0-5][0-9]$ ]] || die "BACKUP_TIME=$BACKUP_TIME" "HH:MM, e.g. 02:30"
  [[ "$KEEP_BACKUPS" =~ ^[1-9][0-9]?$ ]] || die "KEEP_BACKUPS=$KEEP_BACKUPS" "a number 1-99"
  [[ "$VMID_MIN$VMID_MAX" =~ ^[0-9]+$ ]] && [ "$VMID_MIN" -ge 100 ] && [ "$VMID_MIN" -le "$VMID_MAX" ] \
    || die "VMID range $VMID_MIN-$VMID_MAX" "e.g. 300-399"
}

choices() {   # fills every choice: env > saved > preset; asks when configuring interactively
  local k asked=0 p="${PRESET_ARG:-${PRESET:-${SAVED[PRESET]:-}}}"
  # what the last run chose (configure applies only the difference)
  declare -gA OLD=(); for k in $CHOICE_KEYS; do [ -z "${SAVED[$k]+x}" ] || OLD[$k]="${SAVED[$k]}"; done
  # env wins, then the saved answer (an explicit --preset replaces saved answers), then the preset
  local -A have=(); for k in $CHOICE_KEYS; do
    if [ -n "${!k+x}" ]; then have[$k]="${!k}"; elif [ -z "$PRESET_ARG" ] && [ -n "${SAVED[$k]+x}" ]; then have[$k]="${SAVED[$k]}"; fi; done
  preset "${p:-recommended}"
  BACKUP_TIME=02:30 KEEP_BACKUPS=3 VMID_MIN=300 VMID_MAX=399 NOTES_GIT_REMOTE=""
  for k in "${!have[@]}"; do printf -v "$k" '%s' "${have[$k]}"; done
  PRESET="${p:-recommended}"
  if [ "$HAVE_TTY" = 1 ] && { [ "$MODE" = configure ] || { [ "$MODE" = install ] && [ -z "${SAVED[PRESET]:-}" ] && [ -z "$PRESET_ARG" ]; }; }; then
    while :; do
      ui_menu PRESET "How do you want the agent set up? Enter takes the recommended setup. (Change it any time: configure)" "$PRESET" \
        recommended "Recommended: Claude + Codex, works on its own, asks before risky things" \
        cautious    "Cautious: Claude only, asks before every change" \
        lookonly    "Look only: Claude investigates and advises, changes nothing" \
        minimal     "Minimal: Claude only, no extras, no backups" \
        custom      "Custom: choose everything (AI, sign-in, permissions, safeguards, extras, backups)"
      if [ "$PRESET" = custom ]; then ask_custom; else preset "$PRESET"; fi
      check_choices
      ui_yesno "These settings will be used:

$(describe)

Agent VM size, addresses and other details come next (Enter takes the default).
Change any of this later: configure" && break
    done
    asked=1
  fi
  check_choices
  for k in $CHOICE_KEYS; do save "$k" "${!k}"; done
  [ "$asked" = 1 ] || { info "setup: $PRESET (configure to change)"; describe | while IFS= read -r k; do say "      $k"; done; }
}

# configure: which steps does the difference between the old and the new choices need? -> TODO, CHANGED_KEYS
changed_steps() {
  local k; declare -gA CH=(); CHANGED_KEYS=(); TODO=()
  for k in $CHOICE_KEYS; do [ "$k" = PRESET ] && continue
    if [ "${OLD[$k]-<unset>}" != "${!k}" ]; then CH[$k]=1; CHANGED_KEYS+=("$k"); fi; done
  ch() { local x; for x in "$@"; do [ -z "${CH[$x]:-}" ] || return 0; done; return 1; }
  if ch PVE_ACCESS; then TODO+=(permissions); fi
  if ch AI AUTH PRIMARY PERMS SAFEGUARDS PVE_ACCESS FEATURES NOTES_GIT_REMOTE; then TODO+=(copy_tools); fi
  if ch AI; then TODO+=(install_clis); fi
  if ch VMID_MIN VMID_MAX; then TODO+=(vm_env); fi
  if ch AI AUTH; then TODO+=(logins); fi
  if ch AI AUTH PRIMARY PERMS SAFEGUARDS PVE_ACCESS FEATURES NOTES_GIT_REMOTE; then TODO+=(workspace); fi
  if ch BACKUPS BACKUP_TIME KEEP_BACKUPS; then TODO+=(backup_jobs); fi
  if ch FEATURES AI AUTH PRIMARY PERMS; then TODO+=(dashboard); fi
  return 0
}

agent_conf() {   # the VM's copy of the choices (no secrets)
  printf '%s\n' "# written by install-agent.sh: the setup choices (change: install-agent.sh configure)" \
    "AI=$AI" "PRIMARY=$PRIMARY" "AUTH=$AUTH" "PERMS=$PERMS" "SAFEGUARDS=$SAFEGUARDS" "PVE_ACCESS=$PVE_ACCESS" \
    "FEATURES=$FEATURES" "NOTES_GIT_REMOTE=$NOTES_GIT_REMOTE" "AGENT_VMID=$AGENT_VMID"
}

# Sourced by test-installer.sh. Scenarios for: each command (it runs only its own steps), each wizard choice (the
# questions are answered from a file, like a person at the terminal), and each extra (on alone, and all off).
# Uses run / runi / has / hasnt / scenario / reuse_fixture from test-installer.sh.

only() {   # only WORD...: of all the things a full setup does, only these may show up in the calls
  local all="pve-agent-setup.sh pve-make-template.sh pve-create-agent-vm.sh tar_-xzf vm-install-clis.sh tools/agent/setup.sh vm-apikey.sh /cluster/backup --all_</dev/null cat_>_~/.config/labagent/env cat_>_~/.config/labagent/token labradoor.key pct_exec" w x keep
  for w in $all; do keep=0; for x in "$@"; do [ "$x" = "$w" ] && keep=1; done
    if [ "$keep" = 1 ]; then has calls "${w//_/ }" || return 1; else hasnt calls "${w//_/ }" || return 1; fi; done; }
installed() {   # an existing install with saved choices (a full run first), then a clean call log
  reuse_fixture; run setup 0 "$@" || return 1; : > "$D/calls"; rm -f "$D/out"; }
conf() { has fix/agent.conf "$1"; }

# ===== commands =====
t_c_check_ok() { installed || return 1
  run check 0 MODE_ARG=check || return 1
  [ ! -s "$D/out" ] || { echo "    check printed something although all passed:"; sed 's/^/    | /' "$D/out"; return 1; }
  only "--all_</dev/null"; }
t_c_check_fail() { installed || return 1; touch "$D/fix/check-fails"
  run check 1 MODE_ARG=check || return 1
  has out "agent check failed" && has out "FAIL  guard hook: stub failure" && hasnt out "ok    Proxmox API" && hasnt out "[1/" && only "--all_</dev/null"; }
t_c_check_verbose() { installed || return 1
  run check 0 MODE_ARG="check -v" || return 1
  has out "[4/4] Checks" && has out "all checks passed"; }
t_c_quick() { installed || return 1
  run quick 0 MODE_ARG=quick || return 1
  has out "[5/5]" && has out "scripts and lab updated on VM 200" && only tar_-xzf tools/agent/setup.sh && has labradoor-agent "install-agent.sh"; }
t_c_update() { installed || return 1
  run update 0 MODE_ARG=update LABAGENT_REEXEC=1 || return 1
  has calls "UPDATE=1 CLIS=both bash" && has out "CLIs on VM 200: Claude Code 2.1.326, Codex 0.164.0" && only tar_-xzf vm-install-clis.sh; }
t_c_allow() { installed || return 1
  run allow 0 MODE_ARG="allow 167" || return 1
  has calls "pct exec 167 -- env K=ssh-ed25519 AAAAtest labagent@vm sh -c" && has fix/guests-file "167 media 10.20.30.167 root" \
    && has state/install.conf "ALLOW_GUESTS=167" && hasnt state/install.conf "ALLOW_GUESTS=167," && has out "[4/4] Access to existing guests" && has out "guest access: 167." && only pct_exec || return 1
  : > "$D/calls"; run allow 0 MODE_ARG="allow downloads" || return 1          # a second guest, by name: added, 167 stays
  has state/install.conf "ALLOW_GUESTS=167,168" && has fix/guests-file "168 downloads" && has fix/guests-file "167 media" || return 1
  : > "$D/calls"; run allow 0 MODE_ARG=allow || return 1                      # no argument: lists, changes nothing
  has out "the agent can log in to: 167,168" && hasnt calls "pct exec" || return 1
  : > "$D/calls"; run allow 0 MODE_ARG="--allow=168" || return 1              # exact list: 167 is taken back
  has state/install.conf "ALLOW_GUESTS=168" && has calls "pct exec 167 -- env K= sh -c [ -f /root/.ssh/authorized_keys ] && sed" || return 1
  : > "$D/calls"; run allow 0 MODE_ARG="allow none" || return 1
  has state/install.conf "ALLOW_GUESTS=none" && has calls "pct exec 168 -- env K= sh -c" && only pct_exec; }
t_c_allow_bad() { installed || return 1
  run allow 2 MODE_ARG="allow 16;7" || return 1; has out "allow ID,ID"; }
t_c_rotate() { installed || return 1
  run rotate 0 MODE_ARG=rotate-token || return 1
  has calls "pve-agent-setup.sh VMID= REBUILD= ROTATE=1 TOKEN_ONLY=1" && has fix/pushed-token "labagent@pve!lab=secret" \
    && [ ! -e "$D/fix/new-token" ] && hasnt state/install.log "=secret" && has out "[4/4] Proxmox API token" \
    && only pve-agent-setup.sh "cat_>_~/.config/labagent/token"; }
t_c_noinstall() {   # every command except the plain run refuses to create things
  res "${EXISTING[@]}" > "$D/fix/resources.json"; local m
  for m in check quick update "allow 167" rotate-token configure; do
    rm -rf "$D/state"; run x 1 MODE_ARG="$m" LABAGENT_REEXEC=1 || return 1; has out "no agent VM found" && hasnt calls "pve-create-agent-vm.sh" || return 1; done; }
t_c_configure_same() { installed || return 1
  run configure 0 MODE_ARG=configure || return 1
  has out "nothing changed" && [ ! -s "$D/calls" ] || { echo "    configure without a change did something:"; sed 's/^/    | /' "$D/calls" | head; return 1; }; }
t_c_configure_perms() { installed || return 1
  run configure 0 MODE_ARG=configure PERMS=ask || return 1
  has out "applied: PERMS" && conf "PERMS=ask" && only tar_-xzf tools/agent/setup.sh; }
t_c_configure_backups() { installed || return 1
  echo '[{"comment":"labradoor-agent: agent VM 200","id":"backup-a","prune-backups":"keep-last=3","schedule":"02:30"},{"comment":"mine","id":"x"}]' > "$D/fix/backup.json"
  run configure 0 MODE_ARG=configure BACKUPS=off || return 1
  has calls "set /cluster/backup/backup-a --enabled 0" && hasnt calls "/cluster/backup/x" && has out "applied: BACKUPS" && only /cluster/backup || return 1
  echo '[{"comment":"labradoor-agent: agent VM 200","id":"backup-a","prune-backups":"keep-last=3","schedule":"02:30","enabled":0}]' > "$D/fix/backup.json"
  : > "$D/calls"; run configure 0 MODE_ARG=configure BACKUPS=on BACKUP_TIME=04:00 KEEP_BACKUPS=5 || return 1
  has calls "set /cluster/backup/backup-a --prune-backups keep-last=5 --enabled 1 --schedule 04:00" && only /cluster/backup; }
t_c_configure_pve() { installed || return 1
  run configure 0 MODE_ARG=configure PVE_ACCESS=readonly || return 1
  has calls "pve-agent-setup.sh VMID= REBUILD= ROTATE=0 TOKEN_ONLY= ACCESS=readonly" && conf "PVE_ACCESS=readonly" && only pve-agent-setup.sh tar_-xzf tools/agent/setup.sh; }
# a full run that widens Proxmox access: the VM gets the new choices BEFORE its token is checked against them
t_c_full_changes_access() { installed PVE_ACCESS=readonly || return 1
  run full 0 PVE_ACCESS=pool || return 1
  local c t; c="$(grep -n 'cat > ~/.config/labagent/agent.conf' "$D/calls" | head -1 | cut -d: -f1)"; t="$(grep -n -- '--token </dev/null' "$D/calls" | head -1 | cut -d: -f1)"
  [ -n "$c" ] && [ -n "$t" ] && [ "$c" -lt "$t" ] || { echo "    agent.conf (line ${c:-none}) must be written before the token check (line ${t:-none})"; return 1; }
  conf "PVE_ACCESS=pool" && hasnt calls "ROTATE=1"; }
t_c_configure_ai() { installed || return 1
  run configure 0 MODE_ARG=configure AI=codex || return 1
  has calls "CLIS=codex bash" && conf "AI=codex" && conf "PRIMARY=codex" && hasnt fix/agent.conf "advisor" && hasnt fix/agent.conf "app" \
    && only tar_-xzf vm-install-clis.sh tools/agent/setup.sh vm-apikey.sh; }
t_c_configure_vmids() { installed || return 1
  run configure 0 MODE_ARG=configure VMID_MIN=500 VMID_MAX=520 || return 1
  has out "applied: VMID_MIN VMID_MAX" && only "cat_>_~/.config/labagent/env"; }
t_c_configure_preset() { installed || return 1
  run configure 0 MODE_ARG="configure --preset=minimal" || return 1
  conf "AI=claude" && conf "FEATURES=" && hasnt fix/agent.conf "FEATURES=a" && has state/install.conf "BACKUPS=off" && has state/install.conf "PRESET=minimal"; }
for t in check_ok check_fail check_verbose quick update allow allow_bad rotate noinstall configure_same configure_perms \
  configure_backups configure_pve full_changes_access configure_ai configure_vmids configure_preset; do scenario "cmd_$t" "t_c_$t"; done

# ===== sign-in: subscription or API key =====
t_a_apikey_file() { reuse_fixture; printf 'sk-ant-test-0001\n' > "$D/fix/akey"; printf 'sk-oai-test-0002\n' > "$D/fix/okey"
  run apikey 0 AUTH=apikey ANTHROPIC_API_KEY_FILE="$D/fix/akey" OPENAI_API_KEY_FILE="$D/fix/okey" || return 1
  has fix/apikey-claude "sk-ant-test-0001" && has fix/apikey-codex "sk-oai-test-0002" && conf "AUTH=apikey" \
    && hasnt state/install.log "sk-ant-test" && hasnt out "sk-ant-test" && hasnt calls "sk-ant-test" && hasnt out "sk-oai-test" \
    && hasnt fix/agent.conf "app" && has out "extra 'app' left out" && has state/install.conf "AUTH=apikey" && hasnt state/install.conf "sk-"; }
t_a_apikey_kept() { reuse_fixture   # a working key on the VM is kept: nothing asked, nothing pushed
  run apikey 0 AUTH=apikey || return 1
  has out "Claude Code: API key works (kept)" && hasnt calls "vm-apikey.sh claude set"; }
t_a_apikey_missing() { reuse_fixture; touch "$D/fix/claude-fails"   # no key and nobody to ask: a warning, the rest still installs
  run apikey 0 AUTH=apikey AI=claude || return 1
  has out "Claude Code has no API key yet" && has calls "setup.sh" && hasnt calls "vm-apikey.sh claude set"; }
t_a_switch_back() { installed AUTH=apikey || return 1
  run configure 0 MODE_ARG=configure AUTH=subscription || return 1
  has calls "vm-apikey.sh claude clear" && conf "AUTH=subscription" && has out "applied: AUTH"; }
t_a_typed() { reuse_fixture; touch "$D/fix/claude-fails"   # typed at the hidden prompt (custom: Claude only, API key)
  runi typed 0 '5\n2\n2\n1\n\n\n\n\nn\nn\nn\nn\n2\n\n\n\n\nsk-ant-typed-0003\n' || return 1
  has fix/apikey-claude "sk-ant-typed-0003" && hasnt state/install.log "sk-ant-typed" && hasnt out "sk-ant-typed" && conf "AUTH=apikey"; }
for t in apikey_file apikey_kept apikey_missing switch_back typed; do scenario "auth_$t" "t_a_$t"; done

# ===== wizard: presets (Enter = recommended) and every custom question =====
t_w_enter() { reuse_fixture
  runi enter 0 '\n\n' || return 1
  conf "AI=both" && conf "PRIMARY=claude" && conf "AUTH=subscription" && conf "PERMS=guarded" && conf "SAFEGUARDS=destructive,exposure,secrets" \
    && conf "PVE_ACCESS=pool" && conf "FEATURES=app,advisor,designer,problemlog,labradoor" && has state/install.conf "PRESET=recommended" \
    && has state/install.conf "BACKUPS=on" && has calls "create /cluster/backup"; }
t_w_cautious() { reuse_fixture; runi p 0 '2\n\n' || return 1
  conf "AI=claude" && conf "PERMS=ask" && conf "FEATURES=problemlog,labradoor" && has calls "CLIS=claude bash"; }
t_w_lookonly() { reuse_fixture; runi p 0 '3\n\n' || return 1
  conf "PERMS=readonly" && conf "PVE_ACCESS=readonly" && has calls "ACCESS=readonly"; }
t_w_minimal() { reuse_fixture; runi p 0 '4\n\n' || return 1
  conf "AI=claude" && conf "FEATURES=" && hasnt fix/agent.conf "FEATURES=p" && has state/install.conf "BACKUPS=off" && hasnt calls "create /cluster/backup"; }
t_w_again() { reuse_fixture; runi p 0 '1\nn\n2\n\n' || return 1   # "no" at the summary: the menu comes back
  conf "PERMS=ask" && has state/install.conf "PRESET=cautious"; }
# custom, Codex only + look only: no safeguard and no Proxmox question; extras offered: problemlog notesgit uplink labradoor
t_w_codex_readonly() { reuse_fixture
  runi c 0 '5\n3\n1\n3\nn\nn\nn\nn\n2\n\n\n' || return 1
  conf "AI=codex" && conf "PRIMARY=codex" && conf "PERMS=readonly" && conf "PVE_ACCESS=readonly" && conf "FEATURES=" \
    && has calls "CLIS=codex bash" && has calls "ACCESS=readonly" && has state/install.conf "BACKUPS=off" && has state/install.conf "PRESET=custom"; }
# custom, Claude only + ask: two of three safeguards, own pool, extras app problemlog notesgit uplink (not labradoor),
# a notes remote, backups at 03:15 keeping 5, VMIDs 400-449
t_w_claude_ask() { reuse_fixture
  runi c 0 '5\n2\n1\n2\ny\nn\ny\n1\ny\ny\ny\ny\nn\ngit@example.com:me/notes.git\n1\n03:15\n5\n400-449\n\n' || return 1
  conf "AI=claude" && conf "PERMS=ask" && conf "SAFEGUARDS=destructive,secrets" && conf "PVE_ACCESS=pool" \
    && conf "FEATURES=app,problemlog,notesgit,uplink" && conf "NOTES_GIT_REMOTE=git@example.com:me/notes.git" \
    && has state/install.conf "BACKUP_TIME=03:15" && has state/install.conf "KEEP_BACKUPS=5" && has state/install.conf "VMID_MIN=400" \
    && has state/install.conf "VMID_MAX=449" && has calls "--schedule 03:15" && has calls "keep-last=5"; }
# custom, both with Codex as the worker, never asks, Proxmox read-only, extras advisor + designer only
t_w_both_codex_full() { reuse_fixture
  runi c 0 '5\n1\n2\n1\n4\n2\nn\ny\ny\nn\nn\nn\nn\n2\n\n\n' || return 1
  conf "AI=both" && conf "PRIMARY=codex" && conf "PERMS=full" && conf "PVE_ACCESS=readonly" && conf "FEATURES=advisor,designer" && has calls "CLIS=both bash"; }
# a saved custom setup survives a plain re-run (no questions again, nothing falls back to the preset)
t_w_custom_rerun() { reuse_fixture
  runi c 0 '5\n3\n1\n3\nn\nn\nn\nn\n2\n\n\n' || return 1
  : > "$D/calls"; run again 0 || return 1
  conf "AI=codex" && conf "FEATURES=" && hasnt fix/agent.conf "FEATURES=a" && has state/install.conf "BACKUPS=off"; }
t_w_bad() { reuse_fixture; run bad 1 PERMS=sometimes || return 1; has out "PERMS=guarded|ask|readonly|full"; }
for t in enter cautious lookonly minimal again codex_readonly claude_ask both_codex_full custom_rerun bad; do scenario "wizard_$t" "t_w_$t"; done

# ===== Labradoor module link (extra "labradoor") =====
t_l_link() { reuse_fixture; touch "$D/fix/labradoor-ct" "$D/fix/labradoor-module"
  run link 0 || return 1
  has calls "pct exec 100 -- lab-admin keygen agent" && hasnt calls "--force" && has calls "pct exec 100 -- lab-admin config agent url=http://10.20.30.203:8377" \
    && has calls "pct exec 100 -- systemctl restart lab" && [ "$(wc -c < "$D/fix/module-key")" = 65 ] && hasnt out "0000000007" \
    && hasnt state/install.log "0000000007" && hasnt calls "0000000007" && has out "shows the agent" || return 1
  has calls "pct exec 100 -- lab-admin keygen agent (umask 0022)" || return 1   # never the installer's own 077 in the container
  : > "$D/calls"; run again 0 || return 1          # a second run keeps the existing key
  hasnt calls "lab-admin keygen" && has out "shows the agent"; }
t_l_refused() { reuse_fixture; touch "$D/fix/labradoor-ct" "$D/fix/labradoor-module"   # the VM refuses the signed request: said, not hidden
  run link 0 STATUS_CODE=401 || return 1; has out "refuses container 100's signed request (401)"; }
t_l_unreadable() { reuse_fixture; touch "$D/fix/labradoor-ct" "$D/fix/labradoor-module" "$D/fix/key-unreadable"   # a key the gateway cannot read is repaired
  run link 0 || return 1; has calls "pct exec 100 -- chmod 640 /etc/lab/keys/agent.key"; }
t_l_oldrelease() { reuse_fixture; touch "$D/fix/labradoor-ct"   # a Labradoor without the module: left alone
  run link 0 || return 1
  has out "has no module 'agent'" && hasnt calls "lab-admin keygen" && hasnt calls "systemctl restart lab"; }
t_l_none() { reuse_fixture; run link 0 || return 1; has out "no running Labradoor container" && hasnt calls "lab-admin"; }
t_l_off() { reuse_fixture; touch "$D/fix/labradoor-ct" "$D/fix/labradoor-module"
  run link 0 FEATURES=problemlog || return 1; has out "extra 'labradoor' is off" && hasnt calls "lab-admin"; }
for t in link refused unreadable oldrelease none off; do scenario "labradoor_$t" "t_l_$t"; done

# ===== extras: the real tools/agent/setup.sh in a throw-away home, each extra alone, all of them, none =====
setup_run() {   # setup_run "KEY=value ..." -> runs setup.sh with that agent.conf; systemctl is a stub (no user session)
  local h="$D/home"; rm -rf "$h"; mkdir -p "$h/.config/labagent" "$D/sbin"
  printf '#!/bin/sh\necho "systemctl $*" >> "%s/calls"\nexit 1\n' "$D" > "$D/sbin/systemctl"; chmod +x "$D/sbin/systemctl"
  printf '%s\n' $1 > "$h/.config/labagent/agent.conf"
  ( env -i HOME="$h" PATH="$D/sbin:/usr/local/bin:/usr/bin:/bin" bash "$REPO/tools/agent/setup.sh" ) > "$D/out" 2>&1 \
    || { echo "    setup.sh failed with: $1"; tail -8 "$D/out" | sed 's/^/    | /'; return 1; }
}
t_x_each() { local f h="$D/home" base="AI=both PRIMARY=claude AUTH=subscription PERMS=guarded SAFEGUARDS=destructive,exposure,secrets PVE_ACCESS=pool"
  for f in "" app advisor designer problemlog notesgit uplink labradoor app,advisor,designer,problemlog,notesgit,uplink,labradoor; do
    setup_run "$base FEATURES=$f" || return 1
    [ -s "$h/lab/CLAUDE.md" ] && [ -s "$h/lab/AGENTS.md" ] && [ -x "$h/.local/bin/lab" ] && [ -x "$h/.local/bin/pve-new-vm" ] \
      && [ -s "$h/lab/.claude/settings.json" ] && has out "guard selftest: 36 cases, 0 failed" || { echo "    workspace incomplete with FEATURES=$f"; return 1; }
    case ",$f," in *,advisor,*|*,designer,*) [ -x "$h/.local/bin/ask-codex" ] || { echo "    ask-codex missing ($f)"; return 1; };;
      *) [ ! -e "$h/.local/bin/ask-codex" ] || { echo "    ask-codex installed without advisor/designer ($f)"; return 1; };; esac
    case ",$f," in *,problemlog,*) grep -q '^## Problem log' "$h/lab/CLAUDE.md" || { echo "    no problem log section ($f)"; return 1; };;
      *) ! grep -q '^## Problem log' "$h/lab/CLAUDE.md" || { echo "    problem log section without the extra ($f)"; return 1; };; esac
    case ",$f," in *,uplink,*) [ -x "$h/.local/bin/uplink-monitor" ] || return 1;; *) [ ! -e "$h/.local/bin/uplink-monitor" ] || return 1;; esac
    case ",$f," in *,notesgit,*) [ -x "$h/.local/bin/lab-autobackup" ] || return 1;; *) [ ! -e "$h/.local/bin/lab-autobackup" ] || return 1;; esac
  done; }
t_x_modes() { local h="$D/home" j="import json,sys; s=json.load(open(sys.argv[1]))"
  setup_run "AI=claude PRIMARY=claude AUTH=subscription PERMS=ask SAFEGUARDS=destructive PVE_ACCESS=pool FEATURES=" || return 1
  [ ! -e "$h/lab/AGENTS.md" ] && python3 -c "$j; assert 'Bash' not in s['permissions']['allow'] and s['permissions']['defaultMode']=='default' and 'hooks' in s" "$h/lab/.claude/settings.json" \
    && grep -q '"safeguards": \["destructive"\]' "$h/lab/.claude/guard.json" || { echo "    ask mode wrong"; return 1; }
  setup_run "AI=codex PRIMARY=codex AUTH=subscription PERMS=readonly SAFEGUARDS=destructive,exposure,secrets PVE_ACCESS=readonly FEATURES=problemlog" || return 1
  [ ! -e "$h/lab/CLAUDE.md" ] && [ ! -e "$h/lab/.claude/settings.json" ] && [ ! -e "$h/.local/bin/pve-new-vm" ] && grep -q 'read-only' "$h/lab/AGENTS.md" \
    && ! grep -q 'pve-new-vm' "$h/lab/AGENTS.md" || { echo "    codex read-only wrong"; return 1; }
  setup_run "AI=both PRIMARY=claude AUTH=apikey PERMS=full SAFEGUARDS=destructive,exposure,secrets PVE_ACCESS=pool FEATURES=app,advisor" || return 1
  python3 -c "$j; assert 'hooks' not in s" "$h/lab/.claude/settings.json" && hasnt calls "lab-app" && has out "features: advisor" || { echo "    full/apikey wrong"; return 1; }
  setup_run "AI=claude PRIMARY=claude AUTH=subscription PERMS=guarded SAFEGUARDS= PVE_ACCESS=pool FEATURES=" || return 1
  python3 -c "$j; assert 'hooks' not in s and 'Bash' in s['permissions']['allow']" "$h/lab/.claude/settings.json" || { echo "    no-safeguards wrong"; return 1; }; }
t_x_off_again() { local h="$D/home"   # an extra switched off later is removed again (same home, two runs)
  local base="AI=both PRIMARY=claude AUTH=subscription PERMS=guarded SAFEGUARDS=destructive,exposure,secrets PVE_ACCESS=pool"
  setup_run "$base FEATURES=advisor" || return 1; [ -x "$h/.local/bin/ask-codex" ] || return 1
  printf '%s\n' $base FEATURES= > "$h/.config/labagent/agent.conf"
  ( env -i HOME="$h" PATH="$D/sbin:/usr/local/bin:/usr/bin:/bin" bash "$REPO/tools/agent/setup.sh" ) > "$D/out" 2>&1 || return 1
  [ ! -e "$h/.local/bin/ask-codex" ] && ! grep -q 'ask-codex' "$h/lab/CLAUDE.md"; }
for t in each modes off_again; do scenario "extras_$t" "t_x_$t"; done

# ===== the status page of the Labradoor extra: signed requests only =====
t_s_status() { ( cd "$REPO" && python3 -m unittest -q tests.test_agent ) > "$D/out" 2>&1 || { tail -15 "$D/out" | sed 's/^/    | /'; return 1; }; }
scenario status_service t_s_status

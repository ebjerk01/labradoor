#!/usr/bin/env bash
# Labradoor AI agent (optional add-on): Claude Code and/or Codex in a VM of their own, with a guard hook, the `lab`
# command and their own Proxmox token. Run as root on the Proxmox VE host. Labradoor's install.sh offers it
# ("Add the AI agent?"); it also runs on its own from a clone of the repository. Each command does only its own steps:
#
#   bash install-agent.sh                full setup (first run: a short wizard), or resume / repair
#   bash install-agent.sh configure      the wizard again, then only what changed is applied
#   bash install-agent.sh check          read-only checks; prints nothing when everything is fine (-v: every line)
#   bash install-agent.sh quick          copy the scripts and the lab command to the agent VM (seconds)
#   bash install-agent.sh update         update the CLIs to tools/install/versions.env (git pull first in a clone)
#   bash install-agent.sh allow 167,168  let the agent log in (ssh, root) to these existing guests (id or name);
#                                        Proxmox stays read-only for them. `allow none` takes all access back,
#                                        `allow` lists it, --allow=167,168 sets the list to exactly these.
#   bash install-agent.sh rotate-token   replace the agent's Proxmox token
#   --preset=recommended|cautious|lookonly|minimal   setup without questions (with -y, or no terminal: recommended)
#   --config=FILE                        answers from a file (KEY=value lines, same keys as install.conf)
#   --full-test                          full setup plus the dev test that creates and deletes test guests
#   -y / YES=1                           take detected defaults, ask nothing        -v  check: show every line
# Answers can be preset: AGENT_VMID AGENT_NAME AGENT_USER AGENT_IP(dhcp|a.b.c.d/nn) AGENT_GW AGENT_DNS AGENT_CORES
# AGENT_MEM(MB) AGENT_DISK(GB) STORAGE BRIDGE SNIP TEMPLATE_VMID SSH_PUBKEYS(file), and the setup choices: AI PRIMARY
# AUTH PERMS SAFEGUARDS PVE_ACCESS FEATURES NOTES_GIT_REMOTE BACKUPS BACKUP_TIME KEEP_BACKUPS VMID_MIN VMID_MAX.
# AUTH=apikey reads the keys from ANTHROPIC_API_KEY_FILE / OPENAI_API_KEY_FILE (or asks, hidden). Answers are saved
# in /root/.labradoor-agent/install.conf (no secrets) and reused on the next run. Details: docs/agent.md
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
T="${TOOLS_DIR:-$REPO/tools/install}"                 # TOOLS_DIR / PVE_ETC / LABAGENT_STATE: for tools/dev/test-installer.sh
PVE_ETC="${PVE_ETC:-/etc/pve}"; STATE="${LABAGENT_STATE:-/root/.labradoor-agent}"
CONF="$STATE/install.conf"; LOG="$STATE/install.log"; KEY="$STATE/id_ed25519"; KH="$STATE/known_hosts"
TOKEN_OUT="${LABAGENT_TOKEN_OUT:-/root/labagent-token}"   # where pve-agent-setup.sh puts a NEW token secret
LAB_BIN_DIR="${LAB_BIN_DIR:-/usr/local/bin}"; RDIR='.local/share/labradoor-agent'                   # tools on the VM, relative to the user's home
MODE=install; FULLTEST=0; ROTATE=0; UPDATE_CLIS=0; YES="${YES:-0}"; PRESET_ARG=""; VERBOSE=0; ALLOW_OP=""
ARGS_ALL=("$@")
while [ $# -gt 0 ]; do a="$1"; shift; case "$a" in
  update|check|quick|configure) MODE="$a";;
  rotate-token|--rotate-token) MODE=rotate;;
  allow) MODE=allow; ALLOW_OP=add; ALLOW_ARG=""
         if [ $# -gt 0 ] && [[ "$1" != -* ]]; then ALLOW_ARG="$1"; shift; fi
         [ -n "$ALLOW_ARG" ] || ALLOW_OP=list
         [ "$ALLOW_ARG" != none ] || ALLOW_OP=set;;
  --allow=*) MODE=allow; ALLOW_OP=set; ALLOW_ARG="${a#--allow=}";;
  --preset=*) PRESET_ARG="${a#--preset=}";;
  --config=*) CFG="${a#--config=}"; [ -r "$CFG" ] || { echo "cannot read $CFG"; exit 2; }
              while IFS='=' read -r k v; do [[ "$k" =~ ^[A-Z_]+$ ]] && [ -z "${!k+x}" ] && export "$k=$v"; done < "$CFG";;
  --full-test) FULLTEST=1;; -v|--verbose) VERBOSE=1;;
  -y|--yes) YES=1;; -h|--help) sed -n '2,22p' "$0"; exit 0;;
  *) echo "unknown argument: $a (see --help)"; exit 2;; esac; done
if [ "$MODE" = allow ] && [ "$ALLOW_OP" != list ]; then
  [[ "$ALLOW_ARG" =~ ^(none|[A-Za-z0-9._-]+(,[A-Za-z0-9._-]+)*)$ ]] || { echo "allow ID,ID,... (ids or names), or allow none"; exit 2; }
fi
set -- "${ARGS_ALL[@]}"

# Right machine, right user: checked before anything is written. The usual mistake is running it in the agent VM.
if ! { command -v pveversion >/dev/null && [ -d "$PVE_ETC/nodes" ]; }; then
  echo "install-agent.sh runs on the Proxmox VE host, as root. This machine ($(hostname 2>/dev/null)) is not a Proxmox host."
  PVEHOST=""; [ -r "$HOME/.config/labagent/env" ] && PVEHOST="$(sed -n 's#^PVE_URL=https://\([^:/]*\).*#\1#p' "$HOME/.config/labagent/env")"
  if [ -d "$HOME/.local/share/labradoor-agent" ] || [ -r "$HOME/.config/labagent/env" ] || [ "$(hostname 2>/dev/null)" = labradoor-agent ]; then
    echo "It looks like the agent VM. The installer reaches this VM itself over ssh."; fi
  echo "On the Proxmox host:"
  echo "  ssh root@${PVEHOST:-<proxmox-host>}"
  echo "  labradoor-agent $*   # or: bash <where the repository is>/install-agent.sh $*"
  exit 1
fi
[ "$(id -u)" = 0 ] || { echo "install-agent.sh needs root on the Proxmox host: sudo -i, then bash $0 $*"; exit 1; }

umask 077; mkdir -p "$STATE"
exec 3>&1 4>&2                                        # 3/4: the real terminal (logins bypass the log)
exec > >(tee -a "$LOG") 2>&1
echo "=== $(date -Is) install-agent.sh $* (mode $MODE)" >> "$LOG"
# Questions come from the terminal. LABAGENT_TTY=FILE (tests) reads the answers from a file instead.
TTYDEV="${LABAGENT_TTY:-/dev/tty}"; HAVE_TTY=0
if [ "$YES" != 1 ] && { exec 5<"$TTYDEV"; } 2>/dev/null; then HAVE_TTY=1; fi

. "$REPO/tools/installer/lib.sh"
. "$REPO/tools/installer/wizard.sh"
for f in "$REPO"/tools/installer/steps/*.sh; do . "$f"; done

# ======================================================================================================
if [ "$MODE" = update ] && [ -z "${LABAGENT_REEXEC:-}" ] && git -C "$REPO" rev-parse --git-dir >/dev/null 2>&1; then
  CUR=update
  git -C "$REPO" pull --ff-only || die "git pull failed" "resolve local changes in $REPO"
  LABAGENT_REEXEC=1 exec bash "$REPO/install-agent.sh" "$@"   # the pulled copy does the rest
fi

# One list of steps per command; each step runs once, in this order.
case "$MODE" in
  install)   plan preflight choices permissions template agent_vm connect copy_tools install_clis vm_env token logins \
                  workspace guest_access backup_jobs dashboard validate; summary;;
  check)     plan preflight choices agent_vm connect validate; check_report;;
  quick)     plan preflight choices agent_vm connect copy_tools workspace
             done_line "scripts and lab updated on VM $AGENT_VMID";;
  update)    UPDATE_CLIS=1; plan preflight choices agent_vm connect copy_tools install_clis
             done_line "CLIs on VM $AGENT_VMID: $(cli_versions)";;
  allow)     plan preflight choices agent_vm connect guest_access
             done_line "guest access: ${ALLOW_GUESTS:-none}";;
  rotate)    ROTATE=1; plan preflight choices agent_vm connect token
             done_line "new Proxmox token in use on VM $AGENT_VMID";;
  configure) plan preflight choices
             changed_steps
             if [ ${#TODO[@]} = 0 ]; then done_line "nothing changed"
             else plan agent_vm connect "${TODO[@]}"; done_line "applied: ${CHANGED_KEYS[*]}"; fi;;
esac

#!/usr/bin/env bash
# Proxmox host, root. Normally run by install-agent.sh. ROTATE=1 replaces the token (the old one stops working).
# Safeguard 1 of the plan, enforced by Proxmox: the agent has full guest rights in pool `agent` and can READ
# everything else, but cannot stop, change or delete any guest outside the pool.
#   pool `agent`, user labagent@pve, role LabAgent on /pool/agent, PVEAuditor on / (read-only),
#   PVEDatastoreUser on the disk + template storage, PVESDNUser on the bridge (PVE 8+),
#   API token labagent@pve!lab (inherits the user's rights).
# ACCESS=readonly leaves out the pool role (the agent can only read). Safe to re-run: fills in what is missing, adds new privileges to the existing LabAgent role, and keeps an
# existing token (never regenerated; the secret is written to /root/labagent-token (0600) only when it is created,
# never printed). Undo: see the end of this file.
set -euo pipefail

STORAGE="${STORAGE:-local-lvm}"     # where agent guests' disks go
TSTORAGE="${TSTORAGE:-local}"       # where LXC templates live
BRIDGE="${BRIDGE:-vmbr0}"
POOL=agent USER=labagent@pve ROLE=LabAgent TOKEN=lab
OUT="${LABAGENT_TOKEN_OUT:-/root/labagent-token}"

. "$(dirname "$0")/pve-lib.sh"
need_pve_root
PVEVER="$(pveversion | sed -n 's#^pve-manager/\([0-9]*\).*#\1#p')"
echo "PVE major version: $PVEVER  storage=$STORAGE templates=$TSTORAGE bridge=$BRIDGE"

PRIVS="VM.Allocate VM.Audit VM.Config.CDROM VM.Config.CPU VM.Config.Cloudinit VM.Config.Disk VM.Config.HWType"
PRIVS="$PRIVS VM.Config.Memory VM.Config.Network VM.Config.Options VM.PowerMgmt VM.Snapshot VM.Snapshot.Rollback VM.Clone VM.Backup Pool.Audit"
# Reading a VM's IP through the guest agent: VM.GuestAgent.Audit on PVE 9, VM.Monitor before.
if [ "${PVEVER:-0}" -ge 9 ]; then PRIVS="$PRIVS VM.GuestAgent.Audit"; else PRIVS="$PRIVS VM.Monitor"; fi

exists() { pvesh get "$1" >/dev/null 2>&1; }
MARK="Labradoor AI agent (token only, no password)"
# TOKEN_ONLY=1 (install-agent.sh rotate-token): nothing but the token below is touched.
if [ "${TOKEN_ONLY:-0}" = 1 ]; then
  exists "/access/users/$USER" || { echo "user $USER does not exist yet: run install-agent.sh first"; exit 1; }
else
# Never adopt names that already exist for something else.
if exists "/access/users/$USER"; then
  [ "$(pvesh get "/access/users/$USER" --output-format json | perl -MJSON::PP -0777 -ne 'print decode_json($_)->{comment} // ""')" = "$MARK" ] \
    || { echo "user $USER exists but was not made by this script: aborting"; exit 1; }
else
  pveum user add "$USER" --comment "$MARK"
fi
if exists "/access/roles/$ROLE"; then
  HAVE="$(pvesh get "/access/roles/$ROLE" --output-format json | perl -MJSON::PP -0777 -ne '$j=decode_json($_); print join(" ", sort grep { $j->{$_} } keys %$j)')"
  # Only ever ADD privileges this script defines; a role with privileges outside the list is not ours: abort.
  EXTRA="$(comm -23 <(tr ' ' '\n' <<<"$HAVE" | sort -u) <(tr ' ' '\n' <<<"$PRIVS" | sort -u) | tr '\n' ' ')"
  [ -z "${EXTRA// /}" ] || { echo "role $ROLE has privileges this script never sets ($EXTRA): aborting"; exit 1; }
  MISSING="$(comm -13 <(tr ' ' '\n' <<<"$HAVE" | sort -u) <(tr ' ' '\n' <<<"$PRIVS" | sort -u) | tr '\n' ' ')"
  if [ -n "${MISSING// /}" ]; then echo "adding to role $ROLE: $MISSING"; pveum role modify "$ROLE" --privs "$(tr ' ' ',' <<<"$PRIVS")"; fi
else
  pveum role add "$ROLE" --privs "${PRIVS// /,}"
fi
if exists "/pools/$POOL"; then
  echo "pool $POOL exists: guests already in it become manageable by the agent:"; pvesh get "/pools/$POOL" --output-format json \
    | perl -MJSON::PP -0777 -ne '$j=decode_json($_); $j=$j->[0] if ref $j eq "ARRAY"; print "  $_->{id}\n" for @{$j->{members}||[]}'
else
  pveum pool add "$POOL" --comment "guests the Labradoor AI agent may manage"
fi

pveum acl modify / --users "$USER" --roles PVEAuditor
# ACCESS=readonly (setup: Proxmox access read-only): no LabAgent on the pool, and an earlier grant is taken back
if [ "${ACCESS:-pool}" = readonly ]; then
  # values through the environment: inside a Perl string "labagent@pve" would lose its "@pve" (read as an array)
  if pveum acl list --output-format json | P="/pool/$POOL" U="$USER" R="$ROLE" perl -MJSON::PP -0777 -ne 'exit !grep { $_->{path} eq $ENV{P} && $_->{ugid} eq $ENV{U} && $_->{roleid} eq $ENV{R} } @{decode_json($_)}'; then
    pveum acl delete "/pool/$POOL" --users "$USER" --roles "$ROLE"; echo "read-only: role $ROLE on pool $POOL removed"
  fi
else
  pveum acl modify "/pool/$POOL" --users "$USER" --roles "$ROLE"
fi
pveum acl modify "/storage/$STORAGE" --users "$USER" --roles PVEDatastoreUser
[ "$TSTORAGE" = "$STORAGE" ] || pveum acl modify "/storage/$TSTORAGE" --users "$USER" --roles PVEDatastoreUser
if [ "${PVEVER:-0}" -ge 8 ]; then
  pveum acl modify "/sdn/zones/localnetwork/$BRIDGE" --users "$USER" --roles PVESDNUser
fi
fi   # TOKEN_ONLY

if [ "${ROTATE:-0}" = 1 ] && exists "/access/users/$USER/token/$TOKEN"; then
  echo "rotating token $USER!$TOKEN"; pveum user token remove "$USER" "$TOKEN"
fi
if exists "/access/users/$USER/token/$TOKEN"; then
  echo "token $USER!$TOKEN exists: kept (secret is not stored here; ROTATE=1 replaces it)"
else
  umask 077
  pveum user token add "$USER" "$TOKEN" --privsep 0 --comment "labradoor ai agent" --output-format json \
    | perl -MJSON::PP -0777 -ne '$j=decode_json($_); print "$j->{\"full-tokenid\"}=$j->{value}\n"' > "$OUT"
  echo "new token written to $OUT (0600)"
  [ -n "${INSTALLER:-}" ] || echo "copy it to the agent VM (~/.config/labagent/token), then: shred -u $OUT"
fi
[ -z "${INSTALLER:-}" ] || exit 0   # the installer does the TLS setup and checks itself

echo
echo "TLS for the agent VM: copy the CA (public, not a secret) to ~/.config/labagent/pve-root-ca.pem:"
echo "  scp root@<this host>:/etc/pve/pve-root-ca.pem ~/.config/labagent/pve-root-ca.pem"
echo "PVE_URL must use one of the names in this node's certificate:"
openssl x509 -in /etc/pve/local/pve-ssl.pem -noout -ext subjectAltName 2>/dev/null | sed 's/^/  /' \
  || echo "  (could not read /etc/pve/local/pve-ssl.pem)"
echo
echo "Effective rights of $USER:"
pveum user permissions "$USER" | sed 's/^/  /'

# Undo everything:
#   pveum user token remove labagent@pve lab; pveum user delete labagent@pve
#   pveum acl delete / --users labagent@pve --roles PVEAuditor; pveum role delete LabAgent; pveum pool delete agent   (pool must be empty)

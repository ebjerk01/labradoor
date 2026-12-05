# nightly Proxmox backup jobs
# Sourced by install-agent.sh (needs lib.sh). 

backup_jobs() {
  step "Nightly backups"
  local st have
  have="$(pvesh get /cluster/backup --output-format json 2>/dev/null | perl -MJSON::PP -0777 -ne \
    'print join("\n", map { join("\t", $_->{comment} // "", $_->{id} // "", $_->{"prune-backups"} // "", $_->{enabled} // 1, $_->{schedule} // "") } @{decode_json($_)})' 2>/dev/null || true)"
  if [ "$BACKUPS" != on ]; then   # switched off: our own jobs (by their comment) are disabled, never deleted
    local row n=0
    while IFS= read -r row; do [[ "$row" == "labradoor-agent: "* ]] && [ "$(cut -f4 <<<"$row")" != 0 ] || continue
      pvesh set "/cluster/backup/$(cut -f2 <<<"$row")" --enabled 0 >/dev/null && n=$((n+1)); done <<<"$have"
    if [ "$n" -gt 0 ]; then ok "nightly backups off: $n job(s) disabled (kept in Datacenter > Backup; existing backups stay)"
    else info "nightly backups: off in the setup"; fi
    return 0
  fi
  st="$(pvesm status -content backup 2>/dev/null | awk 'NR>1 && $3=="active"{print $1}')"
  pick BACKUP_STORAGE "$st" "$(grep -x local <<<"$st" || head -1 <<<"$st")" "Storage for nightly backups ($(tr '\n' ' ' <<<"$st"))"
  [ -n "$BACKUP_STORAGE" ] || { warn "no storage allows backups: nightly backup not set up (enable 'VZDump backup file' on a storage)"; return 0; }
  bjob "labradoor-agent: agent VM $AGENT_VMID" --vmid "$AGENT_VMID"
  bjob "labradoor-agent: pool agent" --pool agent
  # Labradoor itself (upstream installer: container tagged "labradoor"), small, worth a nightly copy
  # every one on this node; not those in pool agent (already in the pool job)
  local lid; for lid in $(guests | awk -F'\t' -v n="$NODE" '$2=="lxc" && $7==n && $5!="agent" && $6 ~ /(^|;)labradoor(;|$)/ {print $1}'); do
    bjob "labradoor-agent: Labradoor CT $lid" --vmid "$lid"; done
}
bjob() {   # bjob COMMENT TARGET-ARGS...: create once, identified by its comment
  local c="$1" row id prune en sch set=(); shift
  row="$(awk -F'\t' -v c="$c" '$1==c' <<<"$have" | head -1)"
  if [ -n "$row" ]; then
    id="$(cut -f2 <<<"$row")"; prune="$(cut -f3 <<<"$row")"; en="$(cut -f4 <<<"$row")"; sch="$(cut -f5 <<<"$row")"
    # an existing job follows the setup: retention, time, and on again after it was switched off
    [ "$prune" = "keep-last=$KEEP_BACKUPS" ] || set+=(--prune-backups "keep-last=$KEEP_BACKUPS")
    [ "$en" != 0 ] || set+=(--enabled 1)
    [ -z "$sch" ] || [ "$sch" = "$BACKUP_TIME" ] || set+=(--schedule "$BACKUP_TIME")
    if [ -n "$id" ] && [ ${#set[@]} -gt 0 ]; then
      pvesh set "/cluster/backup/$id" "${set[@]}" >/dev/null \
        && ok "backup job updated (${set[*]}): $c" || warn "could not change the backup job: $c"
    else ok "nightly backup exists: $c"; fi
    return
  fi
  pvesh create /cluster/backup --schedule "$BACKUP_TIME" --storage "$BACKUP_STORAGE" --mode snapshot --compress zstd \
    --prune-backups "keep-last=$KEEP_BACKUPS" --enabled 1 --comment "$c" "$@" >/dev/null \
    && ok "nightly backup $BACKUP_TIME to $BACKUP_STORAGE, last $KEEP_BACKUPS kept: $c" || warn "could not create the backup job: $c"
}


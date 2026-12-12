// netmgmt's read logic and the add-device form (pure; netmgmt.test.mjs). The connector's answers:
//   GET /api/sw/devices  [{id, name, site, driver, driverLabel, vendor, address, criticalPorts, portLabels, mapNode,
//                          singleSession, status, busy, error, lastSeen, model, portsUp, portsTotal, caps}]
//   GET /api/inventory   {at, devices: [{id, ..., vendor, model, serial, firmware, hardware, uptime, poeBudgetW, poeUsedW,
//                          portsUp, portsTotal, lastSeen, status: ok|busy|error|unknown, error, pollS}]}
//   GET /api/drivers     {drivers: [{name, label, vendor, fields: [{key, type, label, required, help, default, ...}],
//                          pollS, singleSession}], common: [field keys every device has]}

// one row per device: the device list + its inventory
export function merge(devices, inventory) {
  const inv = new Map((inventory?.devices || []).map((d) => [d.id, d]));
  return (devices || []).map((d) => ({ ...(inv.get(d.id) || {}), ...d, ...pick(inv.get(d.id)) }));
}
const pick = (i) => (i ? Object.fromEntries(['status', 'busy', 'error', 'lastSeen', 'model', 'portsUp', 'portsTotal']
  .filter((k) => i[k] !== undefined).map((k) => [k, i[k]])) : {});

export const devStatus = (r) => ({ ok: 'ok', busy: 'ok', error: 'bad', unknown: 'off' }[r?.status] || 'off');

// the lab object a device is: its map node when it has one (status and facets merge into the map), else its name
export const objectId = (r) => r.mapNode || r.name || `netmgmt-${r.id}`;

export function problems(rows) {
  return (rows || []).filter((r) => r.status === 'error').map((r) => ({
    key: `netmgmt:${r.id}`, status: 'bad', title: `${r.name}: not reachable`, detail: r.error || '', object: objectId(r),
  }));
}

// "1=uplink", "ether5: AP" → {port: label}
export function portLabels(list) {
  const out = {};
  for (const s of list || []) {
    const m = /^\s*([^=:]+?)\s*[=:]\s*(.+?)\s*$/.exec(String(s));
    if (m) out[m[1]] = m[2];
  }
  return out;
}

export const speedText = (p) => (!p?.up ? (p?.up === false ? 'down' : '?') : p.speed ? `${p.speed >= 1000 ? p.speed / 1000 + 'G' : p.speed + 'M'}${p.duplex === 'half' ? ' half' : ''}` : 'up');

// the ports of a switch state (labswitch model) for a table: label from the device's port_labels, else its description
export function portRows(state, labels) {
  const lb = portLabels(labels);
  return (state?.ports || []).map((p) => ({ ...p, label: lb[p.id] || p.description || '',
    vlan: p.pvid != null ? `${p.pvid}${(p.tagged || []).length ? ' +' + p.tagged.join(',') : ''}` : '–',
    poeText: p.poe ? `${p.poe.setting}${p.poe.watts ? ' · ' + p.poe.watts + ' W' : ''}` : '' }))
    .sort((a, b) => (a.index ?? 0) - (b.index ?? 0) || String(a.id).localeCompare(String(b.id), undefined, { numeric: true }));
}

// --- add / edit a device ------------------------------------------------------------------------------------------
const TAIL = ['critical_ports', 'port_labels', 'map_node'];

// the form for one driver: name, site, the driver's own fields (registry), SNMP community unless the driver has it,
// then the per-device extras. `collFields` = the devices collection's fields (types, labels) from the gateway.
export function deviceForm(drv, collFields) {
  const cf = new Map((collFields || []).map((f) => [f.key, f]));
  const base = (k, over = {}) => ({ type: 'text', label: k, ...(cf.get(k) || {}), key: k, ...over });
  const own = (drv?.fields || []).map((f) => ({ ...base(f.key), ...f }));
  const ownKeys = new Set(own.map((f) => f.key));
  return [base('name', { required: true }), base('site'), ...own,
    ...(ownKeys.has('community') ? [] : [base('community', { help: 'optional: SNMP read community (read-only), for Detect and SNMP reads' })]),
    ...TAIL.map((k) => base(k))];
}

// the values to send: address + driver + every shown field (defaults included; secrets only when typed). In edit
// mode (item given) only what changed, like the gateway expects.
export function deviceValues(form, draft, { address, driver, item = null } = {}) {
  const out = {};
  if (!item || address !== item.values?.address) out.address = address;
  if (!item || driver !== item.values?.driver) out.driver = driver;
  for (const f of form) {
    const touched = f.key in draft && draft[f.key] !== undefined;
    if (f.type === 'secret') { if (touched && draft[f.key]) out[f.key] = draft[f.key]; continue; }
    if (item && !touched) continue;
    let v = touched ? draft[f.key] : f.default;
    if (v === undefined || v === '' || (v === null && !item)) continue;
    if (f.type === 'list' && typeof v === 'string') v = v.split(',').map((x) => x.trim()).filter(Boolean);
    out[f.key] = v;
  }
  return out;
}

export function formMissing(form, draft, item, address, driver) {
  const miss = [];
  if (!String(address || '').trim()) miss.push('address');
  if (!driver) miss.push('driver');
  for (const f of form.filter((x) => x.required)) {
    if (f.type === 'secret') { if (!draft[f.key] && !item?.set?.[f.key]) miss.push(f.key); continue; }
    const v = f.key in draft ? draft[f.key] : item ? item.values?.[f.key] : f.default;
    if (v === undefined || v === null || v === '' || (Array.isArray(v) && !v.length)) miss.push(f.key);
  }
  return miss;
}

// --- discovery: "where is", per-port neighbours -------------------------------------------------------------------
//   GET /api/locate?q=  {q, kind: mac|ip|name, results: [{device, deviceName, port, portLabel, vlan, mac, ip, hostname,
//                         last_seen, via: mac-table|unifi|history, edge, macs_on_port, moves}], tables, samples, clients}
//   GET /api/devices/<id>/ports  {ports: {port: {neighbors: [{sys_name, port_id, port_desc, chassis_id, caps, proto}], macs}}}
const MAC_RE = /^(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}$|^[0-9a-f]{4}\.[0-9a-f]{4}\.[0-9a-f]{4}$|^[0-9a-f]{12}$/i;
const IP_RE = /^\d{1,3}(?:\.\d{1,3}){3}$/;

// what a Ctrl-K query asks for: "where is X" / "where X" (any MAC, IP or name), or a bare MAC/IP; else null (so the
// lookup doesn't run the connector for every word typed)
export function whereTarget(q) {
  const s = String(q || '').trim();
  const m = /^where(?:\s+is)?\s+(\S.{0,99})$/i.exec(s);
  if (m) return m[1].trim().replace(/\?$/, '');
  return MAC_RE.test(s) || IP_RE.test(s) ? s : null;
}

export const placeText = (r) => `${r.deviceName || r.device} port ${r.port ?? '?'}${r.portLabel ? ` (${r.portLabel})` : ''}`;

export function whereSub(r, now) {
  const bits = [r.via === 'history' ? 'was here (MAC-table history)' : r.via === 'unifi' ? 'UniFi' : 'MAC table'];
  if (r.vlan != null) bits.push(`vlan ${r.vlan}`);
  for (const k of ['mac', 'ip', 'hostname']) if (r[k]) bits.push(r[k]);
  if (!r.edge) bits.push('uplink port: it is somewhere behind it');
  if (r.last_seen && now) bits.push(`seen ${Math.max(0, Math.round((now - r.last_seen) / 60))} min ago`);
  return bits.join(' · ');
}

// the locate answer as Ctrl-K rows (best first, a few); picking one opens the switch
export function whereRows(ans, rows = [], now = 0, max = 4) {
  const byId = new Map((rows || []).map((r) => [r.id, r]));
  return (ans?.results || []).slice(0, max).map((r) => ({
    label: `where is ${ans.q}: ${placeText(r)}`, sub: whereSub(r, now), status: r.edge ? 'ok' : null,
    object: byId.has(r.device) ? objectId(byId.get(r.device)) : undefined,
  }));
}

// one port's discovery line: "sw-b port 8 (lldp) · 3 MACs"
export function neighbourText(p) {
  if (!p) return '';
  const n = (p.neighbors || []).map((x) => `${x.sys_name || x.chassis_id || '?'}${x.port_id || x.port_desc ? ' ' + (x.port_desc || x.port_id) : ''}${x.proto && x.proto !== 'lldp' ? ` (${x.proto})` : ''}`);
  return [n.join(', '), p.macs ? `${p.macs} MAC${p.macs === 1 ? '' : 's'}` : ''].filter(Boolean).join(' · ');
}

// a host name or IP, as the connector accepts it (no scheme, port or path)
export const addressOk = (a) => /^(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*\.?|\[?[0-9a-fA-F:.]+\]?)$/.test(String(a || '').trim());

// --- phase 3-5: config backups, firmware, port templates, port history ------------------------------------------------
//   GET /api/devices/<id>/config/history  {commits: [{commit, at, message, author}], knownGood, backup: {ok, at, lastOk,
//                                          changed, changedAt, commit, drift, error, busy, supported}}
//   GET /api/devices/<id>/config/diff?from=&to=  {from, to, diff, plus, minus}
//   GET /api/firmware   {devices: [{id, name, current, latest, outdated, eos, eosNote, notes, guidance, downtime}]}
//   POST /api/templates/plan {template, targets: [{device, ports}]} → {changeset, devices: [{device, plan|error, skipped}]}

// the drift module's series name of a port: <device>:<port>
export const seriesName = (device, port) => `${device}:${port}`;

export const shortSha = (s) => String(s || '').slice(0, 10) || '–';

const mins = (s, now) => {
  const m = Math.max(0, Math.round((now - s) / 60));
  return m < 90 ? `${m} min ago` : m < 2880 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} d ago`;
};

// the last backup as one line
export function backupText(b, now = Date.now() / 1000) {
  if (!b || b.ok == null) return b?.busy ? 'not backed up yet: a person was logged in to it (tried again later)' : 'not backed up yet';
  if (b.supported === false) return `no config export for this driver: ${b.error || ''}`.trim();
  if (b.ok === false) return `last backup FAILED ${b.at ? mins(b.at, now) : ''}: ${b.error || '?'}`;
  const bits = [`backed up ${mins(b.at, now)}`];
  bits.push(b.changedAt ? `last change ${mins(b.changedAt, now)}` : 'no change seen yet');
  if (b.busy) bits.push('last try: in use by a person');
  return bits.join(' · ');
}

// a unified diff → lines with a kind for colouring: add | del | hunk | ''
export function diffLines(d) {
  return String(d || '').split('\n').filter((l, i, a) => l || i < a.length - 1).map((text) => ({
    text,
    kind: text.startsWith('+++') || text.startsWith('---') ? 'hunk' : text.startsWith('@@') ? 'hunk'
      : text.startsWith('+') ? 'add' : text.startsWith('-') ? 'del' : '',
  }));
}

// firmware row → {text, s}
export function fwStatus(r) {
  if (!r?.current) return { text: 'unknown', s: 'off' };
  if (r.outdated) return { text: `update known: ${r.latest}${r.eos ? ' · end of support' : ''}`, s: 'warn' };
  if (r.eos) return { text: 'latest, but end of support', s: 'warn' };
  return { text: r.outdated === false ? 'latest known' : 'no catalog entry', s: r.outdated === false ? 'ok' : 'off' };
}

// "crs328:ether5,ether6; hp1800:3" (device id or name) → {targets: [{device, ports}]} or {error}
export function parseTargets(s, rows = []) {
  const byName = new Map((rows || []).flatMap((r) => [[r.id, r.id], [r.name, r.id]]));
  const out = [];
  for (const part of String(s || '').split(/[;\n]/).map((x) => x.trim()).filter(Boolean)) {
    const m = /^([^:\s]+)\s*:\s*(.+)$/.exec(part);
    if (!m) return { error: `"${part}": device:port,port` };
    const id = byName.get(m[1]);
    if (!id) return { error: `no device ${m[1]}` };
    const ports = m[2].split(/[,\s]+/).filter(Boolean);
    const have = out.find((t) => t.device === id);
    if (have) have.ports.push(...ports); else out.push({ device: id, ports });
  }
  return out.length ? { targets: out } : { error: 'targets: device:port,port; …' };
}

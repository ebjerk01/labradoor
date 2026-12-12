// Pure helpers for the HP 1810G module (unit-tested in hp.test.mjs).

// "1=uplink" / "4 = media-host" → {1: 'uplink', 4: 'media-host'}
export function portLabels(list) {
  const out = {};
  for (const s of Array.isArray(list) ? list : []) {
    const m = /^\s*(\d+)\s*[=:]\s*(.+?)\s*$/.exec(String(s));
    if (m) out[Number(m[1])] = m[2];
  }
  return out;
}

export const portSet = (list) => new Set((Array.isArray(list) ? list : []).map((x) => Number(String(x).trim())).filter(Number.isFinite));

// counter growth; the 1810G's "64-bit" octet counters are 32-bit underneath, so a smaller value after a larger one is
// a wrap at 2^32 (or a reboot / cleared counters when that makes no sense → 0)
export function grew(cur, old) {
  if (old == null || cur == null) return 0;
  if (cur >= old) return cur - old;
  const w = cur + 2 ** 32 - old;
  return old < 2 ** 32 && w >= 0 && w < 2 ** 31 ? w : 0;
}

export const speedText = (p) => (!p.up ? 'down' : p.speed ? `${p.speed >= 1000 ? `${p.speed / 1000}G` : `${p.speed}M`}${p.duplex === 'half' ? ' half' : ''}` : 'up');

// ports with rates, error growth and labels; `prev` is {port: {rx, tx, err, t, err0}} from the last load → {ports, next}
export function buildPorts(d, prev = {}, now = Date.now() / 1000, labels = {}) {
  const ports = [], next = {};
  for (const p of d?.ports || []) {
    const old = prev[p.port];
    const dt = old ? now - old.t : 0;
    const err = (p.rxErr || 0) + (p.txErr || 0);
    next[p.port] = { rx: p.rxBytes, tx: p.txBytes, err, t: now, err0: old ? old.err0 : err };
    ports.push({ ...p, label: labels[p.port] || '',
      rxRate: dt >= 1 ? grew(p.rxBytes, old.rx) / dt : 0, txRate: dt >= 1 ? grew(p.txBytes, old.tx) / dt : 0,
      errors: err, errGrowth: Math.max(0, err - next[p.port].err0) });
  }
  return { ports, next };
}

// learned MACs → rows with what the lab knows about them (UniFi clients, when that module is on)
export function devices(macs, unifi) {
  const byMac = Object.fromEntries((unifi?.clients || []).map((c) => [String(c.mac || '').toLowerCase(), c]));
  return (macs || []).map((m) => {
    const c = byMac[m.mac];
    return { ...m, name: c ? c.name || c.hostname || '' : '', ip: c?.ip || '', vendor: c?.vendor || '', online: c ? !!c.online : null,
      object: c ? `client:${m.mac}` : null };
  });
}

// the port carrying most MACs is where the rest of the network is (the uplink)
export function uplinkPort(ports) {
  const best = [...(ports || [])].sort((a, b) => (b.macs || 0) - (a.macs || 0))[0];
  return best && best.macs > 1 ? best.port : null;
}

const name = (p) => `port ${p.port}${p.label ? ` (${p.label})` : ''}`;

// what is wrong right now → [{key, status, title, detail?, port?}]
export function problems(d, st = {}, ports = d?.ports || []) {
  const out = [];
  const ign = portSet(st.ignore_ports), crit = portSet(st.critical_ports);
  if (d?.snmp && !d.snmp.ok) out.push({ key: 'hp1810g:snmp', status: 'bad', title: 'switch not answering SNMP', detail: d.snmp.error || undefined });
  if (d?.web?.enabled && d.web.error) out.push({ key: 'hp1810g:web', status: 'warn', title: 'switch web UI read failed', detail: d.web.error });
  for (const p of ports) {
    if (ign.has(p.port)) continue;
    if (crit.has(p.port) && !p.up) out.push({ key: `hp1810g:down:${p.port}`, status: 'bad', title: `${name(p)} is down`, port: p.port });
    if (p.up && st.slow_warn !== false && p.speed && p.speed < 1000) out.push({ key: `hp1810g:slow:${p.port}`, status: 'warn', title: `${name(p)} links at ${speedText(p)}`, port: p.port });
    else if (p.up && p.duplex === 'half') out.push({ key: `hp1810g:half:${p.port}`, status: 'warn', title: `${name(p)} runs half duplex`, port: p.port });
    if (p.errGrowth > 0) out.push({ key: `hp1810g:err:${p.port}`, status: 'warn', title: `${name(p)} errors growing (+${p.errGrowth})`, port: p.port });
  }
  return out;
}

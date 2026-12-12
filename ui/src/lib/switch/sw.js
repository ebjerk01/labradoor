// The shared switch UI's logic (pure; tests/switch_ui.test.mjs). The model and the API are labswitch's
// (sdk/python/labswitch): every switch connector serves /api/sw/devices/<id>/{state,plan,apply,changes}.

export const SPEED_LABEL = { auto: 'auto', '10-half': '10M half', '10-full': '10M full', '100-half': '100M half',
  '100-full': '100M full', '1000-full': '1G full' };

export const swPath = (dev, what = '') => `/api/sw/devices/${encodeURIComponent(dev)}${what ? '/' + what : ''}`;

// "10, 20-22" → [10, 20, 21, 22]; throws on anything else
export function parseVlans(s) {
  const out = new Set();
  for (const part of String(s ?? '').split(/[\s,]+/).filter(Boolean)) {
    const m = /^(\d{1,4})(?:-(\d{1,4}))?$/.exec(part);
    if (!m) throw new Error(`not a VLAN list: ${part}`);
    const a = Number(m[1]), b = Number(m[2] ?? m[1]);
    if (a < 1 || b > 4094 || b < a || b - a > 4094) throw new Error(`VLAN ids are 1-4094: ${part}`);
    for (let i = a; i <= b; i++) out.add(i);
  }
  return [...out].sort((x, y) => x - y);
}

// [10, 20, 21, 22] → "10,20-22"
export function vlanText(list) {
  const xs = [...new Set((list || []).map(Number))].sort((a, b) => a - b);
  const out = [];
  for (let i = 0; i < xs.length; i++) {
    let j = i;
    while (j + 1 < xs.length && xs[j + 1] === xs[j] + 1) j++;
    out.push(j > i + 1 ? `${xs[i]}-${xs[j]}` : j === i + 1 ? `${xs[i]},${xs[j]}` : `${xs[i]}`);
    i = j;
  }
  return out.join(',');
}

// the editable fields of a port, as the driver's capabilities allow: [{key, label, kind, options?}]
export function portFields(caps, port) {
  const c = caps?.port || {};
  const f = [];
  if (c.enabled) f.push({ key: 'enabled', label: 'port', kind: 'select', options: [[true, 'enabled'], [false, 'disabled']] });
  if (c.description) f.push({ key: 'description', label: 'description', kind: 'text', max: c.description });
  if (c.speed?.length) f.push({ key: 'speed', label: 'speed/duplex', kind: 'select', options: c.speed.map((s) => [s, SPEED_LABEL[s] || s]) });
  if (c.flowControl?.length) f.push({ key: 'flowControl', label: 'flow control', kind: 'select', options: c.flowControl.map((s) => [s, s]) });
  if (c.poe?.length && port?.poe) f.push({ key: 'poe', label: 'PoE out', kind: 'select', options: c.poe.map((s) => [s, s]) });
  if (c.pvid && port?.pvid != null) f.push({ key: 'pvid', label: 'PVID', kind: 'number' });
  if (c.vlans && port?.pvid != null) {
    f.push({ key: 'untagged', label: 'untagged VLANs', kind: 'vlans' });
    f.push({ key: 'tagged', label: 'tagged VLANs', kind: 'vlans' });
  }
  return f;
}

// a port's current values in the editor's terms
export function portValues(port) {
  if (!port) return {};
  return { enabled: port.enabled, description: port.description ?? '', speed: port.speedSetting, flowControl: port.flowControl,
    poe: port.poe?.setting, pvid: port.pvid, untagged: vlanText(port.untagged), tagged: vlanText(port.tagged) };
}

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

// editor values → the `set` of a port change (only what differs); throws on a bad VLAN list / PVID
export function portSet(fields, cur, edit) {
  const set = {};
  for (const f of fields) {
    let v = edit[f.key];
    if (v === undefined) continue;
    if (f.kind === 'vlans') {
      v = parseVlans(v);
      if (!same(v, parseVlans(cur[f.key]))) set[f.key] = v;
      continue;
    }
    if (f.kind === 'number') {
      v = Number(v);
      if (!Number.isInteger(v) || v < 1 || v > 4094) throw new Error('PVID must be 1-4094');
    }
    if (f.kind === 'select' && typeof cur[f.key] === 'boolean') v = v === true || v === 'true';
    if (f.kind === 'text') v = String(v).trim();
    if (!same(v, cur[f.key])) set[f.key] = v;
  }
  return set;
}

export function systemSet(fields, cur, edit) {
  const set = {};
  for (const k of fields || []) {
    const v = String(edit[k] ?? cur[k] ?? '').trim();
    if (v !== (cur[k] ?? '')) set[k] = v;
  }
  return set;
}

const show = (v) => (v == null ? '–' : typeof v === 'boolean' ? (v ? 'on' : 'off') : Array.isArray(v) ? vlanText(v) || 'none' : v === '' ? '""' : String(v));

// one preview row
export const stepRow = (s) => ({ target: s.target, field: s.op === 'poe-cycle' ? 'PoE power-cycle' : s.field,
  before: s.op === 'poe-cycle' ? '' : show(s.before), after: s.op === 'poe-cycle' ? 'cycle' : show(s.after), critical: !!s.critical });

export const secondsLeft = (e, now) => (e?.deadline ? Math.max(0, Math.round(e.deadline - now)) : null);

export const changeStatus = (st) => ({ pending: 'warn', applied: 'ok', confirmed: 'ok', reverted: 'off', failed: 'bad',
  'revert-failed': 'bad', applying: 'warn' }[st] || 'off');

// the text a refused apply should show (409 stale preview, 428 ack, 409 busy web UI …)
export function refusal(e) {
  const b = e?.body || {};
  if (e?.status === 428) return { text: b.error || 'second confirmation needed', plan: b.plan };
  if (e?.status === 409 && b.plan) return { text: b.error, plan: b.plan, stale: true };
  return { text: b.error || e?.message || 'failed', change: b.change };
}

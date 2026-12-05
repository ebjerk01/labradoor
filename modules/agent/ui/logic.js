// agent — pure helpers (no shell, no svelte): what the status answer means. Tested in tests/agent_module.test.mjs.
// The status comes from the agent VM (tools/agent/features/labradoor/status.py):
//   {ok, host, vmid, uptime, ai: [{id, version, primary}], auth, mode, safeguards, proxmox, extras, app: {enabled, running, name}, at}

export const AI_NAMES = { claude: 'Claude Code', codex: 'Codex' };

export const MODES = {
  guarded: { label: 'guarded', text: 'works on its own and asks before the safeguards' },
  ask: { label: 'ask', text: 'asks before every command or file change' },
  readonly: { label: 'read-only', text: 'looks and proposes; changes nothing' },
  full: { label: 'full', text: 'never asks (no safeguards)' },
};

export const SAFEGUARDS = {
  destructive: 'deleting guests, disks, volumes, databases, snapshots',
  exposure: 'making anything public',
  secrets: 'reading credential files',
};

export const EXTRAS = {
  app: 'Claude app access (Remote Control)',
  advisor: 'Codex gives second opinions',
  designer: 'Codex designs, Claude deploys',
  problemlog: 'problem log in the notes',
  notesgit: 'notes backed up to git',
  uplink: 'internet outage log',
  labradoor: 'this page',
};

export const CONFIGURE = 'labradoor-agent configure';   // on the Proxmox host, as root

const str = (v, max = 60) => (typeof v === 'string' ? v.slice(0, max) : '');
const list = (v) => (Array.isArray(v) ? v.filter((x) => typeof x === 'string').map((x) => x.slice(0, 40)) : []);

// Whatever the backend sent, the UI only ever sees these fields in these shapes.
export function normalize(raw) {
  const r = raw && typeof raw === 'object' ? raw : {};
  const ai = (Array.isArray(r.ai) ? r.ai : []).filter((a) => a && AI_NAMES[a.id])
    .map((a) => ({ id: a.id, name: AI_NAMES[a.id], version: str(a.version, 40), primary: a.primary === true }));
  return {
    host: str(r.host), vmid: Number.isInteger(r.vmid) ? r.vmid : null, uptime: Number.isFinite(r.uptime) ? r.uptime : null,
    ai, auth: r.auth === 'apikey' ? 'apikey' : 'subscription', mode: MODES[r.mode] ? r.mode : 'guarded',
    safeguards: list(r.safeguards).filter((s) => SAFEGUARDS[s]), proxmox: r.proxmox === 'readonly' ? 'readonly' : 'pool',
    extras: list(r.extras),
    app: { enabled: r.app?.enabled === true, running: r.app?.running === true, name: str(r.app?.name, 40) || 'homelab' },
  };
}

// The agent VM as Proxmox knows it: by VMID first, then by name. `proxmox` is that module's data (ctx.peer), or null.
export function guestOf(d, proxmox) {
  const guests = (proxmox?.resources || []).filter((g) => g.type === 'qemu' || g.type === 'lxc');
  return (d.vmid != null && guests.find((g) => g.vmid === d.vmid)) || (d.host && guests.find((g) => g.name === d.host)) || null;
}

// One id for the VM everywhere: the name Proxmox shows (its guest objects are named, so the facets merge), else the hostname.
export const objectId = (d, proxmox) => guestOf(d, proxmox)?.name || d.host || 'agent';

export function vmState(d, proxmox) {
  const g = guestOf(d, proxmox);
  if (d.up) return { status: 'ok', text: 'running' };
  if (g && g.status !== 'running') return { status: 'off', text: g.status || 'stopped' };
  return { status: 'bad', text: g ? 'running, status page unreachable' : 'unreachable' };
}

export const aiLine = (d) => (d.ai.length ? d.ai.map((a) => a.name + (d.ai.length > 1 && a.primary ? ' (works)' : '')).join(' + ') : 'no AI installed');
export const modeLine = (d) => `${MODES[d.mode].label}${d.proxmox === 'readonly' ? ' · Proxmox read-only' : ''}`;

export function problems(d, proxmox) {
  const out = [];
  const obj = objectId(d, proxmox);
  if (!d.up) {
    const st = vmState(d, proxmox);
    if (st.status !== 'off') out.push({ key: 'agent:down', status: 'warn', title: 'AI agent: status page unreachable', detail: d.error || '', object: obj });
    return out;
  }
  if (!d.ai.length) out.push({ key: 'agent:noai', status: 'warn', title: 'AI agent: no AI installed', detail: CONFIGURE, object: obj });
  if (d.app.enabled && !d.app.running) {
    out.push({ key: 'agent:app', status: 'warn', title: 'AI agent: the Claude app connection is not running', detail: 'in the agent VM: lab --app', object: obj });
  }
  if (d.mode === 'full') out.push({ key: 'agent:full', status: 'warn', title: 'AI agent runs without safeguards', detail: `mode "full": ${CONFIGURE}`, object: obj });
  return out;
}

export function uptimeText(s) {
  if (s == null) return '–';
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))}m`;
  if (s < 86400) return `${Math.floor(s / 3600)}h`;
  return `${Math.floor(s / 86400)}d`;
}

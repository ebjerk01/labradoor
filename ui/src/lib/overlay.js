// The map's DISCOVERED overlay (pure; tests/map_overlay.test.mjs). Modules with an `overlay(ctx)` hook (netmgmt: GET
// /api/topology/overlay, labswitch.discovery) report edges they saw (LLDP neighbours, MAC tables, UniFi clients),
// each compared with the hand-made map: confirmed | new | conflict. The map draws new and conflicting edges between
// the boxes it already has (dashed, tagged "discovered"); what has no box goes to a side list. Nothing is ever written
// back to topology.json: hand-made links win.
//   overlay = {source, edges: [{id, from, to, from_ports, to_ports, label, kind, status, conflict?: {why}, evidence}],
//              nodes: [{id, label, kind, mac, ip}], summary: {confirmed, new, conflict}}

export const short = (s) => String(s ?? '').trim().toLowerCase().split('.')[0];

// where each box of the layout is: hubs and the badge by their topology id, guests (machines) by object id
export function positions(L) {
  const pos = {};
  for (const h of L?.hubs || []) pos[h.id] = { x: h.x, y: h.y };
  if (L?.badge) pos[L.badge.id] = { x: L.badge.x, y: L.badge.y };
  for (const g of L?.guests || []) pos[g.id] = { x: g.x, y: g.y };
  return pos;
}

// {name → placed id}: a discovered "host:pve1" lands on the machine or node called pve1
export function nameIndex(pos, labelOf = () => '') {
  const out = {};
  for (const id of Object.keys(pos)) {
    for (const k of [id, labelOf(id)]) if (k && out[short(k)] === undefined) out[short(k)] = id;
  }
  return out;
}

const who = (id, nodes) => nodes.get(id)?.label || String(id ?? '').replace(/^(host|mac|ip):/, '');

export function mergeOverlays(overlays, pos, names = {}) {
  const where = (id) => {
    if (id == null) return null;
    if (pos[id]) return id;
    const m = /^(?:host|ip|mac):(.+)$/.exec(String(id));
    const k = names[short(m ? m[1] : id)];
    return k && pos[k] ? k : null;
  };
  const lines = [], offmap = [], conflicts = [], nodes = [];
  const summary = { confirmed: 0, new: 0, conflict: 0 };
  for (const ov of overlays || []) {
    if (!ov) continue;
    const src = ov.source || 'discovery';
    const nodeMap = new Map((ov.nodes || []).map((n) => [n.id, n]));
    for (const e of ov.edges || []) {
      if (summary[e.status] !== undefined) summary[e.status] += 1;
      const row = { id: `${src}:${e.id}`, source: src, status: e.status, kind: e.kind, label: e.label || '',
        fromName: who(e.from, nodeMap), toName: who(e.to, nodeMap), why: e.conflict?.why || '',
        via: [...new Set((e.evidence || []).map((x) => x.via))].join(', ') };
      if (e.status === 'conflict') conflicts.push(row);
      if (e.status === 'confirmed') continue;          // already a hand-made link: nothing to draw
      const a = where(e.from), b = where(e.to);
      if (a && b && a !== b) {
        lines.push({ ...row, a, b, x1: pos[a].x, y1: pos[a].y, x2: pos[b].x, y2: pos[b].y,
          mx: (pos[a].x + pos[b].x) / 2, my: (pos[a].y + pos[b].y) / 2 });
      } else offmap.push(row);
    }
    for (const n of ov.nodes || []) if (!where(n.id)) nodes.push({ ...n, source: src });
  }
  return { lines, offmap, conflicts, nodes, summary };
}

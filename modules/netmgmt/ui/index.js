// netmgmt — every managed switch from one device list (connector netmgmt, docs/netmgmt.md). The list is the module's
// config collection `devices` (owner: add / edit / remove here or in Settings); each device has the shared switch
// pages ($lab/switch) with owner-only changes. netmgmt.js holds the logic (unit-tested).
import { siteStatus, soft } from '$lab/sdk.js';
import { merge, devStatus, objectId, problems, whereTarget, whereRows } from './netmgmt.js';
import DevicesView from './DevicesView.svelte';
import Tile from './Tile.svelte';

export default {
  id: 'netmgmt',

  async load(ctx) {
    const [devices, inv] = await Promise.all([ctx.api.get('/api/sw/devices'), soft(ctx.api.get('/api/inventory'), null)]);
    return { rows: merge(devices, inv), at: inv?.at ?? null };
  },

  objects: (d) => d.rows.map((r) => ({ id: objectId(r), type: 'switch', name: r.name, kind: `${(r.vendor || r.driver || '').toLowerCase()} ${(r.model || '').toLowerCase()}`.trim(),
    status: devStatus(r), meta: `${r.portsTotal ? `${r.portsUp ?? '?'}/${r.portsTotal} ports up · ` : ''}${r.address}${r.site ? ' · ' + r.site : ''}` })),

  alerts: (d) => problems(d.rows),

  kpis(d) {
    if (!d.rows.length) return [];
    const bad = d.rows.filter((r) => r.status === 'error').length;
    return [{ label: 'network devices', value: `${d.rows.length - bad}/${d.rows.length}`, view: 'netmgmt', sub: 'reachable', rank: 2,
      status: siteStatus(problems(d.rows)) }];
  },

  ticker: (d) => problems(d.rows).map((p) => ({ g: '■', c: 'var(--bad)', s: 'netmgmt', m: p.title, view: 'netmgmt', object: p.object })),

  // map refs: a device id (or its map node id) → that device's status
  status(d, ref) {
    if (ref) {
      const r = d.rows.find((x) => x.id === ref || objectId(x) === ref);
      return r ? devStatus(r) : null;
    }
    return siteStatus(problems(d.rows));
  },

  search: (d) => d.rows.map((r) => ({ label: r.name, sub: `${r.driverLabel || r.driver} · ${r.address}${r.model ? ' · ' + r.model : ''}`,
    object: objectId(r), status: devStatus(r) })),

  // Ctrl-K "where is <mac|ip|host>" (or a bare MAC/IP): the switch port from the MAC tables, UniFi and the history
  async lookup(q, ctx) {
    const t = whereTarget(q);
    if (!t || ctx.can('GET', '/api/locate') !== 'yes') return [];
    const ans = await ctx.api.get('/api/locate', { q: t });
    const rows = whereRows(ans, ctx.data()?.rows, ctx.now);
    return rows.length ? rows : [{ label: `where is ${t}: not in any MAC table`, sub: `${ans.tables} switch${ans.tables === 1 ? '' : 'es'} with a MAC table` }];
  },

  // the map's discovered overlay (the shell's Map view merges it; never written to topology.json)
  overlay: (ctx) => ctx.api.get('/api/topology/overlay'),

  tiles: [{ id: 'devices', label: 'network devices', w: 2, h: 1, component: Tile, min: 'admin' }],
  views: [{ id: 'netmgmt', label: 'network devices', icon: 'switch', component: DevicesView, min: 'admin' }],
};

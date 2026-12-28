// hp1810g — an HP ProCurve 1810G web-managed switch through the lab connector `hp1810g` (SNMP + one web UI page).
// Changes (speed/duplex, flow control, system name: what the firmware's web forms allow) go through the shared switch
// layer ($lab/switch + the connector's /api/sw, owner only). hp.js holds the read logic (unit-tested).
import { siteStatus } from '$lab/sdk.js';
import { buildPorts, problems, devices, portLabels, speedText } from './hp.js';
import PortsView from './PortsView.svelte';
import Facet from './Facet.svelte';
import ClientFacet from './ClientFacet.svelte';
import Tile from './Tile.svelte';

let prev = {};  // last counters per port, for rates and error growth (lives as long as the page)

const oid = (d, ctx) => ctx.settings.object_id || d.system.name || 'hp1810g';
const probs = (d, ctx) => problems(d, ctx.settings);

export default {
  id: 'hp1810g',

  async load(ctx) {
    const d = await ctx.api.get('/api/overview');
    const { ports, next } = buildPorts(d, prev, Date.now() / 1000, portLabels(ctx.settings.port_labels));
    prev = next;
    return { ...d, ports, devices: devices(d.macs, ctx.peer('unifi')) };
  },

  objects(d, ctx) {
    const up = d.ports.filter((p) => p.up).length;
    return [{ id: oid(d, ctx), type: 'switch', name: d.system.name || 'hp 1810g', kind: `hp ${(d.system.model || 'switch').toLowerCase()}`,
      status: siteStatus(probs(d, ctx)), meta: `${up}/${d.ports.length} ports up${d.system.ip ? ` · ${d.system.ip}` : ''}` }];
  },

  alerts: (d, ctx) => probs(d, ctx).map((p) => ({ ...p, object: oid(d, ctx) })),

  kpis(d, ctx) {
    const up = d.ports.filter((p) => p.up).length;
    // a slow port is an alert of its own; it doesn't colour the port count
    return [{ label: d.system.name || 'hp switch', value: `${up}/${d.ports.length}`, view: 'hp1810g', status: siteStatus(probs(d, ctx).filter((p) => !p.port || p.status === 'bad')),
      sub: `ports up · ${d.devices.length} devices` }];
  },

  ticker: (d, ctx) => probs(d, ctx).map((p) => ({ g: p.status === 'bad' ? '■' : '▲', c: p.status === 'bad' ? 'var(--bad)' : 'var(--warn)',
    s: 'hp1810g', m: p.title, view: 'hp1810g', object: oid(d, ctx) })),

  // map refs: "port:4" (or "4") → that port's link; none → the switch
  status(d, ref) {
    if (ref) {
      const p = d.ports.find((x) => String(x.port) === String(ref).replace(/^port:/, ''));
      return p ? (p.up ? 'ok' : 'off') : null;
    }
    return siteStatus(problems(d));
  },

  // Ctrl-K: the switch, and every known device by the port it hangs on ("media-host" → port 4)
  search(d, ctx) {
    const id = oid(d, ctx);
    const port = (n) => d.ports.find((p) => p.port === n);
    return [{ label: d.system.name || 'hp switch', sub: `hp ${d.system.model || '1810g'} · ${d.system.ip || ''}`, object: id, status: siteStatus(probs(d, ctx)) },
      ...d.devices.filter((x) => x.name).map((x) => {
        const p = port(x.port);
        return { label: `${x.name} → ${d.system.name || 'switch'} port ${x.port}`, sub: `${x.mac}${x.ip ? ' · ' + x.ip : ''}${p ? ' · ' + speedText(p) : ''}`,
          object: x.object || id, status: p?.up ? 'ok' : 'off' };
      })];
  },

  facets: { switch: Facet, client: ClientFacet },
  tiles: [{ id: 'switch', label: 'hp switch', w: 2, h: 1, component: Tile, min: 'admin' }],
  views: [{ id: 'hp1810g', label: 'HP switch', icon: 'switch', component: PortsView, min: 'admin' }],
};

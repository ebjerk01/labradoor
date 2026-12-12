<script>
  // A port's history charts from the optional drift module (an external monitoring system; its /api/series: port_rx / port_tx B/s, port_err /s,
  // port_poe W; name <device>:<port>), through ctx.via('drift') with the viewer's own rights. Hidden without drift.
  import Metric from '$lab/Metric.svelte';
  import { rate } from '$lab/sdk.js';
  import { seriesName } from './netmgmt.js';
  let { ctx, device, port, poe = false } = $props();

  const RANGES = ['1h', '6h', '24h', '7d'];
  let range = $state('6h');
  let pts = $state({});
  let failed = $state(false);
  const drift = $derived(ctx.via ? ctx.via('drift') : null);
  const charts = $derived([
    { key: 'port_rx', label: 'in', unit: 'B/s' }, { key: 'port_tx', label: 'out', unit: 'B/s' },
    { key: 'port_err', label: 'errors + discards', unit: '/s' }, ...(poe ? [{ key: 'port_poe', label: 'PoE', unit: 'W' }] : []),
  ]);

  async function load(keys, name, r) {
    const res = await Promise.allSettled(keys.map((k) => drift.api.get('/api/series', { key: k, name, range: r })));
    const out = {};
    res.forEach((x, i) => { out[keys[i]] = x.status === 'fulfilled' ? x.value.points.map((p) => Number(p[1])) : null; });
    failed = res.every((x) => x.status === 'rejected');
    pts = out;
  }
  $effect(() => {
    if (!drift) return;
    const keys = charts.map((c) => c.key), name = seriesName(device, port), r = range;
    load(keys, name, r);
    const t = setInterval(() => load(keys, name, r), 60000);
    return () => clearInterval(t);
  });
  const last = (a) => (a && a.length ? a[a.length - 1] : null);
  const fmt = (c, v) => (v == null || isNaN(v) ? '–' : c.unit === 'B/s' ? rate(v) : `${v.toFixed(v < 10 ? 2 : 0)}${c.unit}`);
</script>

{#if drift}
  <div class="seg rng" role="group" aria-label="Range">
    {#each RANGES as r}<button aria-pressed={range === r} onclick={() => (range = r)}>{r}</button>{/each}
  </div>
  <div class="charts">
    {#each charts as c (c.key)}
      <Metric label={c.label} values={pts[c.key] || []} value={fmt(c, last(pts[c.key]))} />
    {/each}
  </div>
  {#if failed}<span class="mono dim t">no history for this port (the monitoring has no series for it yet)</span>{/if}
{/if}

<style>
  .rng { align-self: flex-start; font-size: 11px; }
  .rng button { padding: 3px 8px; }
  .charts { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: 8px; }
  .t { font-size: 11px; display: block; }
</style>

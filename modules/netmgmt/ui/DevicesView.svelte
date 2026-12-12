<script>
  // ~/netmgmt: the devices with their inventory; "add device" (owner); a device's own page (ports, config, journal).
  import Section from '$lab/Section.svelte';
  import Stats from '$lab/Stats.svelte';
  import Table from '$lab/Table.svelte';
  import { dur, ago, lazy } from '$lab/sdk.js';
  import { untrack } from 'svelte';
  import { devStatus } from './netmgmt.js';
  import AddDevice from './AddDevice.svelte';
  import DevicePage from './DevicePage.svelte';
  import WhereIs from './WhereIs.svelte';
  import Firmware from './Firmware.svelte';
  import Templates from './Templates.svelte';
  import { backupText } from './netmgmt.js';
  let { data, ctx } = $props();
  const cfg = lazy(() => ctx, () => '/api/config', { keep: true });

  let sort = $state(untrack(() => ctx.prefs.get('sort', { key: 'name', dir: 1 })));
  let picked = $state(null);
  let adding = $state(false);
  let refreshing = $state(false);
  const owner = $derived(ctx.role === 'owner');
  const rows = $derived(data?.rows ?? []);
  const dev = $derived(rows.find((r) => r.id === picked) || null);
  const drivers = lazy(() => ctx, () => (owner ? '/api/drivers' : null), { keep: true });
  const sites = $derived([...new Set(rows.map((r) => r.site).filter(Boolean))].sort());

  const columns = [
    { key: 'name', label: 'device' },
    { key: 'site', label: 'site', dim: true, phone: false },
    { key: 'model', label: 'model', get: (r) => [r.vendor, r.model].filter(Boolean).join(' ') || r.driverLabel },
    { key: 'address', label: 'address', dim: true, phone: false },
    { key: 'firmware', label: 'firmware', dim: true, phone: false },
    { key: 'serial', label: 'serial', dim: true, phone: false },
    { key: 'uptime', label: 'up', align: 'right', desc: true, phone: false, format: (v) => (v != null ? dur(v) : '–') },
    { key: 'portsUp', label: 'ports', align: 'right', format: (v, r) => (r.portsTotal ? `${v ?? '?'}/${r.portsTotal}` : '–') },
    { key: 'poeUsedW', label: 'poe', align: 'right', phone: false, format: (v, r) => (r.poeBudgetW ? `${v ?? '?'}/${r.poeBudgetW} W` : '–') },
    { key: 'lastSeen', label: 'seen', align: 'right', phone: false, format: (v, r) => (r.status === 'busy' ? 'in use' : v ? `${ago(v, ctx.now)} ago` : '–') },
  ];

  async function fresh() {
    refreshing = true;
    try { await ctx.api.get('/api/inventory', { fresh: 1 }); ctx.refresh(); } catch (e) { ctx.notify(`inventory: ${e.message}`, 'bad'); }
    refreshing = false;
  }
</script>

{#if !data}<p class="mono dim spin pad">loading devices</p>{:else}
<div class="view fade">
  {#if dev}
    <DevicePage {ctx} {dev} drivers={drivers.data?.drivers || []} onclose={() => (picked = null)} />
  {:else}
    <Section title="network devices · {rows.length}" src="netmgmt">
      <Stats cols={4} items={[
        { n: 'reachable', v: `${rows.filter((r) => r.status === 'ok' || r.status === 'busy').length}/${rows.length}` },
        { n: 'unreachable', v: rows.filter((r) => r.status === 'error').length, s: rows.some((r) => r.status === 'error') ? 'bad' : null },
        { n: 'ports up', v: `${rows.reduce((a, r) => a + (r.portsUp || 0), 0)}/${rows.reduce((a, r) => a + (r.portsTotal || 0), 0)}` },
        { n: 'sites', v: sites.length || '–' },
      ]} />
      <div class="acts">
        {#if owner && !adding}<button class="btn primary" onclick={() => (adding = true)}>+ add device</button>{/if}
        <button class="btn" disabled={refreshing} onclick={fresh}>{refreshing ? 'reading the devices…' : 'read all now'}</button>
        {#if data.at}<span class="mono dim t">inventory {ago(data.at, ctx.now)} ago</span>{/if}
      </div>
    </Section>

    {#if adding}
      <AddDevice {ctx} drivers={drivers.data?.drivers || []} onclose={(id) => { adding = false; if (id) { ctx.refresh(); picked = id; } }} />
    {/if}

    <Section title="inventory" src="netmgmt">
      <Table {rows} key="id" {columns} bind:sort label="network devices" status={devStatus} muted={(r) => r.status === 'unknown'}
        onrow={(r) => { picked = r.id; ctx.prefs.set('sort', sort); }} minWidth={720}
        empty={owner ? 'no devices yet: add one (address → detect → test → save)' : 'no devices yet (the owner adds them)'} />
      {#each rows.filter((r) => r.error) as r (r.id)}
        <span class="mono t bad">■ {r.name}: {r.error}</span>
      {/each}
    </Section>

    {#if rows.length}<WhereIs {ctx} onpick={(id) => { if (rows.some((r) => r.id === id)) picked = id; }} />{/if}

    {#if cfg.data}
      <Section title="config backups" src={cfg.data.repo ? `forgejo · ${cfg.data.repo}` : 'off'}>
        {#if !cfg.data.configured}<span class="mono dim t">{cfg.data.why}</span>{/if}
        {#each cfg.data.devices as b (b.id)}
          <button class="mono t row {b.ok === false || b.drift ? 'bad' : ''}" onclick={() => (picked = b.id)}><b>{b.name}</b> · {backupText(b, ctx.now)}{b.drift ? ' · ■ differs from known-good' : b.knownGood ? ' · matches known-good' : ''}</button>
        {/each}
      </Section>
    {/if}
    {#if rows.length}<Firmware {ctx} />{/if}
    {#if rows.length}<Templates {ctx} {rows} />{/if}
  {/if}
</div>
{/if}

<style>
  .pad { padding: 16px 20px; }
  .t { font-size: 11px; display: block; }
  .bad { color: var(--bad); }
  .acts { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
  .row { background: none; border: 0; padding: 0; text-align: left; color: inherit; cursor: pointer; }
</style>

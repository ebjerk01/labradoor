<script>
  // Firmware (phase 5, read-only): per device what runs, the latest known (catalog / the device's own check), end of
  // support, and the manual upgrade steps with what goes down while it reboots. The lab never upgrades a device.
  import Section from '$lab/Section.svelte';
  import Table from '$lab/Table.svelte';
  import { lazy } from '$lab/sdk.js';
  import { fwStatus } from './netmgmt.js';
  let { ctx } = $props();

  const fw = lazy(() => ctx, () => '/api/firmware', { keep: true });
  let picked = $state(null);
  const rows = $derived(fw.data?.devices || []);
  const row = $derived(rows.find((r) => r.id === picked) || null);
  const columns = [
    { key: 'name', label: 'device' },
    { key: 'model', label: 'model', dim: true, phone: false },
    { key: 'current', label: 'running', format: (v) => v || '?' },
    { key: 'latest', label: 'latest known', format: (v) => v || '?' },
    { key: 'outdated', label: 'status', get: (r) => fwStatus(r).text },
  ];
</script>

<Section title="firmware" src="netmgmt · read-only">
  {#if fw.error}<span class="mono t bad">{fw.error}</span>{/if}
  {#if fw.data}
    <Table {rows} key="id" {columns} label="firmware" status={(r) => fwStatus(r).s} onrow={(r) => (picked = picked === r.id ? null : r.id)} minWidth={480} />
    <span class="mono dim t">{fw.data.note}</span>
  {:else if fw.loading}<span class="mono dim spin t">reading</span>{/if}
</Section>

{#if row}
  <Section title="upgrade {row.name}: {row.current || '?'} → {row.latest || '?'}" src="by hand only">
    {#if row.eos}<span class="mono t bad">■ end of support{row.eosNote ? ': ' + row.eosNote : ''}</span>{/if}
    {#if row.source}<span class="mono dim t">latest from {row.source}{row.channel ? ' · channel ' + row.channel : ''}{row.boot ? ' · boot firmware ' + row.boot : ''}</span>{/if}
    {#if row.notes}<span class="mono t">release notes: <a href={row.notes} target="_blank" rel="noopener noreferrer">{row.notes}</a></span>{/if}
    {#if row.downtime?.length}
      <span class="mono t"><b>what goes down while it reboots</b></span>
      {#each row.downtime as d}<span class="mono t">· {d}</span>{/each}
    {/if}
    {#if row.guidance?.length}
      <span class="mono t"><b>steps (the owner does them; the lab never installs firmware)</b></span>
      <ol class="mono t">{#each row.guidance as g}<li>{g}</li>{/each}</ol>
    {/if}
    {#if row.error}<span class="mono t bad">{row.error}</span>{/if}
  </Section>
{/if}

<style>
  .t { font-size: 11px; display: block; }
  .bad { color: var(--bad); }
  ol { margin: 4px 0 4px 18px; padding: 0; }
</style>

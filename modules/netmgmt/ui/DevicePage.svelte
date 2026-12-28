<script>
  // One device: its inventory, its ports (from the switch's state), a port's config (PortConfig), the system fields and
  // the change journal (SwitchAdmin), and edit / remove for the owner. A one-session device (HP 1800) is read only
  // when asked: reading it logs in to its web UI.
  import Section from '$lab/Section.svelte';
  import Stats from '$lab/Stats.svelte';
  import Table from '$lab/Table.svelte';
  import PortConfig from '$lab/switch/PortConfig.svelte';
  import SwitchAdmin from '$lab/switch/SwitchAdmin.svelte';
  import { swPath } from '$lab/switch/sw.js';
  import { dur, ago, lazy, poll, errText } from '$lab/sdk.js';
  import { portRows, speedText, devStatus, neighbourText } from './netmgmt.js';
  import AddDevice from './AddDevice.svelte';
  import ConfigPanel from './ConfigPanel.svelte';
  import PortHistory from './PortHistory.svelte';
  let { ctx, dev, drivers = [], onclose } = $props();

  let reading = $state(false);
  let picked = $state(null);
  let editing = $state(null);   // the collection item being edited (owner)
  const auto = $derived(!dev.singleSession);
  const sw = lazy(() => ctx, () => (auto || reading ? swPath(dev.id, 'state') : null), { keep: true });
  const journal = lazy(() => ctx, () => swPath(dev.id, 'changes'), { keep: true });
  poll(() => { if (journal.data?.pending?.length) journal.reload(); }, 5000);
  // LLDP neighbours + MAC count per port, from the connector's last scheduled read (no login: works for the HP too)
  const seen = lazy(() => ctx, () => `/api/devices/${encodeURIComponent(dev.id)}/ports`, { keep: true });
  const seenOf = (id) => seen.data?.ports?.[String(id)] || null;
  const ports = $derived(portRows(sw.data, dev.portLabels).map((p) => ({ ...p, seen: neighbourText(seenOf(p.id)) })));
  const seenRows = $derived(Object.entries(seen.data?.ports || {}).map(([id, p]) => ({ id, text: neighbourText(p), n: p.neighbors?.length || 0 }))
    .sort((a, b) => b.n - a.n || a.id.localeCompare(b.id, undefined, { numeric: true })));
  const port = $derived(ports.find((p) => String(p.id) === String(picked)) || null);
  const crit = $derived(new Set((dev.criticalPorts || []).map(String)));
  const owner = $derived(ctx.role === 'owner');

  const columns = [
    { key: 'id', label: 'port', sort: (p) => p.index ?? 0 },
    { key: 'label', label: 'label', dim: true },
    { key: 'speed', label: 'link', align: 'right', desc: true, format: (v, p) => speedText(p) },
    { key: 'speedSetting', label: 'setting', dim: true, phone: false },
    { key: 'vlan', label: 'vlan', phone: false },
    { key: 'poeText', label: 'poe', phone: false },
    { key: 'seen', label: 'neighbour · MACs', dim: true, phone: false },
    { key: 'enabled', label: 'admin', phone: false, format: (v) => (v === false ? 'disabled' : 'enabled') },
  ];
  const status = (p) => (p.enabled === false ? 'off' : p.up === false ? (crit.has(String(p.id)) ? 'bad' : 'off') : p.up ? 'ok' : 'off');

  async function edit() {
    try {
      const c = await ctx.collection('devices').list();
      editing = c.items.find((x) => x.id === dev.id) || null;
      if (!editing) ctx.notify(`${dev.id}: not in the device list any more`, 'bad');
    } catch (e) { ctx.notify(errText(e), 'bad'); }
  }

  async function remove() {
    if (!await ctx.confirm(`Remove ${dev.name} (${dev.address}) from the device list? Its stored credentials are deleted; the switch itself is not touched.`, { action: 'remove' })) return;
    try { await ctx.collection('devices').remove(dev.id); ctx.notify(`${dev.name} removed`); ctx.refresh(); onclose?.(); }
    catch (e) { ctx.notify(errText(e), 'bad'); }
  }
</script>

<Section title="{dev.name}{dev.site ? ' · ' + dev.site : ''}" src="netmgmt · {dev.driver}">
  <div class="acts">
    <button class="btn" onclick={() => onclose?.()}>← all devices</button>
    {#if owner}<button class="btn" onclick={edit}>edit</button><button class="btn" onclick={remove}>remove</button>{/if}
  </div>
  <Stats cols={6} items={[
    { n: 'status', v: dev.status === 'busy' ? 'in use' : dev.status, s: devStatus(dev) },
    { n: 'model', v: [dev.vendor, dev.model].filter(Boolean).join(' ') || '–' },
    { n: 'firmware', v: dev.firmware || '–' },
    { n: 'uptime', v: dev.uptime != null ? dur(dev.uptime) : '–' },
    { n: 'ports up', v: dev.portsTotal ? `${dev.portsUp ?? '?'}/${dev.portsTotal}` : '–' },
    { n: 'poe', v: dev.poeBudgetW ? `${dev.poeUsedW ?? '?'}/${dev.poeBudgetW} W` : '–' },
  ]} />
  <span class="mono dim t">{dev.driverLabel} · {dev.address} · serial {dev.serial || '?'} · hw {dev.hardware || '?'}{dev.mapNode ? ' · map ' + dev.mapNode : ''} · seen {dev.lastSeen ? ago(dev.lastSeen, ctx.now) + ' ago' : 'never'} · read every {dev.pollS ? dur(dev.pollS) : '?'}</span>
  {#if dev.error}<span class="mono t bad">■ {dev.error}</span>{/if}
  {#if dev.singleSession && !reading}
    <button class="btn" onclick={() => (reading = true)}>read ports + config (logs in to its web UI if nobody else is)</button>
  {/if}
  {#if sw.loading && !sw.data && (auto || reading)}<span class="mono dim spin t">reading the switch</span>{/if}
  {#if sw.error}<span class="mono t bad">{sw.error}</span>{/if}
</Section>

{#if editing}
  <AddDevice {ctx} {drivers} item={editing} onclose={(id) => { editing = null; if (id) ctx.refresh(); }} />
{/if}

{#if sw.data}
  <Section title="ports · {ports.length}" src="netmgmt · {dev.driver}">
    <Table rows={ports} key="id" {columns} label="ports" {status} muted={(p) => !p.up} onrow={(p) => (picked = picked === p.id ? null : p.id)} minWidth={520} />
  </Section>
  {#if port}
    <Section title="port {port.id}{port.label ? ' · ' + port.label : ''}" src="port">
      <span class="mono dim t">{speedText(port)}{port.description ? ' · ' + port.description : ''}{port.untagged?.length ? ' · untagged ' + port.untagged.join(',') : ''}{port.tagged?.length ? ' · tagged ' + port.tagged.join(',') : ''}</span>
      {#if port.seen}<span class="mono t">seen on this port: {port.seen}</span>{/if}
      <PortHistory {ctx} device={dev.id} port={port.id} poe={port.poe != null} />
      <PortConfig {ctx} device={dev.id} model={sw.data} portId={port.id} critical={crit.has(String(port.id))} />
    </Section>
  {/if}
{/if}

{#if !sw.data && seenRows.length}
  <Section title="neighbours · MAC table" src="netmgmt · {seen.data?.at ? 'read ' + ago(seen.data.at, ctx.now) + ' ago' : 'discovery'}">
    {#each seenRows as r (r.id)}<span class="mono t"><span class="dim">port {r.id}</span> · {r.text}</span>{/each}
  </Section>
{/if}
{#if seen.data?.errors && Object.keys(seen.data.errors).length}
  <span class="mono t bad">{Object.entries(seen.data.errors).map(([k, v]) => `${k}: ${v}`).join(' · ')}</span>
{/if}

<ConfigPanel {ctx} {dev} />

{#if sw.data || journal.data?.changes?.length}
  <SwitchAdmin {ctx} device={dev.id} model={sw.data} changes={journal.data} src="netmgmt · {dev.driver}" />
{/if}

<style>
  .t { font-size: 11px; display: block; }
  .bad { color: var(--bad); }
  .acts { display: flex; gap: 8px; flex-wrap: wrap; }
</style>

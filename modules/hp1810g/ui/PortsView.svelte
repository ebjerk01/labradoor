<script>
  // ~/hp1810g: the switch (identity, firmware, uptime), the port table (click a row for counters + what is connected),
  // the VLANs and the learned MAC table matched to UniFi clients.
  import Section from '$lab/Section.svelte';
  import Stats from '$lab/Stats.svelte';
  import Table from '$lab/Table.svelte';
  import PortConfig from '$lab/switch/PortConfig.svelte';
  import SwitchAdmin from '$lab/switch/SwitchAdmin.svelte';
  import { swPath } from '$lab/switch/sw.js';
  import { dur, rate, bytes, ago, lazy, poll } from '$lab/sdk.js';
  import { untrack } from 'svelte';
  import { speedText, uplinkPort, portSet } from './hp.js';
  let { data, ctx } = $props();

  let sort = $state(untrack(() => ctx.prefs.get('sort', { key: 'port', dir: 1 })));
  let msort = $state({ key: 'port', dir: 1 });
  let picked = $state(null);
  const port = $derived(data?.ports.find((p) => p.port === picked) || null);
  const up = $derived((data?.ports ?? []).filter((p) => p.up).length);
  const uplink = $derived(uplinkPort(data?.ports));
  const crit = $derived(portSet(ctx.settings.critical_ports));
  const onPort = (n) => (data?.devices ?? []).filter((x) => x.port === n);
  const who = (p) => {
    const ds = onPort(p.port);
    if (p.port === uplink) return `uplink · ${ds.length} behind it`;
    return ds.map((x) => x.name || x.mac).join(', ');
  };
  const status = (p) => (!p.up ? (crit.has(p.port) ? 'bad' : 'off') : (p.speed && p.speed < 1000) || p.duplex === 'half' || p.errGrowth > 0 ? 'warn' : 'ok');
  // config editing logs in to the switch's web UI (one session at a time), so it loads only when asked for
  let editing = $state(false);
  const sw = lazy(() => ctx, () => (editing ? swPath('main', 'state') : null), { keep: true });
  const journal = lazy(() => ctx, () => swPath('main', 'changes'), { keep: true });
  poll(() => { if (journal.data?.pending?.length) { journal.reload(); } }, 5000);
  const canEdit = $derived(ctx.can('POST', swPath('main', 'apply')) !== 'no');
  const web = $derived(!data ? '' : !data.web.enabled ? 'off' : data.web.busy ? 'in use by another admin' : data.web.error ? data.web.error
    : data.web.at ? `read ${ago(data.web.at, ctx.now)} ago` : '–');

  const columns = [
    { key: 'port', label: 'port' },
    { key: 'label', label: 'label', dim: true, phone: false },
    { key: 'speed', label: 'link', align: 'right', desc: true, format: (v, p) => speedText(p) },
    { key: 'vlans', label: 'vlan', phone: false, get: (p) => (p.pvid != null ? `${p.pvid}${p.vlans.length > 1 ? ` (${p.vlans.join(',')})` : ''}` : '–') },
    { key: 'rxRate', label: 'in', align: 'right', desc: true, format: (v, p) => (p.up ? rate(v) : '–') },
    { key: 'txRate', label: 'out', align: 'right', desc: true, phone: false, format: (v, p) => (p.up ? rate(v) : '–') },
    { key: 'errors', label: 'errors', align: 'right', desc: true, phone: false },
    { key: 'who', label: 'connected', get: who, sort: false },
  ];
  const mcols = [
    { key: 'port', label: 'port' },
    { key: 'name', label: 'device', format: (v, x) => v || x.vendor || '?' },
    { key: 'ip', label: 'ip', dim: true, phone: false },
    { key: 'mac', label: 'mac', dim: true },
  ];
  const vcols = [
    { key: 'id', label: 'vlan' },
    { key: 'ports', label: 'member ports', get: (v) => v.ports.join(' '), sort: false },
    { key: 'pvid', label: 'pvid on', dim: true, get: (v) => (data?.ports ?? []).filter((p) => p.pvid === v.id).map((p) => p.port).join(' '), sort: false },
  ];
</script>

{#if !data}<p class="mono dim spin pad">loading switch</p>{:else}
<div class="view fade">
  <Section title="{data.system.name} · hp {data.system.model || 'switch'}" src="hp1810g · {data.system.part} · {data.system.firmware}">
    <Stats cols={6} items={[
      { n: 'ports up', v: `${up}/${data.ports.length}` },
      { n: 'devices', v: data.devices.length },
      { n: 'uptime', v: dur(data.system.uptime) },
      { n: 'ip', v: data.system.ip || '–' },
      { n: 'snmp', v: data.snmp.ok ? 'ok' : 'down', s: data.snmp.ok ? 'ok' : 'bad' },
      { n: 'web ui', v: !data.web.enabled ? 'off' : data.web.busy ? 'in use' : data.web.ok ? 'ok' : 'error', s: data.web.error ? 'warn' : null },
    ]} />
    <span class="mono dim t">hw {data.system.hardware || '?'} · serial {data.system.serial || '?'} · mac {data.system.mac || '?'} · gw {data.system.gateway || '?'} · mgmt vlan {data.system.mgmtVlan || '?'} · web {web}</span>
    <span class="mono dim t">this firmware can change speed/duplex, flow control and the system name — no port enable/disable, no descriptions; SNMP is read-only</span>
    {#if canEdit && !editing}<button class="btn" onclick={() => (editing = true)}>edit config (logs in to the switch's web UI)</button>{/if}
    {#if editing && sw.loading && !sw.data}<span class="mono dim spin t">reading the switch's config</span>{/if}
    {#if editing && sw.error}<span class="mono t bad">config: {sw.error}</span>{/if}
  </Section>

  <Section title="ports · {data.ports.length}" src="hp1810g">
    <Table rows={data.ports} key="port" {columns} bind:sort label="switch ports" {status} muted={(p) => !p.up}
      onrow={(p) => { picked = picked === p.port ? null : p.port; ctx.prefs.set('sort', sort); }} minWidth={560} />
  </Section>

  {#if port}
    <Section title="port {port.port}{port.label ? ' · ' + port.label : ''}" src="port">
      <Stats cols={4} items={[
        { n: 'link', v: speedText(port), s: port.up ? (port.speed && port.speed < 1000 ? 'warn' : 'ok') : crit.has(port.port) ? 'bad' : 'off' },
        { n: 'changed', v: port.changedAgo != null ? `${dur(port.changedAgo)} ago` : '–' },
        { n: 'received', v: bytes(port.rxBytes, 1) }, { n: 'sent', v: bytes(port.txBytes, 1) },
        { n: 'packets in/out', v: `${port.rxPkts.toLocaleString()} / ${port.txPkts.toLocaleString()}` },
        { n: 'errors in/out', v: `${port.rxErr} / ${port.txErr}`, s: port.errGrowth > 0 ? 'warn' : null },
        { n: 'discards in/out', v: `${port.rxDisc} / ${port.txDisc}` },
        { n: 'flow ctl · autoneg', v: `${port.flowControl ? 'on' : 'off'} · ${port.autoneg === false ? 'off' : 'on'}` },
      ]} />
      <Table rows={onPort(port.port)} key="mac" columns={mcols} {ctx} object={(x) => x.object} label="devices on port" empty="nothing learned on this port" />
      {#if sw.data}<PortConfig {ctx} device="main" model={sw.data} portId={port.port} critical={crit.has(port.port)} />{/if}
    </Section>
  {/if}

  {#if sw.data || journal.data?.changes?.length}
    <SwitchAdmin {ctx} device="main" model={sw.data} changes={journal.data} src="hp1810g · web ui" />
  {/if}

  <Section title="vlans" src="hp1810g · web ui">
    <Table rows={data.vlans} key="id" columns={vcols} label="VLANs" empty={data.web.enabled ? 'not read yet' : 'web UI reading is off'} />
  </Section>

  <Section title="mac table · {data.devices.length}" src="hp1810g · bridge-mib">
    <Table rows={data.devices} key="mac" columns={mcols} bind:sort={msort} {ctx} object={(x) => x.object} label="learned MAC addresses" minWidth={420} empty="no MAC addresses learned" />
  </Section>
</div>
{/if}

<style>
  .pad { padding: 16px 20px; }
  .t { font-size: 11px; display: block; }
  .bad { color: var(--bad); }
</style>

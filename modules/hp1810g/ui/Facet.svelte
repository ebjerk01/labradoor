<script>
  // The switch's section in the object panel: system numbers and one line per port that is up or has a label.
  import Section from '$lab/Section.svelte';
  import Stats from '$lab/Stats.svelte';
  import Lines from '$lab/Lines.svelte';
  import { dur, rate } from '$lab/sdk.js';
  import { speedText } from './hp.js';
  let { object, data, ctx } = $props();
  const up = $derived((data?.ports ?? []).filter((p) => p.up));
  const show = $derived((data?.ports ?? []).filter((p) => p.up || p.label));
  const who = (p) => {
    const ds = (data?.devices ?? []).filter((x) => x.port === p.port);
    const named = ds.filter((x) => x.name).map((x) => x.name);
    return ds.length > 3 ? `${ds.length} devices` : named.length ? named.join(', ') : ds.length ? `${ds.length} device${ds.length > 1 ? 's' : ''}` : '';
  };
  const stat = (p) => (p.up ? (p.speed && p.speed < 1000) || p.errGrowth > 0 ? 'warn' : 'ok' : 'off');
</script>

{#if data && object.id === (ctx.settings.object_id || data.system.name)}
  <Section title="switch · {data.system.name}" src="hp1810g · {data.system.firmware}">
    <Stats items={[
      { n: 'ports up', v: `${up.length}/${data.ports.length}` },
      { n: 'devices', v: data.devices.length },
      { n: 'uptime', v: dur(data.system.uptime) },
      { n: 'web ui', v: !data.web.enabled ? 'off' : data.web.busy ? 'in use' : data.web.ok ? 'ok' : 'error', s: data.web.error ? 'warn' : null },
    ]} />
    <span class="mono dim t">hp {data.system.model} {data.system.part} · {data.system.ip} · vlan {data.vlans.map((v) => v.id).join(',') || '?'}</span>
  </Section>
  <Section title="ports" src="hp1810g">
    <Lines items={show.map((p) => ({ p: p.up ? '●' : '○', s: stat(p),
      t: `${p.port}${p.label ? ' ' + p.label : ''} · ${speedText(p)}${p.up ? ` · ↓${rate(p.rxRate)} ↑${rate(p.txRate)}` : ''}${who(p) ? ' · ' + who(p) : ''}` }))} empty="no ports up" />
    {#if ctx.canGo('hp1810g')}<button class="btn" onclick={() => ctx.go('hp1810g')}>open switch view</button>{/if}
  </Section>
{/if}

<style>
  .t { font-size: 11px; }
</style>

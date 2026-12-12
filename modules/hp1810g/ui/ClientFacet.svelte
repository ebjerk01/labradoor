<script>
  // On a UniFi client (client:<mac>): which port of the HP switch it is plugged into, and that port's link.
  import Section from '$lab/Section.svelte';
  import Stats from '$lab/Stats.svelte';
  import { rate } from '$lab/sdk.js';
  import { speedText, uplinkPort } from './hp.js';
  let { object, data, ctx } = $props();
  const dev = $derived((data?.devices ?? []).find((x) => `client:${x.mac}` === object.id));
  // a MAC learned on the uplink is only somewhere behind it: say nothing then
  const port = $derived(dev && dev.port !== uplinkPort(data.ports) ? data.ports.find((p) => p.port === dev.port) : null);
  const shared = $derived(port ? port.macs > 1 : false);
</script>

{#if dev && port}
  <Section title="switch port" src="hp1810g">
    <Stats items={[
      { n: 'switch', v: data.system.name },
      { n: 'port', v: `${port.port}${port.label ? ' ' + port.label : ''}` },
      { n: 'link', v: speedText(port), s: port.up ? 'ok' : 'off' },
      { n: 'traffic', v: port.up ? `↓${rate(port.rxRate)} ↑${rate(port.txRate)}` : '–' },
    ]} />
    {#if shared}<span class="mono dim t">{port.macs} MAC addresses learned on this port</span>{/if}
    {#if ctx.canGo('hp1810g')}<button class="btn" onclick={() => ctx.go('hp1810g')}>open switch view</button>{/if}
  </Section>
{/if}

<style>
  .t { font-size: 11px; }
</style>

<script>
  // The agent's section in the object panel of its VM (same object as the Proxmox guest when that module is set up).
  import Section from '$lab/Section.svelte';
  import Stats from '$lab/Stats.svelte';
  import { objectId, vmState, aiLine, MODES, uptimeText } from './logic.js';
  let { object, data, ctx } = $props();
  const pve = $derived(ctx.peer('proxmox'));
  const st = $derived(vmState(data, pve));
</script>

{#if object.id === objectId(data, pve)}
  <Section title="ai agent" src="agent">
    <Stats cols={3} items={[
      { n: 'agent', v: st.text, s: st.status },
      { n: 'mode', v: data.up ? MODES[data.mode].label : '–' },
      { n: 'up', v: data.up ? uptimeText(data.uptime) : '–' },
    ]} />
    {#if data.up}<p class="mono dim meta">{aiLine(data)} · {data.extras.length ? data.extras.join(', ') : 'no extras'}</p>{/if}
    <button class="lnk" onclick={() => ctx.go('agent')}>details</button>
  </Section>
{/if}

<style>
  .meta { font-size: 11px; margin: 0; }
  .lnk { align-self: flex-start; }
</style>

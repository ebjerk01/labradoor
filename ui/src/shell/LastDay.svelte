<script>
  // The last 24 hours of alerts: how many were open each hour, and what began or ended.
  import { lab } from '$lab/lab.svelte.js';
  import { api } from '$lab/api.js';
  import { ago, clock } from '$lab/fmt.js';
  import { lastDay } from './numbers.js';

  let rows = $state.raw(null), at = $state(0);
  $effect(() => {
    lab.alertRows;   // something began or ended
    const t = setTimeout(async () => {
      try { rows = (await api.get('/api/alerts', { history: 1, limit: 500, since: Math.floor(Date.now() / 1000 - 86400) })).alerts; at = Date.now() / 1000; } catch { /* next time */ }
    }, 500);
    return () => clearTimeout(t);
  });
  const day = $derived(rows ? lastDay(rows, Math.max(lab.now, at)) : null);
  const top = $derived(Math.max(1, ...(day?.bars || []).map((b) => b.n)));
</script>

<div class="sh"><h2 class="cap">~/last 24 hours</h2><span class="mono dim">{#if day}{day.began} new · {day.ended} over{/if}</span></div>
{#if day}
  <div class="bars" role="img" aria-label="Open alerts per hour, at most {top}; now {day.bars.at(-1).n}">
    {#each day.bars as b}<span class="b" title="{clock(b.at)}–{clock(b.at + 3600)}: {b.n} open"><i style:height="{b.n ? Math.max(6, (b.n / top) * 100) : 0}%"></i></span>{/each}
  </div>
  <div class="ax mono dim"><span>{clock(day.bars[0].at)}</span><span>open alerts per hour · most {top}</span><span>now</span></div>
  {#each day.events.slice(0, 6) as e (e.what + e.r.id)}
    {@const go = lab.target(e.r)}
    <div class="ev"><span class="mono dim">{clock(e.at)}</span><span class="mono dim">{e.what}</span>
      <span class="m">{#if go}<button class="lnk" onclick={go.run}>{e.r.title}</button>{:else}{e.r.title}{/if}{#if e.what === 'over'}<span class="mono dim"> after {ago(e.r.first, e.r.resolved)}</span>{/if}</span></div>
  {:else}<div class="mono dim pad">nothing began or ended</div>{/each}
{/if}

<style>
  .sh { padding: 14px 18px 8px; display: flex; justify-content: space-between; align-items: baseline; }
  h2 { margin: 0; font-weight: 400; }
  .sh .mono { font-size: 12px; }
  .bars { display: flex; gap: 2px; height: 44px; margin: 2px 18px 0; border-bottom: 1px solid var(--line); }
  .b { flex: 1; display: flex; align-items: flex-end; }
  .b i { width: 100%; background: var(--dim); border-radius: 2px 2px 0 0; }
  .b:hover i { background: var(--sig); }
  .ax { display: flex; justify-content: space-between; padding: 4px 18px 8px; font-size: 10.5px; }
  .ev { display: grid; grid-template-columns: 40px 32px minmax(0, 1fr); gap: 8px; padding: 4px 18px; align-items: start; font-size: 12px; }
  .ev .mono { font-size: 11px; line-height: 18px; }
  .m, .m .lnk { line-height: 18px; }
  .m { min-width: 0; overflow-wrap: anywhere; }
  .pad { padding: 4px 18px 10px; font-size: 12px; }
</style>

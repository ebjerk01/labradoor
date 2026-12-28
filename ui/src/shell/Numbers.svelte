<script>
  // The overview's numbers: a handful on top (yours, else the best ranked), all of them on demand, each with a star.
  import { lab } from '$lab/lab.svelte.js';
  import Spark from '$lab/Spark.svelte';
  import { statusVar } from '$lab/fmt.js';
  import { alarm } from './severity.js';
  import { numberKey, topKeys, topNumbers, togglePin } from './numbers.js';

  let all = $state(false);
  const pins = $derived(lab.prefs['overview.numbers']);
  const keys = $derived(topKeys(lab.kpis, pins));
  const top = $derived(topNumbers(lab.kpis, pins));
  const rest = $derived(lab.kpis.length - top.length);
  const shown = $derived(all ? lab.kpis : top);
</script>

{#if lab.kpis.length}
  <section class="kpis" class:all aria-label="Summary">
    {#each shown as k, i (numberKey(k) + (all ? i : ''))}
      {@const go = lab.target(k)}
      {@const id = numberKey(k)}
      {#snippet body()}
        <span class="cap kl">{k.label}{#if go && !all}<span class="arr" aria-hidden="true">→</span>{/if}</span>
        <span class="vline"><span class="mono v" style:color={alarm(k.status) ? statusVar(k.status) : 'var(--ink)'}>{k.value}</span><span class="mono dim sub">{k.sub || ''}</span></span>
        {#if k.spark}<Spark values={k.spark} color={alarm(k.status) ? statusVar(k.status) : 'var(--dim)'} />{/if}
      {/snippet}
      <div class="cell">
        {#if go}<button class="kpi go" onclick={go.run} title="open {go.to}">{@render body()}</button>
        {:else}<div class="kpi">{@render body()}</div>{/if}
        {#if all}<button class="star" class:on={keys.includes(id)} aria-pressed={keys.includes(id)} aria-label="{k.label} ({k.module}) on top"
          title={keys.includes(id) ? 'take off the top row' : 'keep on the top row'} onclick={() => lab.savePref('overview.numbers', togglePin(lab.kpis, pins, id))}>{keys.includes(id) ? '★' : '☆'}</button>{/if}
      </div>
    {/each}
  </section>
  {#if rest > 0 || all}
    <div class="foot mono">
      <button class="lnk dim" aria-expanded={all} onclick={() => (all = !all)}>{all ? '▾ only the starred' : `▸ all ${lab.kpis.length} numbers`}</button>
      {#if all && Array.isArray(pins)}<button class="lnk dim" onclick={() => lab.savePref('overview.numbers', null)}>back to the default</button>{/if}
    </div>
  {/if}
{/if}

<style>
  .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); }
  .cell { position: relative; display: flex; min-width: 0; border-right: 1px solid var(--line); border-bottom: 1px solid var(--line); }
  .kpi { flex: 1; min-width: 0; padding: 14px 20px; border: none; background: transparent; display: flex; flex-direction: column; gap: 4px; text-align: left; color: var(--ink); }
  .kl { display: flex; gap: 6px; align-items: baseline; }
  .all .kl { padding-right: 18px; }
  .arr { margin-left: auto; color: var(--faint); transition: transform .15s, color .15s; }
  .kpi.go { cursor: pointer; }
  .kpi.go:hover, .kpi.go:focus-visible { background: var(--raise); }
  .kpi.go:hover .arr, .kpi.go:focus-visible .arr { color: var(--sig); transform: translateX(2px); }
  .vline { display: flex; align-items: baseline; gap: 2px 8px; flex-wrap: wrap; min-width: 0; }
  .v { font-size: 26px; font-weight: 500; letter-spacing: -.03em; white-space: nowrap; }
  .sub { font-size: 12px; }
  .star { position: absolute; top: 6px; right: 6px; width: 28px; height: 28px; padding: 0; border: none; border-radius: 4px; background: none; color: var(--dim); font-size: 15px; }
  .star:hover { background: var(--raise); color: var(--ink); }
  .star.on { color: var(--sig); }
  .foot { display: flex; gap: 18px; padding: 7px 20px; border-bottom: 1px solid var(--line); font-size: 11.5px; }
  .foot .lnk { color: var(--dim); }
  .foot .lnk:hover { color: var(--ink); }
  @media (max-width: 700px) {
    .kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .cell:nth-child(2n) { border-right: none; }
    .kpi { padding: 10px 16px; }
    .v { font-size: 22px; }
    .foot { padding: 11px 16px; }
  }
</style>

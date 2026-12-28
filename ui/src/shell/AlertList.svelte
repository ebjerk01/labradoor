<script>
  // Open alerts: first the ones that need someone, then a fold with those somebody acknowledged or snoozed.
  import { lab } from '$lab/lab.svelte.js';
  import AlertRow from './AlertRow.svelte';
  import { alertKey, isQuiet } from './alert-state.js';

  let { alerts, max = 100, source = true, grid = false, none = 'all quiet ●' } = $props();
  const needs = $derived(alerts.filter((a) => !isQuiet(a)));
  const quiet = $derived(alerts.filter(isQuiet));
  let more = $state(false), open = $state(false);
</script>

<div class:grid>
  {#each more ? needs : needs.slice(0, max) as a (alertKey(a))}<AlertRow {a} {source} />{/each}
</div>
{#if !needs.length && none}<div class="mono dim pad">{lab.lastRefresh ? none : 'loading …'}</div>{/if}
{#if needs.length > max}<button class="mono fold" aria-expanded={more} onclick={() => (more = !more)}>{more ? '▾ only the first' : '▸'} {more ? max : `${needs.length - max} more`}</button>{/if}
{#if quiet.length}
  <button class="mono fold" aria-expanded={open} onclick={() => (open = !open)}>{open ? '▾' : '▸'} {quiet.length} acknowledged or snoozed</button>
  {#if open}<div class:grid>{#each quiet as a (alertKey(a))}<AlertRow {a} {source} />{/each}</div>{/if}
{/if}

<style>
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 380px), 1fr)); column-gap: 1px; }
  .pad { padding: 14px 18px; font-size: 12px; }
  .fold { display: block; width: 100%; padding: 9px 18px; border: none; border-bottom: 1px solid var(--q); background: none; color: var(--dim); font-size: 11.5px; text-align: left; }
  .fold:hover { background: var(--raise); color: var(--ink); }
</style>

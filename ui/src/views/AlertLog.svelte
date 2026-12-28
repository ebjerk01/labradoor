<script>
  import { untrack } from 'svelte';
  // ~/alert-log — every alert Labradoor saw in the last 90 days: when, how long, and what people did about it.
  import { lab } from '$lab/lab.svelte.js';
  import { api } from '$lab/api.js';
  import Glyph from '$lab/Glyph.svelte';
  import { ago } from '$lab/fmt.js';

  const PAGE = 100;
  let rows = $state([]), more = $state(false), busy = $state(false);
  let mod = $state(''), q = $state('');
  const names = $derived(Object.fromEntries(lab.active.map((m) => [m.id, m.name || m.id])));
  const shown = $derived(q ? rows.filter((r) => `${r.title} ${r.detail} ${r.module} ${r.object || ''} ${r.note || ''} ${r.acked_by || ''} ${r.assignee || ''}`.toLowerCase().includes(q.toLowerCase())) : rows);

  let asked = 0;
  async function load(before) {
    const n = ++asked;
    busy = true;
    try {
      const r = (await api.get('/api/alerts', { history: 1, limit: PAGE, ...(before ? { before } : {}), ...(mod ? { module: mod } : {}) })).alerts;
      if (n !== asked) return;
      rows = before ? [...rows, ...r] : r;
      more = r.length === PAGE;
    } catch (e) { lab.notify(e.message, 'bad'); }
    busy = false;
  }
  $effect(() => { mod; untrack(() => load()); });
  $effect(() => { if (lab.alertRows.length) untrack(() => { if (!busy && rows.length <= PAGE) load(); }); });   // an alert came or went

  const ts = (t) => new Date(t * 1000).toLocaleString('nb-NO', { dateStyle: 'short', timeStyle: 'short' });
  const what = (r) => [r.acked_by && `acknowledged by ${r.acked_by}`, r.snooze_by && `snoozed by ${r.snooze_by}`, r.assignee && `assigned to ${r.assignee}`].filter(Boolean).join(' · ');
</script>

<div class="fade">
  <div class="bar">
    <span class="cap">~/alert-log · {shown.length}{more ? '+' : ''}</span>
    <select class="btn mono" bind:value={mod} aria-label="Module">
      <option value="">all modules</option>
      {#each Object.entries(names).sort((a, b) => a[1].localeCompare(b[1])) as [id, name]}<option value={id}>{name}</option>{/each}
    </select>
    <input class="field mono" placeholder="$ grep …" bind:value={q} aria-label="Filter" />
  </div>
  {#each shown as r (r.id)}
    {@const go = lab.target(r)}
    <div class="r row" class:over={r.resolved}>
      <Glyph status={r.status} />
      <div class="m">
        {#if go}<button class="lnk t" onclick={go.run} title="open {go.to}">{r.title}</button>{:else}<span class="t">{r.title}</span>{/if}
        {#if r.detail}<span class="mono dim d" title={r.detail}>{r.detail}</span>{/if}
        {#if what(r)}<span class="mono dim">{what(r)}</span>{/if}
        {#if r.note}<span>“{r.note}” <span class="mono dim">{r.note_by}</span></span>{/if}
      </div>
      <span class="mono dim w">{ts(r.first)}</span>
      <span class="mono w" class:dim={r.resolved}>{r.resolved ? `lasted ${ago(r.first, r.resolved)}` : 'open now'}</span>
      <span class="mono dim w">{names[r.module] || r.module}</span>
    </div>
  {:else}
    <p class="mono dim pad">{busy ? 'loading …' : q || mod ? 'nothing matches' : 'no alerts yet'}</p>
  {/each}
  {#if more}<button class="btn more" disabled={busy} onclick={() => load(rows.at(-1).id)}>load older</button>{/if}
  <p class="dim pad">Alerts are recorded while an admin or the owner has Labradoor open, and kept for 90 days.</p>
</div>

<style>
  .bar { display: flex; align-items: center; gap: 12px; padding: 12px 20px; border-bottom: 1px solid var(--line); flex-wrap: wrap; }
  .bar .cap { margin-right: auto; }
  .bar input { max-width: 260px; padding: 6px 10px; font-size: 12px; }
  .bar select { background: var(--bg); }
  .r { display: grid; grid-template-columns: 14px minmax(0, 1fr) 120px 100px 110px; gap: 10px; padding: 8px 20px; border-bottom: 1px solid var(--q); align-items: start; font-size: 12px; }
  .m { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
  .m .mono { font-size: 11px; }
  .t { font-size: 13px; overflow-wrap: anywhere; }
  .d { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .w { font-size: 11.5px; overflow: hidden; text-overflow: ellipsis; }
  .more { margin: 12px 20px; }
  .pad { padding: 14px 20px; font-size: 12px; margin: 0; }
  @media (max-width: 700px) {
    .r { grid-template-columns: 14px auto auto minmax(0, 1fr); }
    .m { grid-column: 2 / -1; }
    .w:nth-child(3) { grid-column: 2; }
  }
</style>

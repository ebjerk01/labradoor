<script>
  // "where is" a MAC, an IP address or a host name → switch + port (GET /api/locate): the current MAC tables, UniFi's
  // clients (IP/name → MAC) and the in-memory MAC-table history (port moves). Also in Ctrl-K: "where is …".
  import Section from '$lab/Section.svelte';
  import { ago, errText } from '$lab/sdk.js';
  import { placeText, whereSub } from './netmgmt.js';
  let { ctx, onpick } = $props();

  let q = $state(''), busy = $state(false), ans = $state(null), err = $state('');
  async function find(e) {
    e?.preventDefault();
    const t = q.trim();
    if (!t) return;
    busy = true; err = '';
    try { ans = await ctx.api.get('/api/locate', { q: t }); } catch (x) { err = errText(x); ans = null; }
    busy = false;
  }
</script>

<Section title="where is" src="netmgmt · MAC tables{ans?.clients?.used ? ' + UniFi' : ''}">
  <form class="row" onsubmit={find}>
    <input class="field mono" bind:value={q} placeholder="MAC, IP or host name" aria-label="where is: MAC, IP or host name" maxlength="100" />
    <button class="btn" disabled={busy || !q.trim()}>{busy ? 'looking…' : 'find'}</button>
  </form>
  {#if err}<span class="mono t bad">{err}</span>{/if}
  {#if ans}
    {#each ans.results as r, i (i)}
      <button class="lnk res mono" onclick={() => onpick?.(r.device)} title="open {r.deviceName || r.device}">
        <span class={r.edge ? 'ok' : 'dim'}>{r.edge ? '●' : '○'}</span> {placeText(r)}
        <span class="dim">· {whereSub(r, ctx.now)}</span>
        {#if r.moves?.length > 1}<span class="dim"> · moves: {r.moves.map((m) => `${m.device}/${m.port} ${ago(m.at, ctx.now)} ago`).join(' → ')}</span>{/if}
      </button>
    {:else}
      <span class="mono t dim">{ans.q}: not in any MAC table ({ans.tables} switch{ans.tables === 1 ? '' : 'es'} with one, {ans.samples} samples){ans.clients?.why ? ` · UniFi not asked: ${ans.clients.why}` : ''}</span>
    {/each}
  {/if}
</Section>

<style>
  .row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
  .row input { flex: 1; min-width: 16ch; max-width: 40ch; }
  .t { font-size: 11px; display: block; }
  .res { display: block; text-align: left; font-size: 11.5px; padding: 2px 0; }
  .bad { color: var(--bad); }
  .ok { color: var(--ok); }
</style>

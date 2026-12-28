<script>
  // A device's config backups (phase 3): the last backup, the history (one commit per change in the private Forgejo
  // repo), a diff between versions or against the known-good mark, and for the owner "back up now" and "mark
  // known-good". Backups only READ the switch; nothing here changes it.
  import Section from '$lab/Section.svelte';
  import Table from '$lab/Table.svelte';
  import { ago, lazy, errText } from '$lab/sdk.js';
  import { backupText, diffLines, shortSha } from './netmgmt.js';
  let { ctx, dev } = $props();

  const base = $derived(`/api/devices/${encodeURIComponent(dev.id)}/config`);
  const hist = lazy(() => ctx, () => `${base}/history`, { keep: true });
  let diff = $state(null);
  let text = $state(null);
  let busy = $state(false);
  const owner = $derived(ctx.role === 'owner');
  const kg = $derived(hist.data?.knownGood || null);
  const b = $derived(hist.data?.backup || {});
  const rows = $derived((hist.data?.commits || []).map((c, i) => ({ ...c, i, kg: c.commit === kg })));

  const columns = [
    { key: 'at', label: 'when', format: (v) => (v ? `${ago(Date.parse(v) / 1000, ctx.now)} ago` : '–') },
    { key: 'commit', label: 'commit', format: (v, r) => `${shortSha(v)}${r.kg ? ' ★ known-good' : ''}` },
    { key: 'message', label: 'what', dim: true },
  ];

  async function showDiff(params, label) {
    busy = true; text = null;
    try { diff = { label, ...(await ctx.api.get(`${base}/diff`, params)) }; } catch (e) { ctx.notify(errText(e), 'bad'); }
    busy = false;
  }
  async function showText(commit) {
    busy = true; diff = null;
    try { text = await ctx.api.get(base, commit ? { commit } : {}); } catch (e) { ctx.notify(errText(e), 'bad'); }
    busy = false;
  }
  async function backupNow() {
    busy = true;
    try {
      const r = await ctx.api.post(`${base}/backup`, {});
      ctx.notify(r.backup?.busy ? `${dev.name}: someone is logged in to it, tried again later` : `${dev.name}: ${r.backup?.changed ? 'config changed: committed' : 'backed up, no change'}`);
      hist.reload();
    } catch (e) { ctx.notify(errText(e), 'bad'); }
    busy = false;
  }
  async function markGood(commit) {
    if (!await ctx.confirm(`Mark ${shortSha(commit)} as ${dev.name}'s known-good config? Drift alerts compare the running config with it.`, { action: 'mark known-good' })) return;
    busy = true;
    try { await ctx.api.post(`${base}/known-good`, { commit }); ctx.notify(`${dev.name}: ${shortSha(commit)} is known-good`); hist.reload(); }
    catch (e) { ctx.notify(errText(e), 'bad'); }
    busy = false;
  }
</script>

<Section title="config backups" src="netmgmt · forgejo">
  {#if hist.error}<span class="mono t dim">{hist.error}</span>
  {:else if hist.data}
    <span class="mono t {b.ok === false ? 'bad' : ''}">{backupText(b, ctx.now)}{b.drift ? ' · ■ differs from known-good' : b.drift === false ? ' · same as known-good' : ''}</span>
    <div class="acts">
      {#if owner}<button class="btn" disabled={busy} onclick={backupNow}>back up now</button>{/if}
      {#if rows.length > 1}<button class="btn" disabled={busy} onclick={() => showDiff({}, 'newest vs the one before')}>last change</button>{/if}
      {#if kg}<button class="btn" disabled={busy} onclick={() => showDiff({ from: 'known-good' }, 'known-good vs newest')}>diff vs known-good</button>{/if}
      {#if rows.length}<button class="btn" disabled={busy} onclick={() => showText(null)}>show newest</button>{/if}
      {#if owner && rows.length && rows[0].commit !== kg}<button class="btn" disabled={busy} onclick={() => markGood(rows[0].commit)}>mark newest known-good</button>{/if}
    </div>
    {#if rows.length}
      <Table {rows} key="commit" {columns} label="config history" onrow={(r) => showDiff({ to: r.commit }, `${shortSha(r.commit)} vs the one before`)} minWidth={420} />
    {:else}<span class="mono dim t">no backup yet</span>{/if}
  {:else}<span class="mono dim spin t">loading</span>{/if}
</Section>

{#if diff}
  <Section title="diff · {diff.label}" src="+{diff.plus} −{diff.minus}">
    <div class="acts"><button class="btn" onclick={() => (diff = null)}>close</button>
      {#if owner && diff.to && diff.to !== kg}<button class="btn" disabled={busy} onclick={() => markGood(diff.to)}>mark {shortSha(diff.to)} known-good</button>{/if}</div>
    {#if !diff.diff}<span class="mono dim t">no difference</span>{/if}
    <pre class="mono diff">{#each diffLines(diff.diff) as l}<span class={l.kind}>{l.text}
</span>{/each}</pre>
  </Section>
{/if}
{#if text}
  <Section title="config · {dev.name}" src="secrets redacted">
    <div class="acts"><button class="btn" onclick={() => (text = null)}>close</button></div>
    <pre class="mono diff">{text.text}</pre>
  </Section>
{/if}

<style>
  .t { font-size: 11px; display: block; }
  .bad { color: var(--bad); }
  .acts { display: flex; gap: 8px; flex-wrap: wrap; margin: 4px 0; }
  .diff { font-size: 11px; overflow: auto; max-height: 60vh; white-space: pre; margin: 0; }
  .add { color: var(--ok); }
  .del { color: var(--bad); }
  .hunk { color: var(--dim, #888); }
</style>

<script>
  // A config collection (manifest config.collections): the items, and add / edit / remove one with the connector's
  // test before saving ("save anyway" after a failed test). Settings → module → connection uses it for every
  // collection; a module can use it too with ctx.collection(key). Secrets are write-only (set / not set).
  //   coll: the gateway's view ({key, label, fields, items, ...}); api: collectionApi(mid, key) / ctx.collection(key)
  import ConfigField from './ConfigField.svelte';
  import { shownValue, changedValues, missingFields, itemSummary, resultText } from './collection.js';
  //   confirm: (question, {action}) → a promise of true/false (ctx.confirm); without it the browser asks
  let { coll, api, editable = false, onchanged = undefined, notify = undefined, confirm = (q) => globalThis.confirm(q) } = $props();

  let cur = $state(null);           // the collection view (updated by every save)
  let editing = $state(null);       // null | 'new' | item id
  let draft = $state({});
  let newId = $state('');
  let busy = $state('');
  let result = $state(null);
  let failedSave = $state(false);
  $effect(() => { cur = coll; });
  const view = $derived(cur || coll);
  const item = $derived(editing && editing !== 'new' ? view.items.find((x) => x.id === editing) : null);
  const missing = $derived(editing ? missingFields(view.fields, item, draft) : []);
  const say = (t, k) => notify?.(t, k);

  function open(id) { editing = editing === id ? null : id; draft = {}; result = null; failedSave = false; newId = ''; }

  async function run(kind, force = false) {
    busy = kind; result = null; failedSave = false;
    const values = changedValues(view.fields, item, draft);
    try {
      if (kind === 'test') {
        const r = await api.test(editing === 'new' ? fullValues() : values, item?.id || null);
        result = r.test || { ok: false, error: r.missing?.length ? `missing: ${r.missing.join(', ')}` : 'no test' };
      } else {
        const r = editing === 'new' ? await api.add(fullValues(), { id: newId.trim() || undefined, force })
          : await api.edit(item.id, values, { force });
        cur = r; result = r.test;
        say(`${view.label}: ${editing === 'new' ? `${r.id} added` : `${item.id} saved`} ✓`);
        editing = null; draft = {};
        onchanged?.(r);
      }
    } catch (e) {
      if (e.status === 422) { result = e.body?.test; failedSave = true; } else { result = { ok: false, error: e.message }; }
    }
    busy = '';
  }

  // a new item: every value the form shows (defaults included), secrets only when typed
  function fullValues() {
    const out = {};
    for (const f of view.fields) {
      const v = shownValue(f, null, draft);
      if (f.type === 'secret') { if (draft[f.key]) out[f.key] = draft[f.key]; continue; }
      if (v === '' || v == null) continue;
      out[f.key] = v;
    }
    return out;
  }

  async function remove(it) {
    if (!await confirm(`Remove ${itemSummary(view, it).title} (${it.id})? Its stored secrets are deleted too.`, { action: 'remove' })) return;
    busy = 'remove';
    try { cur = await api.remove(it.id); say(`${view.label}: ${it.id} removed`); editing = null; onchanged?.(cur); }
    catch (e) { say(`${view.label}: ${e.message}`, 'bad'); }
    busy = '';
  }
</script>

<div class="coll">
  <div class="hd"><span class="mono lbl">{view.label} · {view.items.length}</span>
    {#if view.help}<span class="dim small">{view.help}</span>{/if}</div>
  {#each view.items as it (it.id)}
    {@const s = itemSummary(view, it)}
    <div class="row">
      <button class="lnk mono it" aria-expanded={editing === it.id} onclick={() => open(it.id)}>{editing === it.id ? '▾' : '▸'} {s.title}</button>
      <span class="mono dim small">{it.id}{s.text ? ' · ' + s.text : ''}{s.secrets.length ? ' · set: ' + s.secrets.join(', ') : ''}</span>
      {#if editable}<button class="btn small" disabled={!!busy} onclick={() => remove(it)}>remove</button>{/if}
    </div>
    {#if editing === it.id}{@render form()}{/if}
  {/each}
  {#if !view.items.length}<span class="mono dim small">none yet</span>{/if}
  {#if editable && editing !== 'new' && view.items.length < view.max}
    <button class="btn small add" onclick={() => open('new')}>+ add</button>
  {/if}
  {#if editing === 'new'}{@render form()}{/if}
</div>

{#snippet form()}
  <div class="form">
    {#if editing === 'new'}
      <label class="fl"><span class="mono lbl">id</span>
        <input class="field mono" placeholder="from the {view.title || 'name'} (a-z 0-9 - _)" bind:value={newId} /></label>
    {/if}
    {#each view.fields as f (f.key)}
      <ConfigField {f} value={shownValue(f, item, draft)} isSet={!!item?.set?.[f.key]} disabled={!editable}
        onchange={(v) => (draft[f.key] = v)} />
    {/each}
    {#if editable}
      <div class="acts">
        {#if view.testable}<button class="btn" disabled={!!busy || missing.length > 0} onclick={() => run('test')}>{busy === 'test' ? 'testing…' : 'test'}</button>{/if}
        <button class="btn primary" disabled={!!busy || missing.length > 0 || (editing !== 'new' && !Object.keys(changedValues(view.fields, item, draft)).length)}
          onclick={() => run('save')}>{busy === 'save' ? 'saving…' : editing === 'new' ? 'add' : 'save'}</button>
        {#if failedSave}<button class="btn" onclick={() => run('save', true)}>save anyway</button>{/if}
        <button class="btn" onclick={() => open(null)}>cancel</button>
        {#if missing.length}<span class="mono warn small">needs {missing.join(', ')}</span>{/if}
        {#if result}<span class="mono small {result.ok ? 'ok' : 'bad'}">{resultText(result)}</span>{/if}
      </div>
    {/if}
  </div>
{/snippet}

<style>
  .coll { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
  .hd { display: flex; gap: 10px; align-items: baseline; flex-wrap: wrap; }
  .lbl { font-size: 12px; color: var(--dim); }
  .row { display: flex; gap: 10px; align-items: baseline; flex-wrap: wrap; }
  .it { font-size: 12px; }
  .small { font-size: 11.5px; }
  .form { display: flex; flex-direction: column; gap: 8px; padding: 8px 0 8px 14px; border-left: 2px solid var(--line); }
  .fl { display: grid; grid-template-columns: 150px minmax(0, 360px); gap: 4px 12px; align-items: center; }
  .field { padding: 5px 8px; font-size: 12px; }
  .acts { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
  .add { align-self: flex-start; }
  @media (max-width: 700px) { .fl { grid-template-columns: 1fr; } }
</style>

<script>
  // ~/links — a start page of your own: groups of links you add by hand (name, url, note, icon, status from an object),
  // plus "services": every object a module offers an "open" link for. Saved per account (pref `links.groups`).
  // Nothing here leaves lab's CSP (connect-src/img-src 'self'): icons are letters, emoji or the shell's own icon set,
  // and "is it up" comes from a module object the link is tied to (its status glyph; the ⓘ opens it).
  // Edit mode: rename/remove groups, add/edit/remove links, drag a link to reorder it or move it to another group.
  // Import links (JSON): an export of this page (a list of groups, or `{"groups": […]}`), or a dashboard layout with pages of widgets
  // (`{"pages": [{"widgets": [{"type": "links", …}]}]}`): each links widget becomes a group.
  import { lab } from '$lab/lab.svelte.js';
  import Icon from '$lab/Icon.svelte';
  import Glyph from '$lab/Glyph.svelte';
  import { safeUrl } from '$lab/fmt.js';
  import { ICONS } from '$lab/icons.js';
  import { api } from '$lab/api.js';

  const KEY = 'links.groups';
  const uid = () => Math.random().toString(36).slice(2, 9);
  const groups = $derived(Array.isArray(lab.prefs[KEY]) ? lab.prefs[KEY] : []);
  const showServices = $derived(lab.prefs['links.services'] !== false);
  let edit = $state(false);
  let q = $state('');
  let form = $state(null);     // {gid, id?, name, href, desc, icon, check}
  let importing = $state(false);
  let importText = $state('');
  let drag = $state(null);     // {gid, id}

  const save = (next) => lab.savePref(KEY, next);
  const clone = () => structuredClone($state.snapshot(groups));
  const host = (u) => { try { return new URL(u).host; } catch { return u; } };
  const ICON_NAMES = Object.keys(ICONS);
  const objList = $derived([...lab.objects.values()].map((o) => ({ id: o.id, name: o.name, kind: o.kind || o.type || '' }))
    .sort((a, b) => a.name.localeCompare(b.name)));
  const match = (l) => !q || `${l.name} ${l.desc || ''} ${l.href}`.toLowerCase().includes(q.toLowerCase());

  // owner: every connected module's own web address (its `public_url` / `web_url` / `url` config field), so what is
  // set up shows here without typing it in. Read once per visit from /api/config (non-secret values only).
  let modLinks = $state([]);
  async function loadModLinks() {
    if (lab.role !== 'owner') return;
    try {
      const { modules } = await api.get('/api/settings');
      const on = modules.filter((m) => m.enabled && !m.needsSetup && m.configurable);
      const got = await Promise.allSettled(on.map((m) => api.get(`/api/config/${m.id}`).then((c) => ({ m, c }))));
      modLinks = got.filter((r) => r.status === 'fulfilled').map(({ value: { m, c } }) => {
        const val = (k) => c.fields.find((f) => f.key === k && f.value)?.value;
        const href = safeUrl(val('public_url') || val('web_url') || val('url'));
        return href && { id: `mod:${m.id}`, name: m.name, desc: host(href), href, icon: lab.registry?.modules?.find((x) => x.id === m.id)?.icon || '',
          status: m.health?.up === false ? 'bad' : 'ok', object: lab.objects.has(m.id) ? m.id : undefined };
      }).filter(Boolean);
    } catch { modLinks = []; }
  }
  $effect(() => { if (showServices) loadModLinks(); });

  // links can also be added from outside (an admin script, another device): re-read them every minute and on focus,
  // unless you are editing — so this tab never saves over them with an old copy
  async function reread() {
    if (edit || form || document.hidden) return;
    try { const r = await api.get('/api/prefs'); const v = r.prefs?.[KEY]; if (Array.isArray(v)) lab.prefs[KEY] = v; } catch { /* offline */ }
  }
  $effect(() => {
    const iv = setInterval(reread, 60000);
    window.addEventListener('focus', reread);
    return () => { clearInterval(iv); window.removeEventListener('focus', reread); };
  });

  // services: connected modules + objects a module can open in a browser (an action with a url and no API call)
  const services = $derived.by(() => {
    if (!showServices) return [];
    const origin = (u) => { try { return new URL(u).origin; } catch { return u; } };
    const out = [...modLinks];
    for (const o of lab.objects.values()) {
      for (const a of lab.actions(o)) {
        if (!a.url || a.method) continue;
        const href = safeUrl(a.url);
        if (href && !out.some((x) => x.href === href || (x.id.startsWith('mod:') && origin(x.href) === origin(href)))) out.push({ id: o.id, name: o.name, desc: a.label, href, status: o.status, object: o.id });
      }
    }
    return out.sort((a, b) => a.name.localeCompare(b.name));
  });
  const mine = $derived(new Set(groups.flatMap((g) => g.links || []).map((l) => l.href)));


  function addGroup() { save([...clone(), { id: uid(), title: 'New group', links: [] }]); edit = true; }
  function renameGroup(gid, title) { const g = clone(); const x = g.find((y) => y.id === gid); if (x) { x.title = title.trim() || 'Untitled'; save(g); } }
  function removeGroup(gr) {
    if ((gr.links || []).length && !confirm(`Remove "${gr.title}" and its ${gr.links.length} links?`)) return;
    save(clone().filter((y) => y.id !== gr.id));
  }
  function moveGroup(gid, d) {
    const g = clone(); const i = g.findIndex((y) => y.id === gid); const j = i + d;
    if (i < 0 || j < 0 || j >= g.length) return; [g[i], g[j]] = [g[j], g[i]]; save(g);
  }
  function openForm(gid, l = null) {
    form = l ? { gid, id: l.id, name: l.name, href: l.href, desc: l.desc || '', icon: l.icon || '', object: l.object || '' }
      : { gid, name: '', href: 'https://', desc: '', icon: '', object: '' };
  }
  function submit(e) {
    e.preventDefault();
    const href = safeUrl(form.href.trim());
    if (!href) { lab.notify('that is not an http(s) link', 'bad'); return; }
    const g = clone(); const gr = g.find((y) => y.id === form.gid); if (!gr) return;
    const item = { id: form.id || uid(), name: form.name.trim() || host(href), href, desc: form.desc.trim(), icon: form.icon.trim(), ...(form.object ? { object: form.object } : {}) };
    gr.links = form.id ? gr.links.map((l) => (l.id === form.id ? item : l)) : [...(gr.links || []), item];
    save(g); form = null;
  }
  function removeLink(gid, id) { const g = clone(); const gr = g.find((y) => y.id === gid); gr.links = gr.links.filter((l) => l.id !== id); save(g); form = null; }
  function dropOn(gid, beforeId) {
    if (!drag) return;
    const g = clone(); const from = g.find((y) => y.id === drag.gid); const to = g.find((y) => y.id === gid);
    const item = from?.links.find((l) => l.id === drag.id); if (!item || !to) return;
    from.links = from.links.filter((l) => l.id !== drag.id);
    const at = beforeId ? to.links.findIndex((l) => l.id === beforeId) : -1;
    to.links.splice(at < 0 ? to.links.length : at, 0, item);
    drag = null; save(g);
  }

  function doImport() {
    let d;
    try { d = JSON.parse(importText); } catch { lab.notify('not JSON', 'bad'); return; }
    const pick = (l) => ({ id: uid(), name: String(l.name || '').slice(0, 80), href: safeUrl(l.href || l.url || ''), desc: String(l.desc || '').slice(0, 120),
      icon: ICONS[l.icon] || [...String(l.icon || '')].length <= 2 ? String(l.icon || '') : '', ...(typeof l.object === 'string' ? { object: l.object } : {}) });
    let add = [];
    if (Array.isArray(d)) add = d;  // this page's own export
    else if (Array.isArray(d.groups)) add = d.groups;
    else if (Array.isArray(d.pages)) add = d.pages.flatMap((p) => p.widgets || p.items || []).filter((w) => w.type === 'links').map((w) => ({ title: w.title, links: w.items || [] }));
    add = add.map((gr) => ({ id: uid(), title: String(gr.title || gr.name || 'Imported').slice(0, 60), links: (gr.links || gr.items || []).map(pick).filter((l) => l.href) })).filter((gr) => gr.links.length);
    if (!add.length) { lab.notify('no links found in that file', 'bad'); return; }
    save([...clone(), ...add]); importing = false; importText = '';
    lab.notify(`imported ${add.length} groups ✓`);
  }
  function doExport() {
    const blob = new Blob([JSON.stringify($state.snapshot(groups), null, 1)], { type: 'application/json' });
    const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = 'labradoor-links.json'; a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }
</script>

{#snippet tile(l, gid = null)}
  {@const o = l.object ? lab.objects.get(l.object) : null}
  {@const st = l.status || (l.object ? o?.status || 'unknown' : null)}
  <div class="tile" class:drag={drag?.id === l.id} draggable={edit && !!gid} role="listitem"
    ondragstart={() => (drag = { gid, id: l.id })} ondragend={() => (drag = null)}
    ondragover={(e) => { if (drag && gid) e.preventDefault(); }} ondrop={(e) => { e.preventDefault(); e.stopPropagation(); dropOn(gid, l.id); }}>
    <a class="hit" href={l.href} target="_blank" rel="noopener noreferrer" onclick={(e) => { if (edit && gid) { e.preventDefault(); openForm(gid, l); } }}>
      <span class="ico">
        {#if l.icon && ICONS[l.icon]}<span class="sym"><Icon name={l.icon} size={17} /></span>
        {:else if l.icon}<span class="emo">{l.icon}</span>
        {:else}<span class="letter">{(l.name || host(l.href)).slice(0, 1).toUpperCase()}</span>{/if}
      </span>
      <span class="txt">
        <span class="nm">{l.name}</span>
        <span class="mono ds">{l.desc || host(l.href)}</span>
      </span>
    </a>
    {#if st}<span class="st"><Glyph status={st} size={10} /></span>{/if}
    {#if o}<button class="info" aria-label="Details of {l.name}" title="details" onclick={() => lab.open(l.object)}><Icon name="activity" size={12} /></button>{/if}
    {#if edit && gid}<button class="info" aria-label="Edit {l.name}" onclick={() => openForm(gid, l)}><Icon name="wrench" size={12} /></button>{/if}
  </div>
{/snippet}

<datalist id="lk-icons">{#each ICON_NAMES as n}<option value={n}></option>{/each}</datalist>

<div class="lk fade">
  <header class="hd">
    <div class="ttl">
      <h1>Links</h1>
      <span class="mono dim">{groups.reduce((n, g) => n + (g.links?.length || 0), 0)} links · {groups.length} groups · only you</span>
    </div>
    <input class="field mono q" placeholder="$ grep links…" bind:value={q} aria-label="Filter links" />
    <div class="acts">
      {#if edit}
        <button class="btn" onclick={addGroup}>+ group</button>
        <button class="btn" onclick={() => (importing = !importing)}>import</button>
        <button class="btn" onclick={doExport} disabled={!groups.length}>export</button>
        <button class="btn" onclick={() => lab.savePref('links.services', !showServices)}>{showServices ? 'hide' : 'show'} services</button>
      {/if}
      <button class="btn" class:primary={edit} aria-pressed={edit} onclick={async () => { if (!edit) await reread(); edit = !edit; form = null; }}>{edit ? 'done' : 'edit'}</button>
    </div>
  </header>

  {#if importing}
    <div class="card imp">
      <p class="dim">Paste JSON: a file exported from this page, a list of groups (<span class="mono">{'[ { "title": "…", "links": [ … ] } ]'}</span>), or a dashboard layout with pages of widgets, where each links widget becomes a group.</p>
      <textarea class="field mono" rows="6" bind:value={importText} placeholder={'[ { "title": "…", "links": [ { "name": "…", "href": "https://…" } ] } ]'} aria-label="Import JSON"></textarea>
      <div class="row"><button class="btn primary" onclick={doImport} disabled={!importText.trim()}>import</button><button class="btn" onclick={() => (importing = false)}>cancel</button></div>
    </div>
  {/if}

  <div class="groups">
    {#each groups as g, gi (g.id)}
      {@const shown = (g.links || []).filter(match)}
      {#if edit || shown.length || !q}
        <section class="card" ondragover={(e) => { if (drag) e.preventDefault(); }} ondrop={(e) => { e.preventDefault(); dropOn(g.id, null); }}>
          <div class="gh">
            {#if edit}
              <input class="gname" value={g.title} aria-label="Group name" onchange={(e) => renameGroup(g.id, e.currentTarget.value)} />
              <span class="gtools">
                <button class="btn ic" aria-label="Move up" disabled={gi === 0} onclick={() => moveGroup(g.id, -1)}>↑</button>
                <button class="btn ic" aria-label="Move down" disabled={gi === groups.length - 1} onclick={() => moveGroup(g.id, 1)}>↓</button>
                <button class="btn ic" aria-label="Remove group" onclick={() => removeGroup(g)}><Icon name="close" size={11} /></button>
              </span>
            {:else}
              <h2>{g.title}</h2><span class="mono dim n">{shown.length}</span>
            {/if}
          </div>
          <div class="tiles" role="list">
            {#each shown as l (l.id)}{@render tile(l, g.id)}{/each}
            {#if edit}<button class="tile add" onclick={() => openForm(g.id)}><span class="ico"><span class="letter">+</span></span><span class="nm dim">add link</span></button>{/if}
            {#if !shown.length && !edit}<p class="mono dim empty">empty · <button class="lnk sig" onclick={() => { edit = true; openForm(g.id); }}>add a link</button></p>{/if}
          </div>
          {#if form?.gid === g.id}
            <form class="frm" onsubmit={submit}>
              <label><span class="cap">name</span><input class="field" bind:value={form.name} placeholder="Jellyfin" /></label>
              <label class="wide"><span class="cap">url</span><input class="field mono" bind:value={form.href} required inputmode="url" spellcheck="false" /></label>
              <label><span class="cap">note</span><input class="field" bind:value={form.desc} placeholder="optional" /></label>
              <label><span class="cap">icon <span class="dim">· empty = first letter, an emoji, or a name</span></span>
                <input class="field mono" bind:value={form.icon} list="lk-icons" placeholder="globe" /></label>
              <label class="wide"><span class="cap">status from <span class="dim">· a module object: its ● ▲ ■ shows on the link</span></span>
                <select class="field mono" bind:value={form.object}>
                  <option value="">none</option>
                  {#each objList as x (x.id)}<option value={x.id}>{x.name}{x.kind ? ` · ${x.kind}` : ''}</option>{/each}
                </select></label>
              <div class="row">
                <button class="btn primary" type="submit">{form.id ? 'save' : 'add'}</button>
                <button class="btn" type="button" onclick={() => (form = null)}>cancel</button>
                {#if form.id}<button class="btn del" type="button" onclick={() => removeLink(g.id, form.id)}>remove</button>{/if}
              </div>
            </form>
          {/if}
        </section>
      {/if}
    {/each}

    {#if !groups.length}
      <section class="card first">
        <h2>Your own start page</h2>
        <p class="dim">Groups of links you keep by hand: services, sites, docs. Saved to your account, so they follow you to every device.</p>
        <div class="row"><button class="btn primary" onclick={addGroup}>+ first group</button><button class="btn" onclick={() => { edit = true; importing = true; }}>import links (JSON)</button></div>
      </section>
    {/if}

    {#if services.filter(match).filter((l) => !mine.has(l.href)).length}
      <section class="card svc">
        <div class="gh"><h2>Services</h2><span class="mono dim n">{services.filter(match).filter((l) => !mine.has(l.href)).length} · found by your modules</span></div>
        <div class="tiles" role="list">{#each services.filter(match).filter((l) => !mine.has(l.href)) as l (l.href)}{@render tile(l)}{/each}</div>
      </section>
    {/if}
  </div>
</div>

<style>
  .lk { padding: 18px 20px 48px; display: flex; flex-direction: column; gap: 16px; }
  .hd { display: flex; align-items: center; gap: 14px; flex-wrap: wrap; }
  .ttl { display: flex; flex-direction: column; gap: 2px; margin-right: auto; }
  h1 { margin: 0; font-size: 24px; font-weight: 650; letter-spacing: -.02em; }
  .ttl .mono { font-size: 11.5px; }
  .q { width: 240px; padding: 7px 10px; font-size: 12.5px; }
  .acts, .row { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
  .groups { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 360px), 1fr)); gap: 16px; align-items: start; }
  .card { background: var(--panel); border: 1px solid var(--line); border-radius: 8px; overflow: hidden; }
  .card.first, .imp { padding: 18px; display: flex; flex-direction: column; gap: 10px; }
  .imp { grid-column: 1 / -1; }
  .imp p, .first p { margin: 0; font-size: 13px; }
  .imp textarea { font-size: 12px; resize: vertical; }
  .svc { grid-column: 1 / -1; }
  .gh { display: flex; align-items: center; gap: 10px; padding: 12px 14px; border-bottom: 1px solid var(--line);
    background: color-mix(in srgb, var(--raise) 55%, var(--panel)); min-height: 49px; }
  h2 { margin: 0; font-size: 15px; font-weight: 600; letter-spacing: -.005em; }
  .first h2 { font-size: 17px; }
  .n { font-size: 11.5px; }
  .gname { flex: 1; min-width: 0; font: 600 15px "Geist Variable", system-ui, sans-serif; background: var(--bg); border: 1px solid var(--line);
    border-radius: 4px; padding: 4px 8px; }
  .gname:focus { border-color: var(--sig); outline: none; }
  .gtools { display: flex; gap: 4px; }
  .ic { padding: 4px 8px; }
  .tiles { display: grid; grid-template-columns: repeat(auto-fill, minmax(170px, 1fr)); gap: 2px; padding: 8px; }
  .tile { position: relative; display: flex; align-items: center; border-radius: 6px; border: 1px solid transparent; min-width: 0; }
  .tile:hover, .tile:focus-within { background: var(--raise); border-color: var(--line); }
  .tile.drag { opacity: .5; outline: 1px dashed var(--sig); }
  .hit { flex: 1; min-width: 0; display: flex; align-items: center; gap: 10px; padding: 8px; color: var(--ink); text-decoration: none; }
  .hit:hover { color: var(--ink); }
  .ico { width: 34px; height: 34px; flex: none; display: grid; place-items: center; border-radius: 8px; background: var(--raise); border: 1px solid var(--line); overflow: hidden; }
  .sym { color: var(--sig); display: grid; place-items: center; }
  .letter { font: 600 15px "Geist Variable", system-ui, sans-serif; color: var(--sig); }
  .emo { font-size: 18px; }
  .txt { display: flex; flex-direction: column; min-width: 0; }
  .nm { font-size: 13.5px; font-weight: 500; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .ds { font-size: 11px; color: var(--dim); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .st { position: absolute; top: 5px; right: 7px; line-height: 1; }
  .info { flex: none; border: none; background: none; color: var(--dim); padding: 6px; margin-right: 4px; border-radius: 4px; opacity: 0; }
  .tile:hover .info, .tile:focus-within .info, .info:focus-visible { opacity: 1; }
  .info:hover { color: var(--sig); background: var(--bg); }
  .add { background: none; padding: 8px; gap: 10px; border: 1px dashed var(--line); color: var(--dim); text-align: left; }
  .add:hover { border-color: var(--sig); }
  .empty { grid-column: 1 / -1; margin: 6px; font-size: 12px; }
  .frm { display: grid; grid-template-columns: 1fr 1fr; gap: 10px 12px; padding: 14px; border-top: 1px dashed var(--line); background: var(--bg); }
  .frm label { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
  .frm .wide { grid-column: 1 / -1; }
  .frm .field { padding: 6px 9px; font-size: 13px; }
  .frm .row { grid-column: 1 / -1; }
  .del { margin-left: auto; color: var(--bad); }
  @media (hover: none) { .info { opacity: 1; } }
  @media (max-width: 600px) {
    .lk { padding: 14px 16px 40px; }
    .q { width: 100%; order: 3; }
    .frm { grid-template-columns: 1fr; }
    .tiles { grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); }
  }
</style>

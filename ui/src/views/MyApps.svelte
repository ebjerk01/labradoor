<script>
  // ~/my apps — a guest's first page: what they can use, and a way to ask for more.
  import { lab } from '$lab/lab.svelte.js';
  import { api } from '$lab/api.js';
  import Icon from '$lab/Icon.svelte';
  import Glyph from '$lab/Glyph.svelte';
  import { ago } from '$lab/fmt.js';

  const apps = $derived(lab.active.map((m) => {
    const down = lab.registry?.health?.[m.id]?.up === false;
    return { m, pages: lab.nav.entries.filter((e) => e.module === m.id), nums: lab.kpis.filter((k) => k.module === m.id).slice(0, 2),
      s: down ? 'bad' : lab.denied[m.id] ? 'off' : lab.errors[m.id] ? 'warn' : lab.data[m.id] != null ? 'ok' : 'unknown',
      txt: down ? 'not reachable right now' : lab.denied[m.id] ? 'you have no account in this app yet' : lab.errors[m.id] ? 'has a problem right now' : lab.data[m.id] != null ? 'works' : 'loading' };
  }));
  let text = $state(''), busy = $state(false);
  async function send(body, path = '/api/access') {
    busy = true;
    try { lab.access = (await api.post(path, body)).requests; if (body.text) { text = ''; lab.notify('sent to the owner'); } } catch (e) { lab.notify(e.message, 'bad'); }
    busy = false;
  }
  $effect(() => { lab.loadAccess(); });
  const ST = { open: 'waiting for the owner', done: 'done', declined: 'declined', withdrawn: 'withdrawn' };
</script>

<div class="fade">
  <div class="hi"><h2>Hi {lab.me?.name || lab.me?.username}</h2>
    <p class="dim">{apps.length ? 'This is what you can use here.' : 'There is nothing for you here yet. Tell the owner below what you would like to use.'}</p></div>
  <div class="apps">
    {#each apps as { m, pages, nums, s, txt } (m.id)}
      <article>
        <button class="open" onclick={() => lab.go(pages[0]?.id || m.id)}>
          <Icon name={m.icon || 'node'} size={22} />
          <span class="nm">{m.name}</span>
          <span class="mono dim st"><Glyph status={s} size={10} /> {txt}</span>
        </button>
        {#if m.description}<p class="dim ds" title={m.description}>{m.description}</p>{/if}
        {#if nums.length}<p class="mono dim nums">{#each nums as k, i}{i ? ' · ' : ''}{k.label} <span class="v">{k.value}</span>{/each}</p>{/if}
        {#if pages.length > 1}<p class="pg">{#each pages as p}<button class="btn" onclick={() => lab.go(p.id)}>{p.short}</button>{/each}</p>{/if}
      </article>
    {/each}
  </div>
  <section class="ask">
    <h2 class="cap">~/ask for access</h2>
    <form onsubmit={(e) => { e.preventDefault(); send({ text }); }}>
      <input class="field" bind:value={text} maxlength="500" aria-label="What would you like to use?" placeholder="What would you like to use, and for what?" />
      <button class="btn primary" disabled={busy || text.trim().length < 3}>ask the owner</button>
    </form>
    {#each lab.access as r (r.id)}
      <div class="rq"><span class="tx">{r.text}{#if r.reply}<span class="dim"> — “{r.reply}”</span>{/if}</span>
        <span class="mono dim">{ST[r.status] || r.status} · {ago(r.decided_at || r.created, lab.now)} ago</span>
        {#if r.status === 'open'}<button class="btn" disabled={busy} onclick={() => send({ do: 'withdraw' }, `/api/access/${r.id}`)}>withdraw</button>{/if}</div>
    {/each}
  </section>
</div>

<style>
  .hi { padding: 18px 20px 6px; }
  .hi h2 { margin: 0; font-size: 22px; font-weight: 600; letter-spacing: -.02em; }
  .hi p { margin: 4px 0 0; font-size: 13px; }
  .apps { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 280px), 1fr)); gap: 10px; padding: 12px 20px 20px; }
  article { background: var(--panel); border: 1px solid var(--line); border-radius: 4px; padding: 14px; display: flex; flex-direction: column; gap: 8px; }
  article:hover { border-color: var(--faint); }
  .open { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 2px 12px; align-items: center; padding: 0; border: none; background: none; color: var(--sig); text-align: left; }
  .open :global(svg:first-child) { grid-row: span 2; }
  .nm { font-size: 15px; font-weight: 600; color: var(--ink); }
  .open:hover .nm { color: var(--sig); }
  .st, .nums { font-size: 11.5px; }
  .ds, .nums, .pg { margin: 0; font-size: 12.5px; }
  .ds { display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
  .v { color: var(--ink); }
  .pg { display: flex; flex-wrap: wrap; gap: 6px; }
  .ask { border-top: 1px solid var(--line); padding: 14px 20px 24px; }
  .ask h2 { margin: 0 0 8px; font-weight: 400; }
  form { display: flex; flex-wrap: wrap; gap: 8px; max-width: 720px; }
  form .field { flex: 1 1 240px; }
  .rq { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 12px; padding: 8px 0; border-bottom: 1px solid var(--q); font-size: 13px; max-width: 720px; }
  .rq .mono { font-size: 11.5px; }
  .tx { flex: 1 1 200px; min-width: 0; overflow-wrap: anywhere; }
</style>

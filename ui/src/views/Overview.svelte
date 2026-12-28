<script>
  import { lab } from '$lab/lab.svelte.js';
  import Glyph from '$lab/Glyph.svelte';
  import Spark from '$lab/Spark.svelte';
  import Bar from '$lab/Bar.svelte';
  import Needs from '../shell/Needs.svelte';
  import Numbers from '../shell/Numbers.svelte';
  import LastDay from '../shell/LastDay.svelte';
  import { statusVar, clock, memLevel } from '$lab/fmt.js';

  let closed = $state({});
  let q = $state('');
  let only = $state('all');
  const all = $derived([...lab.objects.values()].filter((o) => o.type === 'machine'));
  const match = (o) => (!q || `${o.name} ${o.kind} ${o.parent || ''} ${o.meta || ''}`.toLowerCase().includes(q.toLowerCase()))
    && (only === 'all' || (only === 'problems' ? ['warn', 'bad'].includes(o.status) || o.alerts : only === 'off' ? o.status === 'off' : only === 'updates' ? o.upd : true));
  const filtering = $derived(!!q || only !== 'all');
  const machines = $derived(filtering ? all.filter((o) => match(o) || all.some((k) => k.parent === o.id && match(k))) : all);
  const groups = $derived.by(() => {
    const tops = machines.filter((o) => !o.parent || !lab.objects.has(o.parent));
    return tops.map((t) => ({ top: t, kids: machines.filter((o) => o.parent === t.id && (!filtering || match(o))).sort((a, b) => (b.mem ?? -1) - (a.mem ?? -1)) }))
      .sort((a, b) => b.kids.length - a.kids.length || a.top.name.localeCompare(b.top.name));
  });
  const memC = (v) => (v == null ? 'var(--faint)' : memLevel(v) === 'ok' ? 'var(--ink)' : statusVar(memLevel(v)));
  const overviewParts = $derived(lab.active.filter((m) => m.ui.overview && lab.data[m.id] != null && lab.on(m, '_overview')));
</script>

<div class="ov fade">
  <Needs />
  <Numbers />

  <div class="cols">
    <div class="main">
      {#each overviewParts as m (m.id)}
        {@const C = m.ui.overview}
        <C data={lab.data[m.id]} ctx={lab.ctx(m.id)} />
      {/each}

      <div class="filt">
        <input class="field mono" placeholder="$ grep machines…" bind:value={q} aria-label="Filter machines" />
        <div class="seg" role="group" aria-label="Show">
          {#each ['all', 'problems', 'updates', 'off'] as f}<button aria-pressed={only === f} onclick={() => (only = f)}>{f}</button>{/each}
        </div>
        <span class="mono dim">{machines.length}/{all.length}</span>
      </div>
      <div class="scroll-x">
        <div class="tbl">
          <div class="cap thead grid">
            <span></span><span>~/machines</span><span>kind</span><span>cpu ~10m</span><span class="ph">cpu</span><span>mem</span><span>disk</span><span>updates</span><span>backup</span><span>alerts</span>
          </div>
          {#each groups as g (g.top.id)}
            {@const t = g.top}
            <!-- the row is a big mouse target; the keyboard uses the name (open) and the arrow (fold) in it -->
            <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
            <div class="grid row grp" class:selrow={lab.panelOpen && lab.sel === t.id} onclick={() => lab.open(t.id)}>
              <Glyph status={t.status} />
              <span class="nm">
                {#if g.kids.length}<button class="mono fold" aria-expanded={!closed[t.id]} aria-label="{t.name}: {g.kids.length} guests"
                  onclick={(e) => { e.stopPropagation(); closed[t.id] = !closed[t.id]; }}>{closed[t.id] ? '▸' : '▾'}</button>{:else}<span class="fold"></span>{/if}
                <button class="lnk nm2" onclick={(e) => { e.stopPropagation(); lab.open(t.id); }}>{t.name}</button>
                {#if g.kids.length}<span class="mono dim n">{g.kids.length}</span>{/if}</span>
              <span class="mono dim">{t.kind || ''}</span>
              <Spark values={lab.hist[t.id] || []} fixed100 color="var(--ink)" width="92" />
              <span class="mono">{t.cpu != null ? Math.round(t.cpu) : '–'}</span>
              <span class="bc"><Bar value={t.mem} color={memC(t.mem)} /><span class="mono pv">{t.mem != null ? Math.round(t.mem) : '–'}</span></span>
              <span class="bc"><Bar value={t.disk} color="var(--dim)" /><span class="mono pv">{t.disk != null ? Math.round(t.disk) : '–'}</span></span>
              <span class="mono" class:sig={t.upd}>{t.upd || '·'}</span>
              <span class="mono dim">{t.backup || '—'}</span>
              <span class="mono" class:warn={t.alerts}>{t.alerts || '·'}</span>
            </div>
            {#if !closed[t.id]}
              {#each g.kids as m (m.id)}
                <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
                <div class="grid row kid" class:selrow={lab.panelOpen && lab.sel === m.id} onclick={() => lab.open(m.id)}>
                  <span class="gl"><Glyph status={m.status} size={10} /></span>
                  <button class="lnk nm2" onclick={(e) => { e.stopPropagation(); lab.open(m.id); }}>{m.name}</button>
                  <span class="mono dim">{m.kind || ''}</span>
                  <Spark values={lab.hist[m.id] || []} fixed100 color={m.status === 'off' ? 'var(--faint)' : 'var(--dim)'} width="92" />
                  <span class="mono dim">{m.cpu != null ? Math.round(m.cpu) : '–'}</span>
                  <span class="bc"><Bar value={m.mem} height={3} color={memC(m.mem)} /><span class="mono pv dim">{m.mem != null ? Math.round(m.mem) : '–'}</span></span>
                  <span class="bc"><Bar value={m.disk} height={3} color="var(--faint)" /><span class="mono pv dim">{m.disk != null ? Math.round(m.disk) : '–'}</span></span>
                  <span class="mono" class:sig={m.upd} class:faint={!m.upd}>{m.upd || '·'}</span>
                  <span class="mono" class:warn={m.backupStale} class:dim={!m.backupStale}>{m.backup || '—'}</span>
                  <span class="mono" class:warn={m.alerts} class:faint={!m.alerts}>{m.alerts || '·'}</span>
                </div>
              {/each}
            {/if}
          {:else}
            <div class="mono dim pad">no machines yet{lab.loading ? ' …' : ''}</div>
            {#if !lab.loading && !filtering && lab.role === 'owner'}
              <div class="dim pad empty-hint">
                Modules fill this page once they have a connection. Open
                <button class="lnk" onclick={() => lab.go('settings-modules')}>Settings</button> → <span class="mono">~/modules</span>,
                expand a module and fill in its <span class="mono">connection</span>; switch off the ones you don't use.
              </div>
            {/if}
          {/each}
        </div>
      </div>
    </div>

    <aside class="side" aria-label="What happened">
      <LastDay />
      <div class="sh"><span class="cap">tail -f events</span></div>
      {#each lab.audit.slice(0, 12) as e (e.id)}
        <div class="ev"><span class="mono dim">{clock(e.ts)}</span><span class="mono sig">{e.module || 'lab'}</span><span class="m">{e.username} · {e.action} {e.target || ''}</span></div>
      {:else}
        <div class="mono dim pad">no events</div>
      {/each}
    </aside>
  </div>
</div>

<style>
  .cols { display: flex; flex-wrap: wrap; }
  .main { flex: 999 1 640px; min-width: 0; border-right: 1px solid var(--line); }
  .tbl { min-width: 800px; }
  .filt { display: flex; gap: 10px; align-items: center; padding: 10px 20px; border-bottom: 1px solid var(--line); flex-wrap: wrap; }
  .filt input { max-width: 260px; padding: 6px 10px; font-size: 12px; }
  .filt .mono { font-size: 11.5px; }
  .grid { display: grid; grid-template-columns: 22px minmax(150px, 1.3fr) 76px 92px 36px minmax(90px, 1fr) minmax(90px, 1fr) 54px 56px 42px; gap: 10px; align-items: center; padding: 6px 20px; }
  .thead { padding: 8px 20px; border-bottom: 1px solid var(--line); }
  .grp { border-bottom: 1px solid var(--line); background: var(--panel); padding: 5px 20px; }
  .grp, .kid { cursor: pointer; }
  .nm { display: flex; align-items: center; gap: 2px; min-width: 0; }
  .fold { flex: none; width: 24px; height: 28px; margin-left: -8px; padding: 0; border: none; border-radius: 4px; background: none; color: var(--dim); font-size: 11px; }
  button.fold:hover { background: var(--raise); color: var(--ink); }
  .nm .nm2 { padding-left: 0; margin-right: 6px; font-weight: 600; font-size: 13.5px; }
  .n { font-weight: 400; font-size: 11px; }
  .kid { border-bottom: 1px solid var(--q); }
  .selrow { background: var(--raise); box-shadow: inset 2px 0 0 var(--sig); }
  .gl { padding-left: 4px; }
  .nm2 { font-size: 13px; padding-left: 16px; }
  .bc { display: flex; align-items: center; gap: 8px; }
  .pv { font-size: 11.5px; width: 26px; text-align: right; }
  .grid > .mono { font-size: 12px; }
  .side { flex: 1 1 300px; max-width: 400px; min-width: 0; }
  .sh { padding: 14px 18px 8px; display: flex; justify-content: space-between; align-items: baseline; }
  .ev { display: grid; grid-template-columns: 40px 60px minmax(0, 1fr); gap: 8px; padding: 4px 18px; align-items: baseline; font-size: 12px; }
  .ev .mono { font-size: 11px; }
  /* long audit targets (graylog search URLs) pushed the page to 2200px wide */
  .ev .m { min-width: 0; overflow-wrap: anywhere; }
  .pad { padding: 14px 20px; font-size: 12px; }
  .empty-hint { padding-top: 0; line-height: 1.6; max-width: 60ch; }
  .ph { visibility: hidden; }
  /* a phone shows name, cpu, mem and alerts; the rest is one tap away in the object's sheet */
  @media (max-width: 700px) {
    .tbl { min-width: 0; }
    .grid { grid-template-columns: 16px minmax(0, 1fr) 30px 84px 38px; gap: 8px; padding: 9px 16px; }
    .grid > :global(:is(:nth-child(3), :nth-child(4), :nth-child(7), :nth-child(8), :nth-child(9))) { display: none; }
    .ph { visibility: visible; }
    .kid .nm2 { padding-left: 10px; }
    .nm2 { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .filt { padding: 10px 16px; }
    .filt input { max-width: none; flex: 1 1 100%; }
    .side { max-width: none; }
  }
  .empty-hint .lnk { color: var(--sig); text-decoration: underline; }
</style>

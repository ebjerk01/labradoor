<script>
  // One open alert: where it leads, how old it is, who looks at it. Admins and the owner act on it for everyone:
  // ack, or behind ⋯ snooze, assign and a note (lab.alertAct).
  import { lab } from '$lab/lab.svelte.js';
  import Glyph from '$lab/Glyph.svelte';
  import { ago } from '$lab/fmt.js';
  import { isQuiet } from './alert-state.js';

  let { a, source = true } = $props();
  const go = $derived(lab.target(a));
  const quiet = $derived(isQuiet(a));
  const can = $derived(lab.role !== 'guest');
  const start = $derived(a.since || a.first);
  let open = $state(false), busy = $state(false), note = $state('');
  let staff = $state([]);

  const until = (t) => new Date(t * 1000).toLocaleString('nb-NO', { day: 'numeric', month: 'numeric', hour: '2-digit', minute: '2-digit' });
  // acknowledged by kari 2h ago · snoozed until 29.12, 14:00 by ola · assigned to kari
  const said = $derived([
    a.acked && `acknowledged by ${a.acked.by} ${ago(a.acked.at, lab.now)} ago`,
    a.snoozed && `snoozed ${a.snoozed.until ? `until ${until(a.snoozed.until)}` : 'until it ends'}${a.snoozed.by ? ` by ${a.snoozed.by}` : ''}`,
    a.assignee && `assigned to ${a.assignee}`,
  ].filter(Boolean).join(' · '));

  async function act(what, extra) {
    busy = true;
    const ok = await lab.alertAct(a, what, extra);
    busy = false;
    if (ok && what !== 'assign') open = false;
  }
  async function toggle() {
    open = !open;
    if (!open) return;
    note = a.note || '';
    staff = await lab.staff();
  }
</script>

<div class="al row" class:quiet>
  <Glyph status={a.status} />
  <div class="in">
  <div class="alt">
    {#if go}<button class="lnk t" onclick={go.run} title="open {go.to}">{a.title}</button>{:else}<span class="t">{a.title}</span>{/if}
    {#if a.detail}<span class="mono dim d" title={a.detail}>{a.detail}</span>{/if}
    {#if said}<span class="mono dim st">{said}</span>{/if}
    {#if a.note}<span class="note">“{a.note}” <span class="mono dim">{a.noteBy}</span></span>{/if}
  </div>
  <div class="alr">
    <span class="mono dim">{#if start}<span title={a.since ? `since ${until(start)}` : `first seen here ${until(start)}; when it began is not known`}>{a.since ? '' : '> '}{ago(start, lab.now)} ago</span>{/if}{#if source}{start ? ' · ' : ''}{a.module}{/if}</span>
    {#if can}
      <span class="btns">
        {#if quiet}<button class="btn b" disabled={busy} title="needs someone after all: back on the list, for everyone" onclick={() => act('reset')}>reopen</button>
        {:else}<button class="btn b" disabled={busy} title="acknowledge for everyone: off the list until it gets worse or comes back" onclick={() => act('ack')}>ack</button>{/if}
        <button class="btn b" aria-expanded={open} aria-label="more for “{a.title}”" title="snooze, assign, note" onclick={toggle}>⋯</button>
      </span>
    {/if}
  </div>
  </div>
  {#if open}
    <div class="more mono">
      <span class="ln"><span class="dim">snooze</span>
        {#each [['1h', 1], ['1d', 24], ['7d', 168]] as [t, hours]}<button class="btn b" disabled={busy} aria-label="snooze {t}" onclick={() => act('snooze', { hours })}>{t}</button>{/each}</span>
      <label class="ln"><span class="dim">assign</span>
        <select class="btn b" disabled={busy} value={a.assignee || ''} onchange={(e) => act('assign', { to: e.currentTarget.value })}>
          <option value="">nobody</option>
          {#each staff as u (u.username)}<option value={u.username}>{u.username}</option>{/each}
          {#if a.assignee && !staff.some((u) => u.username === a.assignee)}<option value={a.assignee}>{a.assignee}</option>{/if}
        </select></label>
      <form class="ln" onsubmit={(e) => { e.preventDefault(); act('note', { text: note }); }}><span class="dim">note</span>
        <input class="field" maxlength="500" bind:value={note} aria-label="note" placeholder="what is known or being done" />
        <button class="btn b" disabled={busy || note === (a.note || '')}>save</button></form>
    </div>
  {/if}
</div>

<style>
  /* one line where there is room; in the narrow column the age and the buttons get a line of their own */
  .al { display: grid; grid-template-columns: 14px minmax(0, 1fr); gap: 4px 10px; padding: 8px 18px; border-bottom: 1px solid var(--q); align-items: start; }
  .in { display: flex; flex-wrap: wrap; gap: 4px 14px; min-width: 0; }
  .alt { flex: 999 1 300px; display: flex; flex-direction: column; gap: 2px; min-width: 0; }
  .t { font-size: 13px; overflow-wrap: anywhere; text-align: left; }
  .quiet .t { color: var(--dim); }
  .quiet .t:hover { color: var(--sig); }
  .d { font-size: 11px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .st { font-size: 11px; overflow-wrap: anywhere; }
  .note { font-size: 12px; overflow-wrap: anywhere; }
  .note .mono { font-size: 11px; }
  .alr { flex: 1 0 auto; display: flex; align-items: center; align-self: flex-start; justify-content: space-between; gap: 12px; font-size: 11px; white-space: nowrap; }
  .btns { display: flex; gap: 4px; }
  .b { padding: 2px 8px; font-size: 11px; white-space: nowrap; }
  select.b { background: var(--bg); max-width: 160px; }
  .more { grid-column: 2 / -1; display: flex; flex-direction: column; gap: 6px; padding: 6px 0 2px; font-size: 11.5px; }
  .ln { display: flex; align-items: center; gap: 6px; }
  .ln > .dim { width: 48px; flex: none; }
  .ln .field { padding: 4px 8px; font-size: 12px; min-width: 0; }
  @media (max-width: 700px) { .b { padding: 6px 11px; } }
</style>

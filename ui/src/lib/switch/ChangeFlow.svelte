<script>
  // Preview → (second confirmation) → apply, for one list of switch changes. The parent builds `changes` (a function,
  // read when "preview" is clicked); this shows the diff, the critical steps and their consequences, asks for the
  // ack phrase and the rollback timer, and applies. Owner only (admins get "ask owner").
  import Icon from '../Icon.svelte';
  import { swPath, stepRow, refusal } from './sw.js';
  let { ctx, device = 'main', changes, label = 'change', disabled = false, onapplied = undefined } = $props();

  let plan = $state(null);
  let err = $state('');
  let busy = $state(false);
  let ack = $state('');
  let rollback = $state(60);
  const verdict = $derived(ctx.can('POST', swPath(device, 'apply')));

  async function preview() {
    err = ''; plan = null; ack = '';
    let ch;
    try { ch = changes(); } catch (e) { err = e.message; return; }
    if (!ch.length) { err = 'nothing changed in the form'; return; }
    busy = true;
    try {
      plan = { ...(await ctx.api.post(swPath(device, 'plan'), { changes: ch })), changes: ch };
      rollback = plan.rollback.default || 0;
      if (!plan.steps.length) { err = 'the switch already has these values'; plan = null; }
    } catch (e) { err = refusal(e).text; } finally { busy = false; }
  }

  async function apply() {
    const body = { changes: plan.changes, hash: plan.hash, ...(plan.ack ? { ack } : {}),
      ...(plan.rollback.mode !== 'none' ? { rollback: Number(rollback) || 0 } : {}) };
    if (verdict === 'ask') {
      await ctx.ask('POST', swPath(device, 'apply'), body, `${label}: ${plan.steps.map((s) => stepRow(s)).map((r) => `${r.target} ${r.field} ${r.before}→${r.after}`).join('; ')}`, 'switch change');
      plan = null;
      return;
    }
    busy = true; err = '';
    try {
      const r = await ctx.api.post(swPath(device, 'apply'), body);
      const c = r.change;
      ctx.notify(c.status === 'pending' ? `${label}: applied — keep it within ${c.rollback} s or it is put back` : `${label} ✓`, c.status === 'pending' ? 'warn' : 'ok');
      plan = null;
      ctx.changed();
      onapplied?.(c);
    } catch (e) {
      const r = refusal(e);
      err = r.text;
      if (r.stale) plan = null;
      if (e?.body?.approval) await ctx.ask('POST', swPath(device, 'apply'), body, label, 'switch change');
    } finally { busy = false; }
  }
</script>

{#if verdict !== 'no'}
  <div class="flow">
    {#if !plan}
      <button type="button" class="btn sm" disabled={disabled || busy} onclick={preview}>
        {#if busy}<span class="spin"></span>{:else}<Icon name="search" size={11} />{/if} preview {label}</button>
    {:else}
      <table class="diff mono">
        <thead><tr><th>what</th><th>field</th><th>now</th><th></th><th>after</th></tr></thead>
        <tbody>
          {#each plan.steps.map(stepRow) as r}
            <tr class:crit={r.critical}><td>{r.critical ? '▲ ' : ''}{r.target}</td><td>{r.field}</td><td class="dim">{r.before}</td><td class="dim">→</td><td>{r.after}</td></tr>
          {/each}
        </tbody>
      </table>
      {#if plan.consequences.length}
        <ul class="cons">{#each plan.consequences as c}<li>▲ {c}</li>{/each}</ul>
        <label class="mono t">second confirmation — type <b>{plan.ack}</b> <input class="field mono" aria-label="type the ports to confirm" bind:value={ack} /></label>
      {/if}
      {#if plan.rollback.mode !== 'none'}
        <label class="mono t dim">rollback timer
          <input class="field n mono" type="number" min={plan.rollback.required ? plan.rollback.min : 0} max={plan.rollback.max} bind:value={rollback} /> s
          {plan.rollback.required ? '(always on for VLAN changes)' : '(0 = keep at once)'}{plan.rollback.mode === 'device' ? ' · the switch holds a copy of the timer' : ''}</label>
      {/if}
      {#if plan.save === 'explicit'}<span class="mono t dim">saved to the startup config once kept</span>{/if}
      <div class="row">
        <button type="button" class="btn sm primary" disabled={busy || (plan.ack && ack.trim() !== plan.ack)} onclick={apply}>
          {#if busy}<span class="spin"></span>{:else if verdict === 'ask'}<Icon name="lock" size={11} />{/if}
          {verdict === 'ask' ? 'ask owner to apply' : `apply ${plan.steps.length} change${plan.steps.length > 1 ? 's' : ''}`}</button>
        <button type="button" class="btn sm" onclick={() => { plan = null; err = ''; }}>cancel</button>
      </div>
    {/if}
    {#if err}<span class="mono t bad">{err}</span>{/if}
  </div>
{/if}

<style>
  .flow { display: flex; flex-direction: column; gap: 6px; margin-top: 6px; }
  .row { display: flex; gap: 8px; flex-wrap: wrap; }
  .sm { padding: 3px 8px; font-size: 11px; gap: 4px; }
  .t { font-size: 11px; }
  .bad { color: var(--bad); }
  .diff { font-size: 11px; border-collapse: collapse; }
  .diff th { text-align: left; font-weight: 400; color: var(--faint); padding: 0 10px 2px 0; }
  .diff td { padding: 1px 10px 1px 0; }
  .crit td { color: var(--warn); }
  .cons { margin: 0; padding: 0; list-style: none; font-size: 11px; color: var(--warn); }
  .n { width: 64px; }
</style>

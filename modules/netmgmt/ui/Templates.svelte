<script>
  // Port templates (phase 4): pick a template, devices and ports → ONE change set previewed per device (the engine's
  // plan: what changes, critical ports, rollback). PREVIEW ONLY: applying to the switches is off (module setting
  // templates_live_apply, off by default) and the apply button is not shown while it is off.
  import Section from '$lab/Section.svelte';
  import { lazy, errText } from '$lab/sdk.js';
  import { parseTargets } from './netmgmt.js';
  let { ctx, rows = [] } = $props();

  const list = lazy(() => ctx, () => '/api/templates', { keep: true });
  let tpl = $state('');
  let targets = $state('');
  let plan = $state(null);
  let busy = $state(false);
  const canPlan = $derived(ctx.can ? ctx.can('POST', '/api/templates/plan') === 'yes' : true);

  async function preview() {
    const t = parseTargets(targets, rows);
    if (t.error) { ctx.notify(t.error, 'bad'); return; }
    busy = true; plan = null;
    try { plan = await ctx.api.post('/api/templates/plan', { template: tpl, targets: t.targets }); } catch (e) { ctx.notify(errText(e), 'bad'); }
    busy = false;
  }
</script>

<Section title="port templates · preview only" src="netmgmt · phase 4">
  {#if list.data}
    <span class="mono dim t">{list.data.note}</span>
    {#if list.data.error}<span class="mono t bad">{list.data.error}</span>{/if}
    {#each list.data.templates as t (t.name)}<span class="mono t"><b>{t.name}</b> · {t.label}{t.description ? ' · ' + t.description : ''}{t.vlan ? ' · VLAN' : ''}</span>{/each}
    {#if canPlan}
      <div class="acts">
        <select bind:value={tpl} aria-label="template"><option value="">template…</option>{#each list.data.templates as t (t.name)}<option value={t.name}>{t.name}</option>{/each}</select>
        <input class="mono" bind:value={targets} placeholder="device:port,port; device:port" aria-label="targets" size="34" />
        <button class="btn" disabled={busy || !tpl || !targets.trim()} onclick={preview}>{busy ? 'reading the switches…' : 'preview'}</button>
      </div>
    {/if}
  {:else if list.error}<span class="mono t bad">{list.error}</span>{:else}<span class="mono dim spin t">loading</span>{/if}
</Section>

{#if plan}
  <Section title="change set {plan.changeset} · {plan.template.name}" src={plan.liveApply ? 'live apply ON' : 'dry run'}>
    {#each plan.devices as d (d.device)}
      <span class="mono t"><b>{d.device}</b> · ports {d.ports.join(', ')}</span>
      {#if d.error}<span class="mono t bad">■ {d.error}</span>{/if}
      {#each d.skipped || [] as s}<span class="mono dim t">skipped {s.field}: {s.why}</span>{/each}
      {#if d.plan}
        {#if !d.plan.steps.length}<span class="mono dim t">nothing to change: the ports already have these values</span>{/if}
        {#each d.plan.steps as s}<span class="mono t {s.critical ? 'bad' : ''}">· {s.text}{s.critical ? ' (critical: ' + s.why.join(', ') + ')' : ''}</span>{/each}
        {#each d.plan.consequences as c}<span class="mono t bad">! {c}</span>{/each}
        {#if d.plan.rollback?.default}<span class="mono dim t">rollback timer {d.plan.rollback.default} s ({d.plan.rollback.mode})</span>{/if}
      {/if}
    {/each}
    {#if !plan.liveApply}<span class="mono dim t">nothing was changed: this build only previews (templates_live_apply is off)</span>{/if}
  </Section>
{/if}

<style>
  .t { font-size: 11px; display: block; }
  .bad { color: var(--bad); }
  .acts { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-top: 6px; }
</style>

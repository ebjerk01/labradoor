<script>
  // A switch's admin section: the system fields its driver can change, and the change journal with the pending
  // changes (keep / put back, with the rollback countdown). Same for every switch module.
  import Section from '../Section.svelte';
  import Table from '../Table.svelte';
  import ActionButton from '../ActionButton.svelte';
  import ChangeFlow from './ChangeFlow.svelte';
  import { swPath, systemSet, secondsLeft, changeStatus } from './sw.js';
  let { ctx, device = 'main', model, changes = null, src = 'switch' } = $props();

  const sysFields = $derived(model?.caps?.system || []);
  const cur = $derived(model?.device || {});
  let edit = $state({});
  const pending = $derived(changes?.pending || []);
  const recent = $derived((changes?.changes || []).slice(0, 12));
  const cols = [
    { key: 'at', label: 'when', format: (v) => new Date(v * 1000).toLocaleString() },
    { key: 'user', label: 'who', dim: true },
    { key: 'text', label: 'what', get: (e) => e.text.join('; '), sort: false },
    { key: 'status', label: 'status', format: (v, e) => `${v}${e.error ? ' · ' + e.error : ''}` },
  ];
</script>

{#if pending.length}
  <Section title="pending switch changes · {pending.length}" src={src}>
    {#each pending as e (e.id)}
      <div class="pend mono">
        <span class="warn">▲ {e.text.join('; ')}</span>
        <span class="dim">put back in {secondsLeft(e, ctx.now) ?? '?'} s unless kept{e.armed ? ' · switch timer armed' : ''}</span>
        <ActionButton {ctx} path={swPath(device, `changes/${e.id}/confirm`)} label="keep change" icon="check" small primary>keep</ActionButton>
        <ActionButton {ctx} path={swPath(device, `changes/${e.id}/revert`)} label="put change back" icon="restart" small>put back now</ActionButton>
      </div>
    {/each}
  </Section>
{/if}

{#if sysFields.length}
  <Section title="switch settings" src={src}>
    <div class="grid">
      {#each sysFields as k}
        <label class="mono dim t">{k}<input class="field mono" maxlength="64" value={edit[k] ?? cur[k] ?? ''} oninput={(e) => (edit[k] = e.currentTarget.value)} /></label>
      {/each}
    </div>
    <ChangeFlow {ctx} {device} label="switch settings" changes={() => { const set = systemSet(sysFields, cur, edit); return Object.keys(set).length ? [{ op: 'system', set }] : []; }}
      onapplied={() => (edit = {})} />
  </Section>
{/if}

{#if recent.length}
  <Section title="change journal" src={src}>
    <Table rows={recent} key="id" columns={cols} label="switch changes" status={(e) => changeStatus(e.status)} minWidth={480} />
  </Section>
{/if}

<style>
  .pend { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-size: 11px; padding: 2px 0; }
  .warn { color: var(--warn); }
  .grid { display: flex; flex-wrap: wrap; gap: 6px 14px; }
  .grid label { display: flex; flex-direction: column; gap: 2px; }
  .t { font-size: 11px; }
</style>

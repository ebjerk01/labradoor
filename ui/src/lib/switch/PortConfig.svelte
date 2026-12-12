<script>
  // The config of one switch port, as far as its driver can change it (caps): a small form + ChangeFlow. Used by
  // every switch module's port detail. `model` is GET /api/sw/devices/<device>/state (labswitch model + caps).
  import ChangeFlow from './ChangeFlow.svelte';
  import { portFields, portValues, portSet } from './sw.js';
  let { ctx, device = 'main', model, portId, critical = false } = $props();

  const port = $derived((model?.ports || []).find((p) => String(p.id) === String(portId)) || null);
  const fields = $derived(portFields(model?.caps, port));
  const cur = $derived(portValues(port));
  let edit = $state({});
  $effect(() => { portId; edit = {}; });   // a new port: start from its own values
  const val = (k) => (edit[k] !== undefined ? edit[k] : cur[k]);
  const canCycle = $derived(!!model?.caps?.poeCycle && port?.poe && port.poe.setting !== 'off');
</script>

{#if port && (fields.length || canCycle)}
  <div class="cfg">
    <span class="mono dim t">config{critical ? ' · ▲ critical port: changes need a second confirmation' : ''}</span>
    <div class="grid">
      {#each fields as f (f.key)}
        <label class="mono dim t">{f.label}
          {#if f.kind === 'select'}
            <select class="field mono sel" value={String(val(f.key))} onchange={(e) => (edit[f.key] = e.currentTarget.value)}>
              {#each f.options as [v, l]}<option value={String(v)}>{l}</option>{/each}
              {#if !f.options.some(([v]) => String(v) === String(cur[f.key]))}<option value={String(cur[f.key])}>{cur[f.key] ?? '?'} (now)</option>{/if}
            </select>
          {:else if f.kind === 'number'}
            <input class="field mono n" type="number" min="1" max="4094" value={val(f.key)} oninput={(e) => (edit[f.key] = e.currentTarget.value)} />
          {:else}
            <input class="field mono" maxlength={f.max || 200} placeholder={f.kind === 'vlans' ? 'e.g. 10,20-22' : ''} value={val(f.key) ?? ''}
              oninput={(e) => (edit[f.key] = e.currentTarget.value)} />
          {/if}
        </label>
      {/each}
    </div>
    {#if fields.length}
      <ChangeFlow {ctx} {device} label="port {port.id}" changes={() => { const set = portSet(fields, cur, edit); return Object.keys(set).length ? [{ op: 'port', port: port.id, set }] : []; }}
        onapplied={() => (edit = {})} />
    {/if}
    {#if canCycle}
      <ChangeFlow {ctx} {device} label="PoE power-cycle {port.id}" changes={() => [{ op: 'poe-cycle', port: port.id }]} />
    {/if}
  </div>
{/if}

<style>
  .cfg { display: flex; flex-direction: column; gap: 6px; margin-top: 8px; }
  .grid { display: flex; flex-wrap: wrap; gap: 6px 14px; }
  .grid label { display: flex; flex-direction: column; gap: 2px; }
  .t { font-size: 11px; }
  .n { width: 80px; }
</style>

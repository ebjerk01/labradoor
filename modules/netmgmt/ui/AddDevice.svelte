<script>
  // Add (or edit) a device: address → detect (read-only probes) → pick/confirm the driver → that driver's fields →
  // test (the connector builds the driver and reads the device) → save. Owner only: the device list is the module's
  // config collection `devices` (ctx.collection), its secrets sealed in the gateway and never shown again.
  import Section from '$lab/Section.svelte';
  import ConfigField from '$lab/ConfigField.svelte';
  import { errText } from '$lab/sdk.js';
  import { untrack } from 'svelte';
  import { deviceForm, deviceValues, formMissing, addressOk } from './netmgmt.js';
  let { ctx, drivers = [], item = null, onclose } = $props();

  const devs = () => ctx.collection('devices');
  let coll = $state(null);
  // the form starts from the item being edited (a new edit opens a new form)
  let address = $state(untrack(() => item?.values?.address || ''));
  let community = $state('');
  let driver = $state(untrack(() => item?.values?.driver || ''));
  let detected = $state(null);
  let draft = $state({});
  let busy = $state('');
  let result = $state(null);
  let failed = $state(false);
  let err = $state('');

  $effect(() => { devs().list().then((c) => (coll = c)).catch((e) => (err = errText(e))); });
  const drv = $derived(drivers.find((d) => d.name === driver) || null);
  const form = $derived(drv ? deviceForm(drv, coll?.fields) : []);
  const missing = $derived(formMissing(form, draft, item, address, driver));
  const shown = (f) => (f.key in draft ? draft[f.key] : f.type === 'secret' ? undefined : item ? item.values?.[f.key] ?? f.default : f.default);

  async function detect() {
    busy = 'detect'; err = ''; detected = null;
    try {
      detected = await ctx.api.post('/api/devices/_detect', { address: address.trim(), ...(community ? { community } : {}) });
      if (!driver && detected.suggestions?.length) driver = detected.suggestions[0].driver;
      if (community && !('community' in draft)) draft.community = community;
    } catch (e) { err = errText(e); }
    busy = '';
  }

  const values = () => deviceValues(form, draft, { address: address.trim(), driver, item });

  async function run(kind, force = false) {
    busy = kind; result = null; failed = false; err = '';
    try {
      if (kind === 'test') {
        const r = await devs().test(values(), item?.id || null);
        result = r.test || { ok: false, error: r.missing?.length ? `missing: ${r.missing.join(', ')}` : 'no test' };
      } else {
        const r = item ? await devs().edit(item.id, values(), { force }) : await devs().add(values(), { force });
        ctx.notify(`${item ? 'saved' : 'added'} ${r.id || item.id} ✓`);
        busy = '';
        onclose?.(r.id || item?.id);
        return;
      }
    } catch (e) {
      if (e.status === 422) { result = e.body?.test; failed = true; } else err = errText(e);
    }
    busy = '';
  }
</script>

<Section title={item ? `edit ${item.values?.name || item.id}` : 'add device'} src="netmgmt · owner">
  <div class="steps">
    <div class="row">
      <span class="mono n">1</span>
      <input class="field mono" placeholder="address: host name or IP" bind:value={address} aria-label="address" />
      <input class="field mono" type="password" autocomplete="off" placeholder="SNMP community (optional)" bind:value={community} aria-label="SNMP community" />
      <button class="btn" disabled={!addressOk(address) || !!busy} onclick={detect}>{busy === 'detect' ? 'probing…' : 'detect'}</button>
      <span class="dim t">read-only: SNMP (only with a community), the web page's title, the ssh banner; nothing logs in</span>
    </div>
    {#if detected}
      <div class="ev mono t">
        {#if detected.existing?.length}<span class="warn">▲ already a device at this address: {detected.existing.join(', ')}</span>{/if}
        {#each detected.suggestions as s (s.driver)}
          <span>{s.driver === driver ? '●' : '○'} {s.label} · score {s.score} · {s.why.join('; ')}</span>
        {:else}<span class="dim">no driver recognised it: pick one below</span>{/each}
        {#each Object.entries(detected.errors || {}) as [k, v]}<span class="dim">{k}: {v}</span>{/each}
      </div>
    {/if}
    <div class="row">
      <span class="mono n">2</span>
      <select class="field mono" bind:value={driver} aria-label="driver">
        <option value="">— driver —</option>
        {#each drivers as d (d.name)}<option value={d.name}>{d.label}</option>{/each}
      </select>
      {#if drv?.singleSession}<span class="warn t">▲ one admin session at a time: the lab reads it rarely and never takes the session from a person</span>{/if}
    </div>
    {#if drv}
      <div class="fields">
        <span class="mono n">3</span>
        <div class="col">
          {#each form as f (f.key)}
            <ConfigField {f} value={shown(f)} isSet={!!item?.set?.[f.key]} onchange={(v) => (draft[f.key] = v)} />
          {/each}
        </div>
      </div>
      <div class="row">
        <span class="mono n">4</span>
        <button class="btn" disabled={!!busy || missing.length > 0} onclick={() => run('test')}>{busy === 'test' ? 'testing…' : 'test'}</button>
        <button class="btn primary" disabled={!!busy || missing.length > 0} onclick={() => run('save')}>{busy === 'save' ? 'saving…' : item ? 'save' : 'save device'}</button>
        {#if failed}<button class="btn" onclick={() => run('save', true)}>save anyway</button>{/if}
        {#if missing.length}<span class="mono warn t">needs {missing.join(', ')}</span>{/if}
        {#if result}<span class="mono t {result.ok ? 'ok' : 'bad'}">{result.ok ? `● ok · ${result.detail || ''}` : `■ ${result.error || 'failed'}`}</span>{/if}
      </div>
    {/if}
    {#if err}<span class="mono t bad">{err}</span>{/if}
    <div class="row"><button class="btn" onclick={() => onclose?.(null)}>cancel</button>
      <span class="dim t">the test reads the device with these values (nothing is changed on it); secrets are sealed in the gateway</span></div>
  </div>
</Section>

<style>
  .steps { display: flex; flex-direction: column; gap: 10px; }
  .row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
  .fields { display: flex; gap: 8px; align-items: flex-start; }
  .col { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
  .n { color: var(--sig); font-size: 12px; width: 14px; }
  .ev { display: flex; flex-direction: column; gap: 2px; padding-left: 22px; }
  .field { padding: 5px 8px; font-size: 12px; }
  .t { font-size: 11px; }
  .bad { color: var(--bad); }
  .warn { color: var(--warn); }
  .ok { color: var(--ok); }
</style>

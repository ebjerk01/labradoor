<script>
  // One config field's input (manifest config.fields / config.collections fields): url, text, secret, bool, int, enum,
  // list, multiline. A secret is write-only: its box stays empty and the placeholder says whether one is set
  // (`isSet`). `value` is the shown value; every edit calls onchange(new value) (undefined = untouched secret).
  let { f, value, isSet = false, disabled = false, onchange } = $props();
  const id = `cf-${Math.random().toString(36).slice(2, 9)}`;
</script>

<label class="fl" for={id}>
  <span class="mono lbl" title={f.help || ''}>{f.label || f.key}{f.required ? ' *' : ''}</span>
  {#if f.type === 'bool'}
    <button {id} type="button" class="tog mono" aria-pressed={value !== false} {disabled}
      onclick={() => onchange(!(value !== false))}>{value !== false ? 'on' : 'off'}</button>
  {:else if f.type === 'enum'}
    <select {id} class="field mono" value={value ?? ''} {disabled} onchange={(e) => onchange(e.currentTarget.value)}>
      {#each f.options as o}<option value={o}>{o}</option>{/each}
    </select>
  {:else if f.type === 'secret' && f.multiline}
    <textarea {id} class="field mono area" rows="4" spellcheck="false" autocomplete="off" {disabled}
      placeholder={isSet ? '•••••• set — paste to replace' : 'not set'} value={value ?? ''}
      oninput={(e) => onchange(e.currentTarget.value || undefined)}></textarea>
  {:else if f.type === 'secret'}
    <input {id} class="field mono" type="password" autocomplete="new-password" {disabled}
      placeholder={isSet ? '•••••• set — type to replace' : 'not set'} value={value ?? ''}
      oninput={(e) => onchange(e.currentTarget.value || undefined)} />
  {:else if f.type === 'int'}
    <input {id} class="field mono" type="number" min={f.min} max={f.max} value={value ?? ''} {disabled}
      oninput={(e) => onchange(e.currentTarget.value === '' ? null : Number(e.currentTarget.value))} />
  {:else if f.type === 'list'}
    <input {id} class="field mono" value={(value || []).join(', ')} {disabled} placeholder={f.placeholder || ''}
      oninput={(e) => onchange(e.currentTarget.value.split(',').map((x) => x.trim()).filter(Boolean))} />
  {:else if f.multiline}
    <textarea {id} class="field mono area" rows="3" spellcheck="false" placeholder={f.placeholder || ''} value={value ?? ''}
      {disabled} oninput={(e) => onchange(e.currentTarget.value)}></textarea>
  {:else}
    <input {id} class="field mono" type={f.type === 'url' ? 'url' : 'text'} placeholder={f.placeholder || ''} value={value ?? ''}
      {disabled} oninput={(e) => onchange(e.currentTarget.value)} />
  {/if}
  {#if f.help}<span class="dim small help">{f.help}</span>{/if}
</label>

<style>
  .fl { display: grid; grid-template-columns: 150px minmax(0, 360px); gap: 4px 12px; align-items: center; }
  .lbl { font-size: 12px; color: var(--dim); }
  .help { grid-column: 2; }
  .small { font-size: 11.5px; }
  .field { padding: 5px 8px; font-size: 12px; }
  .area { resize: vertical; min-height: 56px; white-space: pre; overflow-x: auto; }
  .tog { justify-self: start; min-width: 52px; padding: 4px 10px; font-size: 11.5px; border: 1px solid var(--line); border-radius: 12px; background: transparent; color: var(--dim); }
  .tog[aria-pressed="true"] { background: var(--sig); border-color: var(--sig); color: var(--sigink); }
  @media (max-width: 700px) { .fl { grid-template-columns: 1fr; } .help { grid-column: 1; } }
</style>

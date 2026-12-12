<script>
  let { data } = $props();
  const ok = $derived((data?.rows ?? []).filter((r) => r.status === 'ok' || r.status === 'busy').length);
  const bad = $derived((data?.rows ?? []).filter((r) => r.status === 'error'));
</script>

{#if data}
<div class="t">
  <span class="mono big">{ok}<span class="dim">/{data.rows.length}</span></span>
  <span class="cap">devices reachable{#if bad.length} · <span class="bad">{bad.map((r) => r.name).join(', ')} down</span>{/if}</span>
</div>
{/if}

<style>
  .t { display: flex; flex-direction: column; margin-top: auto; gap: 2px; }
  .big { font-size: 30px; font-weight: 500; letter-spacing: -.02em; }
  .bad { color: var(--bad); }
</style>

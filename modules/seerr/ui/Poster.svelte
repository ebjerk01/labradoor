<script>
  // TMDB poster through the connector (lab's CSP allows same-origin images only); a quiet block when there is none.
  // ctx.image turns the connector's /api/m/seerr/… path into what <img> can show, also sandboxed (docs/sdk.md#files).
  let { src = null, alt = '', kind = '', w = null, ctx = null } = $props();
  const PRE = '/api/m/seerr/';
  let broken = $state(false);
  let url = $state(null);
  $effect(() => {
    url = null;
    broken = false;
    if (!src) return;
    if (!ctx?.image || !src.startsWith(PRE)) { url = src; return; }
    let gone = false;
    ctx.image(src.slice(PRE.length - 1)).then((u) => { if (!gone) url = u; }, () => { if (!gone) broken = true; });
    return () => { gone = true; };
  });
</script>

<span class="p" style:width={w ? `${w}px` : null}>
  {#if url && !broken}<img src={url} {alt} loading="lazy" decoding="async" onerror={() => (broken = true)} />
  {:else}<span class="mono none">{kind === 'tv' ? 'tv' : kind === 'person' ? '◦' : 'mv'}</span>{/if}
</span>

<style>
  .p { display: block; aspect-ratio: 2 / 3; background: var(--track); border-radius: 3px; overflow: hidden; flex: none; }
  img { width: 100%; height: 100%; object-fit: cover; display: block; }
  .none { display: flex; height: 100%; align-items: center; justify-content: center; color: var(--faint); font-size: 11px; }
</style>

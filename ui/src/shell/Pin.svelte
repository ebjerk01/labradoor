<script>
  // The star next to a page or an object: pins it to the top of the menu (lab.togglePin), or takes it off.
  import { lab } from '$lab/lab.svelte.js';
  let { id, name } = $props();
  const on = $derived(lab.pins.includes(id));
</script>

<button class="pin" class:on aria-pressed={on} aria-label="{on ? 'Unpin' : 'Pin'} {name}" title={on ? 'unpin from the menu' : 'pin to the menu'} onclick={() => lab.togglePin(id)}>
  <svg width="14" height="14" viewBox="0 0 24 24" fill={on ? 'currentColor' : 'none'} stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" aria-hidden="true">
    <path d="M12 3l2.7 5.8 6.3.8-4.6 4.3 1.2 6.3L12 17.1l-5.6 3.1 1.2-6.3L3 9.6l6.3-.8z" /></svg>
</button>

<style>
  .pin { display: inline-flex; align-items: center; justify-content: center; flex: none; width: 28px; height: 28px; border: none; border-radius: 4px; background: none; color: var(--dim); padding: 0; }
  .pin:hover { background: var(--raise); color: var(--ink); }
  .pin.on { color: var(--sig); }
</style>

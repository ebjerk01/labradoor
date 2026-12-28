<script>
  // One Proxmox request as a button: hidden when the manifest says no, dashed "· ask" when owner-only for this user,
  // and the shell's dialog first when `confirm` is set (stop, rollback, delete, migrate, resize).
  import Icon from '$lab/Icon.svelte';
  import { pveAct } from './pve.svelte.js';
  let { ctx, path, body = {}, label, text = '', icon = '', confirm = false, method = 'POST', disabled = false, done = null } = $props();

  const v = $derived(ctx.can(method, path));
  let busy = $state(false);

  async function go() {
    if (confirm && v === 'yes' && !await ctx.confirm(typeof confirm === 'string' ? confirm : `${label}?`, { action: text || label })) return;
    busy = true;
    const r = await pveAct(ctx, method, path, typeof body === 'function' ? body() : body, label);
    busy = false;
    if (r && done) done(r);
  }
</script>

{#if v !== 'no'}
  <button class="btn sm" class:ask={v === 'ask'} disabled={disabled || busy} onclick={go}
    title={v === 'ask' ? 'owner only: asks the owner for a one-time approval' : label}>
    {#if v === 'ask'}<Icon name="lock" size={11} />{:else if icon}<Icon name={icon} size={11} />{/if}
    {#if busy}<span class="spin"></span>{/if}{text || label}{#if v === 'ask'}<span class="dim">· ask</span>{/if}
  </button>
{/if}

<style>
  .sm { padding: 2px 7px; font-size: 11px; gap: 4px; }
  .ask { border-style: dashed; border-color: var(--sig); }
</style>

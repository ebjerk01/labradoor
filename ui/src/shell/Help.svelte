<script>
  // The ? page (key ?, the button at the foot of the menu, Ctrl-K "help"): keys, what the signs mean, and the words the
  // pages use. Guests get only what their pages have.
  import { lab } from '$lab/lab.svelte.js';
  import Glyph from '$lab/Glyph.svelte';
  import Icon from '$lab/Icon.svelte';
  import { trap } from './trap.js';
  const staff = $derived(lab.role !== 'guest');
  const close = () => (lab.help = false);
</script>

{#if lab.help}
  <div class="shade" role="presentation" onclick={close}></div>
  <div class="help" role="dialog" aria-modal="true" aria-labelledby="help-t" use:trap>
    <div class="hd"><h2 id="help-t">Keys and signs</h2><button class="btn x" data-first aria-label="Close" onclick={close}>✕</button></div>

    <h3 class="mono dim">~/keys</h3>
    <dl>
      <dt><kbd>Ctrl K</kbd> <kbd>/</kbd></dt><dd>find a machine, service or page{staff ? ', or run a task: “restart proxy”' : ''}</dd>
      <dt><kbd>Esc</kbd></dt><dd>close what is on top</dd>
      <dt><kbd>↑</kbd> <kbd>↓</kbd></dt><dd>walk the menu; <kbd>←</kbd> <kbd>→</kbd> fold and unfold</dd>
      <dt><kbd>?</kbd></dt><dd>this page</dd>
    </dl>

    <h3 class="mono dim">~/signs</h3>
    <dl>
      <dt><Glyph status="ok" /></dt><dd>works</dd>
      <dt><Glyph status="warn" /></dt><dd>works, but needs a look</dd>
      <dt><Glyph status="bad" /></dt><dd>broken or down</dd>
      <dt><Glyph status="off" /></dt><dd>switched off</dd>
      <dt><Glyph status="unknown" /></dt><dd>nothing reports on it</dd>
      {#if lab.role === 'admin'}<dt><Icon name="lock" size={13} label="lock" /></dt><dd>the owner decides: your click sends a request, and it runs once when approved</dd>{/if}
      <dt>☆</dt><dd>pin it to the top of the menu{staff ? '; on a number: keep it on the overview' : ''}</dd>
    </dl>

    <h3 class="mono dim">~/words</h3>
    <dl class="w">
      <dt>module</dt><dd>a service {lab.brand} is connected to; it adds pages, tiles and alerts</dd>
      <dt>object</dt><dd>one machine, service or site. Its panel collects what every module knows about it</dd>
      {#if staff}
        <dt>ack</dt><dd>“I have seen this”: the alert leaves the list for everyone, and returns if it gets worse</dd>
        <dt>snooze</dt><dd>the same for 1 hour, 1 day or 7 days</dd>
        <dt>assign</dt><dd>who looks at it. Nobody gets a message; it moves to the top of their list</dd>
      {:else}
        <dt>my apps</dt><dd>what you can use here. Missing something? Ask the owner at the bottom of that page</dd>
      {/if}
    </dl>
  </div>
{/if}

<style>
  .shade { position: fixed; inset: 0; background: var(--shade); z-index: 48; }
  .help { position: fixed; z-index: 49; top: 8vh; left: 50%; transform: translateX(-50%); width: min(560px, calc(100vw - 16px)); max-height: 84vh;
    overflow-y: auto; overscroll-behavior: contain; background: var(--panel); border: 1px solid var(--line); border-radius: 6px;
    box-shadow: 0 20px 60px rgba(0, 0, 0, .35); padding: 16px 20px 20px; }
  .hd { display: flex; align-items: center; justify-content: space-between; }
  h2 { margin: 0; font-size: 17px; font-weight: 600; }
  h3 { margin: 18px 0 6px; font-size: 11px; font-weight: 400; }
  dl { display: grid; grid-template-columns: 84px 1fr; gap: 6px 14px; margin: 0; font-size: 13px; align-items: baseline; }
  dt { white-space: nowrap; }
  .w dt { font-weight: 600; }
  dd { margin: 0; color: var(--dim); }
  kbd { font-family: "Geist Mono Variable", ui-monospace, monospace; font-size: 11px; border: 1px solid var(--line); padding: 1px 6px; border-radius: 3px; color: var(--ink); }
</style>

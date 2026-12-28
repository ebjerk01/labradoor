<script>
  // The one "are you sure?" dialog (lab.confirm, ctx.confirm, action.confirm): the question, what it means, what else it
  // hits, and a button that names the action. Cancel has the focus, Esc and a click outside cancel.
  import { lab } from '$lab/lab.svelte.js';
  import { trap } from './trap.js';
  const a = $derived(lab.asking);
</script>

{#if a}
  {#key a}
    <div class="shade" role="presentation" onclick={() => a.answer(false)}></div>
    <div class="dlg" role="alertdialog" aria-modal="true" aria-labelledby="ask-t" aria-describedby="ask-d" use:trap>
      {#if a.from}<span class="mono dim from">{a.from} asks</span>{/if}
      <h2 id="ask-t">{a.title}</h2>
      <div id="ask-d">
        {#if a.detail}<p>{a.detail}</p>{/if}
        {#if a.affects?.length}
          <p><span class="warn">▲</span> {a.affects.length === 1 ? 'This also hits' : `${a.affects.length} others are hit too:`}
            <span class="mono">{a.affects.slice(0, 12).join(', ')}{a.affects.length > 12 ? ` and ${a.affects.length - 12} more` : ''}</span></p>
        {/if}
      </div>
      <div class="btns">
        <button class="btn" data-first onclick={() => a.answer(false)}>cancel</button>
        <button class="btn primary yes" onclick={() => a.answer(true)}>{a.action}</button>
      </div>
    </div>
  {/key}
{/if}

<style>
  .shade { position: fixed; inset: 0; background: var(--shade); z-index: 60; }
  .dlg { position: fixed; z-index: 61; top: 22vh; left: 50%; transform: translateX(-50%); width: min(460px, calc(100vw - 24px)); max-height: 70vh;
    overflow-y: auto; background: var(--panel); border: 1px solid var(--line); border-radius: 6px; box-shadow: 0 20px 60px rgba(0, 0, 0, .35); padding: 18px 20px 16px; }
  .from { font-size: 11px; }
  h2 { margin: 0; font-size: 16px; font-weight: 600; overflow-wrap: anywhere; }
  p { white-space: pre-line; margin: 8px 0 0; font-size: 13px; color: var(--dim); overflow-wrap: anywhere; }
  p .mono { font-size: 12px; color: var(--ink); }
  .btns { display: flex; justify-content: flex-end; gap: 8px; margin-top: 18px; }
  .btns .btn { min-height: 32px; }
</style>

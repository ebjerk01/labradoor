<script>
  // ~/agent — the AI agent at a glance: the VM, which AI works in which mode, the extras, the Claude app, and how to
  // change any of it. Nothing here acts on the agent: the setup is changed by its installer on the Proxmox host.
  import Section from '$lab/Section.svelte';
  import Stats from '$lab/Stats.svelte';
  import Glyph from '$lab/Glyph.svelte';
  import Icon from '$lab/Icon.svelte';
  import { ago, safeUrl } from '$lab/sdk.js';
  import { MODES, SAFEGUARDS, EXTRAS, CONFIGURE, objectId, vmState, modeLine, uptimeText } from './logic.js';
  let { data, ctx } = $props();

  const pve = $derived(ctx.peer('proxmox'));
  const st = $derived(vmState(data, pve));
  const obj = $derived(objectId(data, pve));
  const appUrl = $derived(safeUrl(ctx.settings?.app_url || 'https://claude.ai/code'));
  const signIn = $derived(data.auth === 'apikey' ? 'API key' : 'subscription');
</script>

<div class="view">
  <div class="bar">
    <span class="cap">~/agent</span>
    <span class="mono dim note">{data.up ? `checked ${ago(data.at, ctx.now)} ago` : data.error || st.text}</span>
  </div>

  <Section title="agent vm" src="agent">
    <Stats cols={3} items={[
      { n: 'state', v: st.text, s: st.status },
      { n: 'up', v: data.up ? uptimeText(data.uptime) : '–' },
      { n: 'vmid', v: data.vmid ?? '–' },
    ]} />
    {#if ctx.object(obj)}<button class="lnk mono" onclick={() => ctx.open(obj)}>{obj} ›</button>{/if}
    {#if !data.up}
      <p class="mono dim p">The status page on the agent VM does not answer. If the VM runs, check its service: <span class="code">systemctl --user status lab-status</span> (as the agent user), or run <span class="code">labradoor-agent check</span> on the Proxmox host.</p>
    {/if}
  </Section>

  {#if data.up}
    <Section title="ai and mode" src="agent">
      <div class="rows">
        {#each data.ai as a (a.id)}
          <div class="r"><Glyph status="ok" /><span class="mono nm">{a.name}</span>
            <span class="mono dim">{a.version || 'version unknown'}{a.primary ? ' · does the work (lab)' : ' · advises'} · sign-in: {signIn}</span></div>
        {:else}
          <div class="r"><Glyph status="warn" /><span class="mono dim">no AI installed</span></div>
        {/each}
      </div>
      <div class="rows">
        <div class="r"><Glyph status={data.mode === 'full' ? 'warn' : 'ok'} /><span class="mono nm">{modeLine(data)}</span><span class="mono dim">{MODES[data.mode].text}</span></div>
        {#each data.safeguards as s (s)}
          <div class="r sub"><span class="mono dim">asks before: {SAFEGUARDS[s]}</span></div>
        {/each}
        <div class="r sub"><span class="mono dim">Proxmox: {data.proxmox === 'readonly' ? 'read-only everywhere' : 'its own VMs in pool "agent"; read-only for every other guest'}</span></div>
      </div>
    </Section>

    <Section title="extras" src="agent">
      <div class="rows">
        {#each data.extras as x (x)}
          <div class="r"><Glyph status={x === 'app' && !data.app.running ? 'warn' : 'ok'} /><span class="mono nm">{x}</span><span class="mono dim">{EXTRAS[x] || ''}</span></div>
        {:else}
          <div class="r"><span class="mono dim">none switched on</span></div>
        {/each}
      </div>
    </Section>

    {#if data.app.enabled}
      <Section title="claude app" src="agent">
        <p class="mono dim p">Chat with the agent from the Claude app on a phone or desktop: its sessions are listed as <span class="code">{data.app.name}</span>{data.app.running ? '' : ' (the connection is not running: in the agent VM, lab --app)'}.</p>
        {#if appUrl}<a class="btn open" href={appUrl} target="_blank" rel="noopener noreferrer"><Icon name="ext" size={12} /> Open in Claude app</a>{/if}
      </Section>
    {/if}
  {/if}

  <Section title="change the setup" src="agent">
    <p class="mono dim p">On the Proxmox host, as root. The wizard asks again (AI, sign-in, mode, safeguards, extras, backups) and applies only what changed:</p>
    <pre class="cmd mono">{CONFIGURE}</pre>
    <p class="mono dim p">Also: <span class="code">labradoor-agent check</span> (silent when all is fine), <span class="code">update</span>, <span class="code">allow ID</span>, <span class="code">rotate-token</span>. Start the agent in a terminal: <span class="code">lab</span>.</p>
  </Section>
</div>

<style>
  .bar { display: flex; gap: 10px; align-items: center; justify-content: space-between; padding: 12px 20px; border-bottom: 1px solid var(--line); }
  .note { font-size: 11px; }
  .rows { display: flex; flex-direction: column; gap: 6px; }
  .r { display: flex; gap: 8px; align-items: baseline; flex-wrap: wrap; font-size: 12px; }
  .r.sub { padding-left: 18px; }
  .nm { color: var(--ink); }
  .p { font-size: 12px; margin: 0; line-height: 1.5; }
  .code { color: var(--ink); }
  .cmd { margin: 0; padding: 10px 12px; border: 1px solid var(--line); background: var(--raise); font-size: 13px; user-select: all; overflow-x: auto; }
  .open { align-self: flex-start; display: inline-flex; gap: 6px; align-items: center; text-decoration: none; }
</style>

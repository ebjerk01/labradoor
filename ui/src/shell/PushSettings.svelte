<script>
  // Settings → you → notifications (the owner): approval requests on this phone or browser, a test, and the other devices.
  import { lab } from '$lab/lab.svelte.js';
  import { api } from '$lab/api.js';
  import { ago } from '$lab/fmt.js';
  import { supported, needsInstall, thisDevice, turnOn, turnOff } from './push.js';

  let info = $state(null), err = $state(''), busy = $state(false), here = $state(null);
  const can = supported(), install = needsInstall();
  const mine = $derived(info?.devices.find((d) => d.hash === here));
  const blocked = can && Notification.permission === 'denied';

  async function load() {
    try { info = await api.get('/api/push'); here = can ? await thisDevice() : null; } catch (e) { err = e.message; }
  }
  $effect(() => { load(); });
  async function run(fn, ok) {
    busy = true;
    try { const devices = await fn(); if (devices) info = { ...info, devices }; here = can ? await thisDevice() : null; if (ok) lab.notify(ok); } catch (e) { lab.notify(e.message, 'bad'); }
    busy = false;
  }
  const on = () => run(() => turnOn(info.key), 'notifications are on for this device');
  const remove = (d) => run(async () => { if (d.hash === here) await turnOff(); return (await api.post(`/api/push/${d.id}/remove`)).devices; });
  const test = (d) => run(async () => {
    const r = (await api.post(`/api/push/${d.id}/test`)).devices;
    setTimeout(load, 4000);   // whether the push service took it
    return r;
  }, 'sent: it should show up in a few seconds');
</script>

<section>
  <div class="sh"><span class="cap">~/notifications</span><span class="mono dim">approval requests only · per device</span></div>
  <div class="in">
    {#if err}<p class="dim">{err}</p>
    {:else if !info}<p class="mono dim">loading …</p>
    {:else}
      {#if install}<p>On an iPhone or iPad, first add {lab.brand} to the home screen (Share → Add to Home Screen) and open it from there.</p>
      {:else if !can}<p>This browser has no notifications for websites.</p>
      {:else if blocked}<p>This browser blocks notifications for this site. Allow them in the site's settings (the icon left of the address), then reload.</p>
      {:else if !mine}<button class="btn primary" disabled={busy} onclick={on}>turn on for this device</button>{/if}
      {#each info.devices as d (d.id)}
        <div class="dev"><span class="nm">{d.label}{#if d.hash === here}<span class="mono sig"> this device</span>{/if}</span>
          <span class="mono dim">{#if d.error}<span class="warn">▲</span> {d.error}{:else if d.last_ok}last sent {ago(d.last_ok, lab.now)} ago{:else}on since {ago(d.created, lab.now)}{/if}</span>
          <button class="btn" disabled={busy} onclick={() => test(d)}>send a test</button>
          <button class="btn" disabled={busy} onclick={() => remove(d)}>turn off</button></div>
      {/each}
      <p class="dim small">The message goes through your browser maker's push service without any content; the text comes straight from {lab.brand} when it arrives.</p>
    {/if}
  </div>
</section>

<style>
  section { border-top: 1px solid var(--line); }
  .sh { display: flex; gap: 12px; align-items: baseline; padding: 14px 20px 8px; flex-wrap: wrap; }
  .sh .mono { font-size: 11.5px; }
  .in { padding: 0 20px 16px; font-size: 13px; max-width: 720px; }
  p { margin: 6px 0; }
  .small { font-size: 12px; }
  .dev { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 12px; padding: 8px 0; border-bottom: 1px solid var(--q); }
  .dev .mono { font-size: 11.5px; }
  .nm { flex: 1 1 160px; }
</style>

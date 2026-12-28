<script>
  import { lab } from '$lab/lab.svelte.js';
  import Rail from './shell/Rail.svelte';
  import Topbar from './shell/Topbar.svelte';
  import Ticker from './shell/Ticker.svelte';
  import ObjectPanel from './shell/ObjectPanel.svelte';
  import Palette from './shell/Palette.svelte';
  import Approvals from './shell/Approvals.svelte';
  import Confirm from './shell/Confirm.svelte';
  import Help from './shell/Help.svelte';
  import Login from './shell/Login.svelte';
  import Setup from './shell/Setup.svelte';
  import Enrol from './shell/Enrol.svelte';
  import Overview from './views/Overview.svelte';
  import MyApps from './views/MyApps.svelte';
  import Wall from './views/Wall.svelte';
  import Map from './views/Map.svelte';
  import Log from './views/Log.svelte';
  import AlertLog from './views/AlertLog.svelte';
  import People from './views/People.svelte';
  import Settings from './views/Settings.svelte';
  import ModuleHome from './views/ModuleHome.svelte';

  const setupPage = location.pathname === '/setup';  // first run: /setup#<one-time token>
  if (setupPage) lab.applyTheme(); else lab.boot();

  function onkey(e) {
    if (lab.asking) { if (e.key === 'Escape') lab.asking.answer(false); return; }  // the open question comes first
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(e.target?.tagName);
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); lab.help = false; lab.palette = !lab.palette; }
    else if (!typing && e.key === '/' && lab.me) { e.preventDefault(); lab.help = false; lab.palette = true; }
    else if (!typing && e.key === '?' && lab.me && !lab.palette) { e.preventDefault(); lab.help = !lab.help; }
    else if (e.key === 'Escape') { if (lab.help) lab.help = false; else if (lab.palette) lab.palette = false; else if (lab.drawer) lab.drawer = null; else if (lab.panelOpen && lab.view !== 'map') lab.close(); }
  }
  const showPanel = $derived(lab.panelOpen && !!lab.sel);
</script>

<svelte:window onkeydown={onkey} />

{#if setupPage}
  <Setup />
{:else if !lab.booted}
  <div class="boot mono dim"><span class="spin">booting lab</span></div>
{:else if !lab.me}
  <Login />
{:else if lab.me.mustEnrol}
  <Enrol />
{:else}
  {#if lab.demo}
    <div class="demo mono" role="note">
      <span class="warn">▲</span> demo · sample data, nothing here is real and nothing you do changes anything ·
      <span class="dim">view as</span>
      {#each lab.demo.roles as r}<button class="lnk" class:on={lab.role === r} onclick={() => lab.demoRole(r)}>{r}</button>{/each}
    </div>
  {/if}
  <div class="shell">
    <Rail />
    <main class="main">
      {#if !lab.nav.byId.get(lab.view)?.home}<h1 class="sr">{lab.nav.byId.get(lab.view)?.label || lab.view}</h1>{/if}
      <Topbar />
      <Ticker />
      {#if Object.keys(lab.errors).length}
        <div class="errs mono">{#each Object.entries(lab.errors) as [m, e]}<span><span class="warn">▲</span> {m}: {e}</span>{/each}</div>
      {/if}
      <div class="body">
        <div class="view">
          {#if lab.view === 'overview'}<Overview />
          {:else if lab.view === 'my-apps'}<MyApps />
          {:else if lab.view === 'wall'}<Wall />
          {:else if lab.view === 'map'}<div class="scroll-x"><Map /></div>
          {:else if lab.view === 'alert-log'}<AlertLog />
          {:else if lab.view === 'log'}<Log />
          {:else if lab.view === 'people'}<People />
          {:else if lab.view === 'settings'}<Settings />
          {:else if lab.nav.byId.get(lab.view)?.home}<ModuleHome module={lab.nav.byId.get(lab.view).module} />
          {:else}
            {@const mv = lab.moduleViews.find((v) => v.id === lab.view)}
            {#if mv}{@const C = mv.component}<C data={lab.data[mv.module]} ctx={lab.ctx(mv.module)} {...(mv.props || {})} />
            {:else}<p class="mono dim pad">no such view: {lab.view}</p>{/if}
          {/if}
        </div>
        {#if showPanel}<ObjectPanel />{/if}
      </div>
    </main>
  </div>
  <Palette />
  <Approvals />
  <Help />
  <Confirm />
  {#if lab.toast}<div class="toast mono" class:bad={lab.toast.kind === 'bad'} role="status">{lab.toast.msg}</div>{/if}
{/if}

<style>
  .demo { display: flex; flex-wrap: wrap; gap: 6px 10px; align-items: center; padding: 5px 16px; font-size: 11.5px;
    border-bottom: 1px solid var(--warn); background: var(--raise); }
  .demo button { background: none; border: 0; padding: 0; font: inherit; cursor: pointer; }
  .demo button.on { color: var(--sig); text-decoration: underline; }
  .boot { min-height: 100vh; display: grid; place-items: center; }
  .boot .spin { display: inline-flex; flex-direction: row-reverse; gap: 8px; }
  .shell { display: flex; flex-wrap: wrap; min-height: 100vh; }
  .main { flex: 999 1 560px; min-width: 0; display: flex; flex-direction: column; }
  .body { flex: 1; display: flex; flex-wrap: wrap; min-height: 0; align-items: stretch; }
  .view { flex: 999 1 560px; min-width: 0; }
  .pad { padding: 20px; }
  .errs { display: flex; flex-wrap: wrap; gap: 16px; padding: 6px 20px; font-size: 11.5px; color: var(--dim); border-bottom: 1px solid var(--line); }
  .toast { position: fixed; bottom: 18px; left: 50%; transform: translateX(-50%); background: var(--raise); border: 1px solid var(--sig);
    padding: 8px 14px; border-radius: 4px; font-size: 12px; z-index: 50; box-shadow: 0 10px 30px rgba(0, 0, 0, .3); }
  .toast.bad { border-color: var(--bad); color: var(--bad); }
</style>

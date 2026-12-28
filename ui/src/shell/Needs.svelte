<script>
  // "Needs you now": what waits for this person. The owner: requests to decide; everyone: alerts nobody has taken care of.
  import { lab } from '$lab/lab.svelte.js';
  import AlertList from './AlertList.svelte';
  import { byNeed } from './numbers.js';

  const owner = $derived(lab.role === 'owner');
  const approvals = $derived(owner ? lab.approvals.filter((a) => a.status === 'pending') : []);
  const access = $derived(lab.role !== 'guest' ? lab.access.filter((r) => r.status === 'open') : []);
  const sorted = $derived(byNeed(lab.alerts, lab.me?.username));
  const n = $derived(lab.needs.length + approvals.length + access.length);
  const count = (s) => lab.needs.filter((a) => a.status === s).length;
</script>

<section class="needs" aria-label="Needs you now">
  <div class="sh"><h2 class="cap">~/needs you now{n ? ` · ${n}` : ''}</h2>
    <span class="mono dim" style:white-space="pre">{[count('bad') && `${count('bad')} ■`, count('warn') && `${count('warn')} ▲`].filter(Boolean).join('  ')}</span>
    {#if lab.views.includes('alert-log')}<button class="lnk mono dim log" onclick={() => lab.go('alert-log')}>alert log →</button>{/if}</div>
  {#each approvals as a (a.id)}
    <div class="rq row"><span class="sig" aria-hidden="true">?</span><span class="tx"><b>{a.requester}</b> asks to run <b>{a.label}</b></span>
      <button class="btn" onclick={() => (lab.drawer = 'approvals')}>decide</button></div>
  {/each}
  {#each access as r (r.id)}
    <div class="rq row"><span class="sig" aria-hidden="true">?</span><span class="tx"><b>{r.username}</b> asks for access: “{r.text}”</span>
      <button class="btn" onclick={() => lab.go('people')}>{owner ? 'answer' : 'look'}</button></div>
  {/each}
  <AlertList alerts={sorted} max={6} grid none={approvals.length + access.length ? '' : 'all quiet ● nothing needs you'} />
</section>

<style>
  .needs { border-bottom: 1px solid var(--line); }
  .sh { display: flex; align-items: baseline; gap: 14px; padding: 12px 20px 8px; }
  h2 { margin: 0; font-weight: 400; }
  .sh .mono { font-size: 12px; }
  .log { margin-left: auto; color: var(--dim); }
  .log:hover { color: var(--sig); }
  .rq { display: flex; align-items: center; gap: 10px; padding: 7px 18px; border-top: 1px solid var(--q); font-size: 13px; }
  .tx { flex: 1; min-width: 0; overflow-wrap: anywhere; }
  .rq b { font-weight: 600; }
</style>

<script>
  // A sandboxed module's facet, tile or view (host.svelte.js): its own frame, fed the props and a snapshot of ctx, sized
  // to what it shows. Rendered by the shell exactly like a module's own component.
  import { untrack } from 'svelte';
  import { Frame } from './frame-host.js';
  import { clone } from './bridge.js';

  let { host, part, name, data, ctx, object = null, ...rest } = $props();
  let box;
  let height = $state(part === 'view' ? 320 : 40);
  let failed = $state('');
  let ready = $state(false);

  const frame = new Frame({
    title: `${host.name}: ${name} (sandboxed)`,
    handle: (op, a) => host.serve(ctx, op, a, { onheight: (h) => (height = h) }),
    onkill: (why) => (failed = why),
  });
  // the facet's object as this module may see it (host.view: its own part only, unless ui.reads has "objects")
  const snapProps = () => clone({ data, object: host.view(object), ...Object.fromEntries(Object.entries(rest).filter(([k]) => k !== 'ctx')) });

  $effect(() => {
    box.append(frame.el);
    frame.ready
      .then(() => frame.request('init', { id: host.id, code: host.code, part, name, state: host.state(ctx, object?.id),
        props: untrack(snapProps) }, 120000))
      .then(() => (ready = true))
      .catch((e) => (failed = e.message));
    return () => frame.kill('closed');
  });
  $effect(() => {
    // follows the shell clock, this module's change counter, settings, peers … (snapshot reads them)
    void [ctx.now, ctx.rev, ctx.settings, ctx.selected?.()];
    if (ready) frame.send('state', host.state(ctx, object?.id));
  });
  $effect(() => {
    const p = snapProps();
    if (!ready) return;
    frame.send('state', host.state(ctx, object?.id));   // new data: peers and objects have likely moved on too
    frame.send('props', p);
  });
</script>

<div class="sbx" class:view={part === 'view'} bind:this={box} style:height="{failed ? 'auto' : `${height}px`}">
  {#if failed}<p class="mono dim err"><span class="warn">▲</span> {host.name}: {failed}</p>{/if}
</div>

<style>
  .sbx { position: relative; width: 100%; min-width: 0; }
  .sbx.view { min-height: calc(100vh - 140px); }
  .sbx :global(iframe.lab-sandbox) { display: block; border: 0; width: 100%; height: 100%; background: transparent; }
  .err { margin: 6px 0; font-size: 12px; }
</style>

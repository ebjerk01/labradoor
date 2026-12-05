<script>
  // Wall tile: is the agent VM there, which AI works in which mode, how many extras are on.
  import { statusVar } from '$lab/fmt.js';
  import { vmState, aiLine, modeLine } from './logic.js';
  let { data, ctx } = $props();
  const st = $derived(vmState(data, ctx.peer('proxmox')));
</script>

<span class="mono big" style:color={statusVar(st.status)}>{data.up ? modeLine(data) : st.text}</span>
<span class="mono dim s">{#if data.up}{aiLine(data)} · {data.extras.length} extra{data.extras.length === 1 ? '' : 's'}{:else}agent VM{/if}</span>

<style>
  .big { font-size: 24px; font-weight: 500; margin-top: auto; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .s { font-size: 11px; }
</style>

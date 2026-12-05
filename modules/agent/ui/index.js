// agent — the optional AI agent (docs/agent.md): a Claude Code / Codex CLI in a VM of its own that acts on the lab.
// This module only SHOWS it: the VM's state, which AI and mode, the extras that are on, a link to the Claude app and
// the command that changes the setup. Read-only: one GET to the agent VM's status page through the gateway (signed
// X-Lab-Auth; modules/agent/README.md). It does not start, stop or steer the agent, and has nothing to do with the
// `ai` module (the API-key assistant that proposes changes inside lab).
import { errText, siteStatus } from '$lab/sdk.js';
import { normalize, problems, objectId, vmState, aiLine, modeLine, CONFIGURE } from './logic.js';
import AgentView from './AgentView.svelte';
import Tile from './Tile.svelte';
import Facet from './Facet.svelte';

export default {
  id: 'agent',

  // An unreachable status page is not a failing module: it is something to show ("stopped", "unreachable").
  async load(ctx) {
    const at = Date.now() / 1000;
    try {
      return { ...normalize(await ctx.api.get('/api/status')), up: true, at };
    } catch (e) {
      if (e?.status === 401 || e?.status === 403) throw e;   // not for this user / not logged in: the shell's business
      return { ...normalize(null), up: false, error: errText(e), at };
    }
  },

  objects(d, ctx) {
    const pve = ctx?.peer('proxmox');
    const st = vmState(d, pve);
    const worst = siteStatus(problems(d, pve));
    return [{ id: objectId(d, pve), type: 'machine', name: objectId(d, pve), kind: 'ai agent',
      status: st.status === 'ok' ? worst : st.status, meta: d.up ? `${aiLine(d)} · ${modeLine(d)}` : st.text }];
  },

  alerts: (d, ctx) => problems(d, ctx?.peer('proxmox')),
  kpis: (d, ctx) => [{ label: 'ai agent', value: d.up ? modeLine(d) : vmState(d, ctx?.peer('proxmox')).text, sub: d.up ? aiLine(d) : '',
    status: d.up ? siteStatus(problems(d, ctx?.peer('proxmox'))) : vmState(d, ctx?.peer('proxmox')).status }],

  actions(object, d, ctx) {
    if (object.id !== objectId(d, ctx?.peer('proxmox')) || !d.up || !d.app.enabled) return [];
    return [{ label: 'open in Claude app', icon: 'ext', url: ctx.settings?.app_url || 'https://claude.ai/code' }];
  },

  search: (d, ctx) => [{ label: 'AI agent', sub: d.up ? `${aiLine(d)} · ${modeLine(d)}` : 'unreachable', object: objectId(d, ctx?.peer('proxmox')) },
    { label: 'AI agent: change the setup', sub: CONFIGURE, run: () => ctx.go('agent') }],

  facets: { machine: Facet },
  tiles: [{ id: 'agent', label: 'ai agent', w: 2, h: 1, component: Tile }],
  views: [{ id: 'agent', label: 'AI agent', icon: 'shell', component: AgentView }],
};

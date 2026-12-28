// authentik — identity in lab: users, groups, app access, events. Backend = the authentik connector (connectors/authentik):
// Authentik's API with a service-account token from the module config (RBAC role, not superuser), a fixed set of
// writes and a protect list it enforces for everyone (users/groups/apps come back with `lab_protected`). Every change
// is owner-only; admins ask the owner.
import IdentityView from './IdentityView.svelte';
import PersonFacet from './PersonFacet.svelte';
import GroupFacet from './GroupFacet.svelte';
import PeopleTile from './PeopleTile.svelte';
import LoginsTile from './LoginsTile.svelte';
import { humans, prot, U } from './ak.js';
import { ago, cached, soft } from '$lab/sdk.js';

// Authentik lists only the apps the CALLER may open (the full list is superuser-only, and the connector's account is
// deliberately not), so the connector walks providers → app slugs → each app (cached 10 min there). That first walk
// can take a few seconds, so it runs in the background: load() never waits for it.
let appsNow = { apps: [], providers: [] };
let appsAsked = false;
function apps(ctx) {
  const first = !appsAsked;
  appsAsked = true;
  cached(`${ctx.id}:apps`, 600000, () => ctx.api.get('/api/lab/apps')).then((a) => {
    const changed = first || a.apps.length !== appsNow.apps.length || a.apps.some((x, i) => x.pk !== appsNow.apps[i]?.pk);
    appsNow = a;
    if (changed) ctx.refresh();
  }, () => { appsAsked = false; });
  return { list: appsNow.apps, providers: appsNow.providers, ready: appsNow.apps.length > 0 || !first };
}

const LOGIN = new Set(['login', 'login_failed', 'logout', 'user_write', 'password_set', 'model_created', 'model_deleted']);

export default {
  id: 'authentik',

  async load(ctx) {
    // users, groups and bindings change rarely: 20 s cache (a write through lab drops it). Events are always fresh.
    const q = { page_size: 300 };
    const [users, groups, bindings, events, status] = await Promise.all([
      cached(`${ctx.id}:d:users`, 20000, () => ctx.api.get('/api/v3/core/users/', { ...q, ordering: 'username' })),
      cached(`${ctx.id}:d:groups`, 20000, () => ctx.api.get('/api/v3/core/groups/', { ...q, ordering: 'name', include_users: 'false' })),
      cached(`${ctx.id}:d:bindings`, 20000, () => ctx.api.get('/api/v3/policies/bindings/', { page_size: 500 })),
      soft(ctx.api.get('/api/v3/events/events/', { page_size: Number(ctx.settings.events) || 60, ordering: '-created' }), { results: [] }),
      soft(cached(`${ctx.id}:status`, 300000, () => ctx.api.get('/api/lab/status')), {}),
    ]);
    const a = apps(ctx);
    return { users: users.results, groups: groups.results, apps: a.list, providers: a.providers, appsReady: a.ready,
      bindings: bindings.results, log: events.results, events: events.results.filter((e) => LOGIN.has(e.action)), status };
  },

  objects(d, ctx) {
    const out = [];
    for (const u of humans(d.users)) {
      const gs = (u.groups_obj || []).map((g) => g.name);
      out.push({ id: `user:${u.username}`, type: 'person', name: u.name || u.username, kind: u.is_superuser ? 'superuser' : u.type,
        status: u.is_active ? 'ok' : 'off', meta: `${u.username} · ${gs.length} groups · ${u.last_login ? 'seen ' + ago(Date.parse(u.last_login) / 1000, ctx.now) + ' ago' : 'never logged in'}`,
        ownerOnly: 'identity · authentik', pk: u.pk });
    }
    for (const g of d.groups) {
      out.push({ id: `group:${g.name}`, type: 'group', name: g.name, kind: g.is_superuser ? 'superuser group' : 'group',
        status: 'ok', meta: `${(g.users || []).length} members`, ownerOnly: 'identity · authentik', pk: g.pk });
    }
    return out;
  },

  alerts(d) {
    const hour = Date.now() / 1000 - 3600;
    const fails = d.events.filter((e) => e.action === 'login_failed' && Date.parse(e.created) / 1000 > hour);
    return fails.length >= 5 ? [{ key: 'authentik:login_failed', status: 'warn', title: `${fails.length} failed Authentik logins in the last hour`,
      detail: [...new Set(fails.map((e) => e.context?.username || e.user?.username))].join(', '), since: Date.parse(fails.at(-1).created) / 1000, view: 'identity', tile: 'logins' }] : [];
  },

  kpis(d) {
    const hs = humans(d.users);
    return [{ label: 'people', value: `${hs.filter((u) => u.is_active).length}`, sub: `${d.groups.length} groups · ${d.appsReady ? d.apps.length : '…'} apps`, view: 'identity' }];
  },

  ticker(d, ctx) {
    return d.events.slice(0, 5).map((e) => ({
      g: e.action === 'login_failed' ? '▲' : '●', c: e.action === 'login_failed' ? 'var(--warn)' : 'var(--ok)', s: 'auth',
      object: e.user?.username ? `user:${e.user.username}` : undefined, m: `${e.user?.username || e.context?.username || '?'} ${e.action.replace('_', ' ')} · ${ago(Date.parse(e.created) / 1000, ctx.now)} ago`,
    }));
  },

  actions(obj, d) {
    if (obj.type !== 'person') return [];
    const u = d.users.find((x) => x.pk === obj.pk);
    if (!u || prot(u)) return [];  // protected: the connector would refuse it, for the owner too
    return [
      { label: `${u.is_active ? 'deactivate' : 'activate'} user ${u.username}`, icon: 'lock', method: 'PATCH', path: `${U}${u.pk}/`,
        body: { is_active: !u.is_active }, confirm: u.is_active ? `deactivate ${u.username}? They can't sign in to any app until activated again.` : false },
    ];
  },

  views: [{ id: 'identity', label: 'Identity', icon: 'shield', component: IdentityView, min: 'admin' }],
  facets: { person: PersonFacet, group: GroupFacet },
  tiles: [
    { id: 'people', label: 'people', w: 4, h: 2, component: PeopleTile, min: 'admin' },
    { id: 'logins', label: 'logins', w: 4, h: 2, component: LoginsTile, min: 'admin' },
  ],
};

// The shell's state. Modules plug in through hooks on their ui/index.js default export:
//   load(ctx)                 → data (called every refresh)
//   objects(data, ctx)        → [{id, type, name, kind, status, parent?, cpu?, mem?, disk?, upd?, backup?, meta?}]
//   kpis(data) / alerts(data) / ticker(data) / search(data)
//   tiles: [{id, label, w, h, component, min?}]          facets: {objectType: Component}
//   views: [{id, label, icon, component, min?}]  → own pages, grouped under the module's own section in the rail
//          (props {data, ctx}; ids are global: prefix them with the module id when they could collide)
//   ctx.api: get/text/post/patch/del/put/upload(path, blob); manifest route "audit": false skips the audit row (upload chunks)
//   actions(object, data, ctx) → [{label, icon, method, path, body, confirm?} | {label, icon, url}]   status(data, ref) → ok|warn|bad|null
//   search(data, ctx) → [{label, sub, status?, object?, url?, run?}] (static, for Ctrl-K)   lookup: async (q, ctx) → same (q ≥ 3 chars)
//   (picked: run() if given — e.g. ai's "? question" — else open object, else url; see palette.js)
//   overlay: async (ctx) → {edges, nodes} discovered links the Map view draws over the topology (overlay.js; netmgmt)
//   ctx also carries what modules used to take from this singleton (now, me, go, open, objects, alerts, prefs …) and
//   ctx.peer(id) / ctx.via(id) for modules listed in the manifest's "requires". Modules use ctx + $lab/sdk.js only
//   (docs/sdk.md); "manifest": 2 modules must not import this file (tests/module_isolation.test.mjs).
// Objects with the same id from several modules merge into one, so a machine collects every module's facets.
import { api, moduleApi, collectionApi } from './api.js';
import { loadUi, uiSource } from './modules.js';
import { verdict, buildNav, allowedViews } from './routes.js';
import { worst, RANK, safeUrl } from './fmt.js';
import { peerGuard, readonly, changeTracker, qs } from './sdk-core.js';
import { HOST, CONTRIB, safePath, checkSave, toBlob, imageSrc } from '../sandbox/bridge.js';
import { download } from '../sandbox/files.js';
import { startWorker } from '../shell/push.js';
import { mergeAlerts, isQuiet, reportOf } from '../shell/alert-state.js';

const REFRESH_MS = 15000;
const REPORT_S = 300;   // every module's alerts go to the gateway this often; changes at once

function localGet(k, d) { try { return localStorage.getItem(k) ?? d; } catch { return d; } }
function localSet(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode */ } }

class Lab {
  me = $state(null);
  sso = $state(false);
  ssoName = $state('');
  roleGroups = $state(null);  // the SSO groups that make owner / admin (LAB_OWNER_GROUP / LAB_ADMIN_GROUP)
  brand = $state('labradoor');  // LAB_BRAND (the user's instance calls itself 'lab')
  setup = $state(false);  // first run: no owner yet (the login page points at the setup link)
  demo = $state(null);    // demo mode (gateway/lab/demo.py): {roles, cookie}; sample data, no login
  booted = $state(false);
  registry = $state(null);
  data = $state({});
  errors = $state({});
  denied = $state({});  // module id → time when its backend says "nothing for you" (403, or its own 401: no account there)
  loading = $state(false);
  topology = $state({ zones: [], nodes: [], links: [] });
  audit = $state([]);
  approvals = $state([]);
  access = $state([]);      // guests asking for access: own ones, for admins and the owner everyone's (gateway/lab/access.py)
  prefs = $state({});
  view = $state('overview');
  sel = $state(null);
  panelOpen = $state(false);
  lens = $state('status');
  palette = $state(false);
  help = $state(false);    // the ? page (shell/Help.svelte)
  asking = $state(null);   // the open "are you sure?" dialog (confirm(), shell/Confirm.svelte)
  tab = $state('you');     // the Settings page's tab (routes.js SETTINGS_TABS)
  recent = $state([]);     // the last pages and objects opened in this browser: 'v:<view>' / 'o:<object>'
  drawer = $state(null);
  toast = $state(null);
  theme = $state(localGet('lab.theme', 'auto'));
  now = $state(Date.now() / 1000);
  hist = $state({}); // object id -> last ~40 cpu samples (one per refresh), for sparklines; kept over a reload (#keepHist)
  lastRefresh = $state(0);

  role = $derived(this.me?.role || 'guest');
  #uiSrc = {};               // module id → where its loaded UI came from (modules.js uiSource)
  uiMods = $state.raw({});  // module id → its UI half, loaded per user from the registry (modules.js)
  live = $state(false);     // the push stream (/api/events) is connected
  rev = $state({});          // module id → change counter (ctx.rev; lazy() loads follow it): changeTracker in sdk-core.js
  #changed = changeTracker(this.rev);
  #lastLoad = {};           // module id → when its load() last ran
  active = $derived((this.registry?.modules || []).filter((m) => this.uiMods[m.id]).map((m) => ({ ...m, ui: this.uiMods[m.id] })));
  moduleViews = $derived(this.active.flatMap((m) => (m.ui.views || [])
    .filter((v) => allowedViews([v], this.role).length)
    .map((v) => ({ ...v, module: m.id, moduleName: m.name, moduleIcon: m.icon }))));
  sections = $derived(this.active.filter((m) => this.moduleViews.some((v) => v.module === m.id))
    .map((m) => ({ id: m.id, name: m.name, icon: m.icon || 'node', views: this.moduleViews.filter((v) => v.module === m.id) })));
  // the rail / start page / Ctrl-K / router model: modules grouped by category, unique labels, module pages (routes.js)
  nav = $derived(buildNav(this.active.map((m) => ({ id: m.id, name: m.name, icon: m.icon, category: m.category, views: m.ui.views })),
    this.role, this.role === 'guest' ? ['my-apps', 'wall', 'settings'] : ['overview', 'wall', 'map', 'alert-log', 'log', 'people', 'settings']));
  views = $derived([...this.nav.top, ...this.nav.entries, ...this.nav.bottom].map((e) => e.id));
  objects = $derived(this.#buildObjects());
  // alerts: what the modules say is wrong now (computed here) + what the gateway keeps about each (alert-state.js)
  alertRows = $state.raw([]);
  #ownAlerts = $derived(this.#collectAlerts());   // Map module → its complete list; a module whose hook threw is not in it
  alerts = $derived(mergeAlerts([...this.#ownAlerts.values()].flat(), this.alertRows, this.now)
    .sort((a, b) => RANK[b.status] - RANK[a.status] || (a.since || a.first || 0) - (b.since || b.first || 0)));
  needs = $derived(this.alerts.filter((a) => !isQuiet(a)));   // nobody acknowledged or snoozed these: they count and colour
  kpis = $derived(this.#collect('kpis'));
  ticker = $derived(this.prefs.ticker === false ? [] : [...this.#collect('ticker'), ...this.audit.slice(0, 8).map((a) => ({
    g: '●', c: 'var(--sig)', s: a.module || 'lab', m: `${a.username || '-'} · ${a.action}${a.target ? ' ' + a.target : ''}`,
    audit: true, open: a.target || undefined,  // the ticker opens the target object (or the log)
  }))]);
  tiles = $derived(this.#buildTiles());

  ctx(mid) {
    const mod = this.active.find((m) => m.id === mid);
    const lab = this;
    const dev = !!import.meta.env?.DEV;  // dev: an undeclared peer or a write to read-only data throws; production: null / ignored
    const may = peerGuard(mid, mod?.requires, dev);
    const live = (id) => this.active.some((m) => m.id === id);
    return {
      id: mid,
      role: this.role,
      settings: mod?.settings || {},
      api: moduleApi(mid),
      // this module's own config collection (manifest config.collections): list/test/add/edit/remove, owner only
      collection: (key) => collectionApi(mid, key),
      can: (method, path) => verdict(mod, method, path),
      // path may carry a ?query: the approval stores it and the approved run gets it back
      ask: (method, path, body, label, reason) => this.ask(mid, method, path, body, label, reason),
      open: (id) => this.open(id),
      notify: (msg, kind) => this.notify(msg, kind),
      confirm: (text, opts) => this.confirm(text, opts),
      data: () => this.data[mid],
      refresh: () => this.refresh(),
      // a write went through (act() calls it): drop this module's cached() values, reload its open lazy() data
      changed: () => this.changed(mid),
      get rev() { return lab.rev[mid] || 0; },
      // module SDK (docs/sdk.md): the shell state a module may use, so it never imports this file
      get now() { return lab.now; },
      get me() { return readonly(lab.me, dev, 'ctx.me'); },
      go: (view) => this.go(view),
      canGo: (view) => this.views.includes(view),
      close: () => this.close(),
      selected: () => this.sel,
      object: (id) => readonly(this.objects.get(id) ?? null, dev, 'a lab object'),
      objects: () => this.objects,
      // the open alerts nobody snoozed; who looks at them and their notes stay in the shell
      alerts: () => readonly(this.alerts.filter((a) => !a.snoozed)
        .map(({ id: _i, acked: _a, assignee: _w, note: _n, noteBy: _b, ...a }) => a), dev, 'the alert list'),
      topology: () => readonly(this.topology || {}, dev, 'the topology'),  // the map's nodes/links/zones (read-only)
      prefs: {
        get: (key, dflt) => this.prefs[`${mid}.${key}`] ?? dflt,
        set: (key, value) => this.savePref(`${mid}.${key}`, value),
      },
      // another module's loaded data (read-only) / its ctx to act through its routes: only for modules this one's
      // manifest lists in "requires"; null when that module is not active for this user or has no data yet
      peer: (id) => (may(id, 'peer') && live(id) && this.data[id] != null ? readonly(this.data[id], dev, `${id}'s data`) : null),
      via: (id) => (may(id, 'via') && live(id) ? this.ctx(id) : null),
      // a file for the viewer, and an image of this module's backend for <img src> (docs/sdk.md#files): the same
      // checks as for a sandboxed module (bridge.js), so a module behaves the same sandboxed or not
      save: async (body, filename, type) => {
        const f = checkSave({ blob: toBlob(body, type), name: filename, type });
        download(f.blob, f.name, f.type);
        return { name: f.name, size: f.blob.size };
      },
      image: async (src, query) => {
        const s = imageSrc(src);
        if (s.inline) return s.inline;
        let p = safePath(mid, s.path, location.origin);
        const q = qs(query);
        if (q) p += (p.includes('?') ? '&' : '?') + q;
        return `/api/m/${mid}${p}`;
      },
      // for the module sandbox's host only (ui/src/sandbox/): never reaches a sandboxed module
      [HOST]: {
        get entry() { return mod; },
        get views() { return lab.views; },
        get theme() { return lab.theme; },
        get prefs() {
          const pre = `${mid}.`;
          return Object.fromEntries(Object.entries(lab.prefs).filter(([k]) => k.startsWith(pre)).map(([k, v]) => [k.slice(pre.length), v]));
        },
      },
    };
  }

  // owner's per-module switches (Settings → ~/modules): _ticker, _overview (also kpis), _alerts, _tiles
  on(m, sw) { return (m.settings || {})[sw] !== false; }

  #collect(hook) {
    const sw = { ticker: '_ticker', kpis: '_overview' }[hook];
    const out = [];
    for (const m of this.active) {
      if (sw && !this.on(m, sw)) continue;
      const d = this.data[m.id];
      if (d == null || typeof m.ui[hook] !== 'function') continue;
      try { for (const x of m.ui[hook](d, this.ctx(m.id)) || []) out.push({ ...x, module: m.id }); } catch (e) { console.error(m.id, hook, e); }
    }
    return out;
  }

  #collectAlerts() {
    const out = new Map();
    for (const m of this.active) {
      const d = this.data[m.id];
      if (d == null) continue;
      if (typeof m.ui.alerts !== 'function' || !this.on(m, '_alerts')) { out.set(m.id, []); continue; }
      try { out.set(m.id, (m.ui.alerts(d, this.ctx(m.id)) || []).map((x) => ({ ...x, module: m.id }))); } catch (e) { console.error(m.id, 'alerts', e); }
    }
    return out;
  }

  // --- alert state shared through the gateway (gateway/lab/alerts.py): admins and the owner only -------------------
  #sent = {};          // module id → what was last reported
  #sentAll = 0;
  #reporting = null;
  // tell the gateway what is wrong now (it keeps since when, and the history); its answer is the state of all of them
  async #reportAlerts() {
    if (this.role === 'guest' || !this.me || this.#reporting) return this.#reporting;
    const now = Date.now() / 1000, all = now - this.#sentAll >= REPORT_S;
    // a module whose last load failed shows old data: that says nothing about now
    const lists = new Map([...this.#ownAlerts].filter(([id]) => !this.errors[id] && !this.denied[id]));
    const modules = reportOf(lists, this.#sent, all);
    if (!modules) return;
    if (all) this.#sentAll = now;
    this.#reporting = api.post('/api/alerts/report', { modules }).then((r) => { this.alertRows = r.alerts; })
      .catch(() => { this.#sent = {}; }).finally(() => { this.#reporting = null; });   // told again with the next refresh
    return this.#reporting;
  }
  #alertsTimer = 0;
  #loadAlerts() {   // someone else's change (push hint): a burst → one request
    clearTimeout(this.#alertsTimer);
    this.#alertsTimer = setTimeout(() => api.get('/api/alerts').then((r) => { this.alertRows = r.alerts; }).catch(() => {}), 400);
  }
  // one action on an alert, for everyone: ack | reset | snooze {hours} | assign {to} | note {text} → true when it went through
  async alertAct(a, action, extra = {}) {
    if (this.role === 'guest') return false;
    try {
      // the app behind the module may have a snooze of its own (a monitoring app: also stops its mails): that one too
      const own = action === 'snooze' ? a.snooze : action === 'reset' && a.snoozed?.own ? a.unsnooze : null;
      if (own) {
        safePath(a.module, own.path, location.origin);   // stays the module's (docs/sdk.md#sandbox)
        const ctx = this.ctx(a.module);
        if (ctx.can('POST', own.path) === 'yes') {
          await ctx.api.post(own.path, { ...(own.body || {}), ...(extra.hours ? { hours: extra.hours } : {}) });
          this.refreshModule(a.module);
        } else if (action === 'reset') { this.notify(`${a.module} snoozed this itself, and you may not end that`, 'bad'); return false; }
      }
      if (!a.id) {   // so new that the gateway has not heard of it yet
        this.#sent = {};
        await this.#reportAlerts();
        a = this.alerts.find((x) => x.module === a.module && x.key === a.key && !!x.personal === !!a.personal) || a;
      }
      if (!a.id) throw new Error('this alert just ended');
      this.alertRows = (await api.post('/api/alerts/act', { ids: [a.id], do: action, ...extra })).alerts;
      return true;
    } catch (e) { this.notify(`${a.title}: ${e.message}`, 'bad'); return false; }
  }
  #staff = null;
  // who an alert can be assigned to: [{username, display}] of the owner and admin accounts
  staff() {
    return (this.#staff ||= api.get('/api/users').then((r) => r.users.filter((u) => u.role !== 'guest' && !u.disabled))
      .catch(() => { this.#staff = null; return []; }));
  }

  #buildObjects() {
    const map = new Map();
    for (const m of this.active) {
      const d = this.data[m.id];
      if (d == null || typeof m.ui.objects !== 'function') continue;
      let list = [];
      try { list = m.ui.objects(d, this.ctx(m.id)) || []; } catch (e) { console.error(m.id, 'objects', e); }
      for (const o of list) {
        const cur = map.get(o.id);
        // what each module emitted for this object (sandbox/bridge.js objectView: a sandboxed module without
        // ui.reads "objects" gets only its own part back)
        if (!cur) { map.set(o.id, { ...o, sources: [m.id], types: o.type ? [o.type] : [], [CONTRIB]: { [m.id]: o } }); continue; }
        // a sandboxed module only fills in fields nobody set yet: it can't restyle another module's object (status
        // still goes to the worst of all)
        const add = Object.fromEntries(Object.entries(o).filter(([k, v]) => v !== undefined && v !== null
          && !(['name', 'kind', 'parent', 'type', 'meta'].includes(k) && cur[k] != null) && !(m.sandbox && cur[k] != null)));
        // every source's type is kept, so each module's facet shows up on the merged object (npm host = bilinfo …)
        const types = o.type && !cur.types.includes(o.type) ? [...cur.types, o.type] : cur.types;
        map.set(o.id, { ...cur, ...add, status: worst(cur.status, o.status), sources: [...cur.sources, m.id], types,
          [CONTRIB]: { ...cur[CONTRIB], [m.id]: o } });
      }
    }
    for (const n of this.topology.nodes || []) {
      const st = this.#topoStatus(n);
      const cur = map.get(n.id);
      if (cur) map.set(n.id, { ...cur, icon: n.icon || cur.icon, meta: cur.meta || n.meta, status: worst(cur.status, st) });
      else map.set(n.id, { id: n.id, type: n.type || 'external', name: n.label || n.id, kind: n.kind || '', icon: n.icon,
        meta: n.meta || '', status: st || 'unknown', about: n.about || '', sources: ['lab'] });
    }
    for (const [id, why] of Object.entries(this.topology.ownerOnly || {})) {
      const o = map.get(id);
      if (o) map.set(id, { ...o, ownerOnly: why });
    }
    // an object with open alerts is never shown greener than its worst alert (a down desktop that manage last saw
    // as "ok" stayed green while drift had 3 critical alerts on it)
    for (const a of this.alerts) {
      const o = a.object && map.get(a.object);
      if (!o || a.snoozed) continue;
      o.alerts = (o.alerts || 0) + 1;
      if (a.status === 'bad' || a.status === 'warn') o.status = worst(o.status, a.status);
    }
    return map;
  }

  #topoStatus(n) {
    const refs = n.status ? (Array.isArray(n.status) ? n.status : [n.status]) : [];
    const res = [];
    for (const r of refs) {
      const m = this.active.find((x) => x.id === r.module);
      if (m && typeof m.ui.status === 'function' && this.data[m.id] != null) res.push(m.ui.status(this.data[m.id], r.ref));
    }
    return res.length ? worst(...res) : null;
  }

  #buildTiles() {
    const out = [];
    for (const m of this.active) {
      if (!this.on(m, '_tiles')) continue;
      for (const t of m.ui.tiles || []) {
        if (t.min === 'admin' && this.role === 'guest') continue;
        if (t.min === 'owner' && this.role !== 'owner') continue;
        out.push({ ...t, key: `${m.id}.${t.id}`, module: m.id });
      }
    }
    const order = this.prefs['wall.order'] || [];
    const idx = (k) => { const i = order.indexOf(k); return i < 0 ? 1e6 : i; };
    return out.sort((a, b) => idx(a.key) - idx(b.key));
  }

  facets(obj) {
    if (!obj) return [];
    const out = [];
    for (const m of this.active) {
      const f = m.ui.facets || {};
      const t = [obj.type, ...(obj.types || [])].find((x) => x && f[x]);
      const C = (t && f[t]) || f['*'];
      if (C && this.data[m.id] != null) out.push({ module: m.id, name: m.name, component: C });
    }
    return out;
  }

  actions(obj) {
    if (!obj) return [];
    const out = [];
    for (const m of this.active) {
      if (typeof m.ui.actions !== 'function' || this.data[m.id] == null) continue;
      const ctx = this.ctx(m.id);
      for (const a of m.ui.actions(obj, this.data[m.id], ctx) || []) {
        const v = a.url && !a.method ? 'yes' : ctx.can(a.method, a.path);
        if (v !== 'no') out.push({ ...a, module: m.id, verdict: v, on: obj.id });
      }
    }
    return out;
  }

  // --- lifecycle ---------------------------------------------------------------------------------------------
  async boot() {
    this.applyTheme();
    this.#readHash();
    window.addEventListener('popstate', () => this.#popped());  // Back / Forward, a typed address, location.hash = …
    try {
      const me = await api.get('/api/me');
      this.me = me.user;
      this.sso = me.sso;
      this.ssoName = me.ssoName || '';
      if (me.brand) this.brand = me.brand;
      this.roleGroups = me.roleGroups || null;
      this.setup = !!me.setup;
      this.demo = me.demo || null;
    } catch { this.me = null; }
    this.booted = true;
    if (!this.me || this.me.mustEnrol) return;  // mustEnrol: only the 2FA enrolment screen until it is done
    await this.loadRegistry();
    const [prefs] = await Promise.allSettled([api.get('/api/prefs'),
      this.role !== 'guest' ? api.get('/api/topology').then((t) => (this.topology = t)) : null]);
    if (prefs.status === 'fulfilled') this.prefs = prefs.value.prefs || {};
    if (!location.hash && this.prefs.home && this.views.includes(this.prefs.home)) this.view = this.prefs.home;
    { const v = this.nav.resolve(this.view); this.tab = this.nav.tab(this.view) || 'you'; this.view = v && this.views.includes(v) ? v : this.views[0]; }
    this.#writeHash('replace');
    try { this.recent = JSON.parse(localGet(`lab.recent.${this.me.username}`, '[]')).filter((k) => typeof k === 'string').slice(0, 12); } catch { /* none yet */ }
    this.#oldHist();
    if (new URLSearchParams(location.search).get('approvals')) this.#openApprovals();
    startWorker((url) => { if (url.includes('approvals=1')) this.#openApprovals(); else if (url.includes('#/')) location.hash = url.slice(url.indexOf('#')); });
    await this.refresh();
    this.#connectEvents();
    // a module loads when it is due: its own `poll` (seconds) or the base interval — the user's refresh pref, else 15 s,
    // or 30 s while the push stream is up (writes, settings, approvals and health changes then arrive at once).
    // pref 0 = no polling. Always a full refresh when the tab becomes visible again.
    const tick = () => setTimeout(() => {
      if (!document.hidden && Number(this.prefs.refresh) !== 0) this.refresh(false);
      tick();
    }, 5000);
    tick();
    document.addEventListener('visibilitychange', () => { if (!document.hidden && Date.now() / 1000 - this.lastRefresh > 5) this.refresh(); });
    $effect.root(() => { $effect(() => {
      const n = this.needs.length, label = this.nav.byId.get(this.view)?.label;
      document.title = `${n ? `(${n}) ` : ''}${label ? `${label} · ` : ''}${this.brand}`;
    }); });
    setInterval(() => { this.now = Date.now() / 1000; }, 5000);
    setInterval(() => { if (!document.hidden) this.loadRegistry(); }, 60000);
  }

  async loadRegistry() {
    try {
      const reg = await api.get('/api/registry');
      // (re)load a module's UI when it is new for this tab or its source changed (an installed module was updated,
      // rolled back, or replaced the bundled one); a removed module drops out of `active` with its registry entry
      const missing = (reg.modules || []).filter((m) => !this.uiMods[m.id] || this.#uiSrc[m.id] !== uiSource(m));
      if (missing.length) {
        const got = await loadUi(missing);
        for (const m of missing) {
          if (!got[m.id]) continue;
          this.#uiSrc[m.id] = uiSource(m);
          this.uiMods[m.id]?.dispose?.();   // a sandboxed module's old frames go with its old UI
        }
        this.uiMods = { ...this.uiMods, ...got };
      }
      this.registry = reg;
      if (this.registry.approvalsPending || this.drawer === 'approvals') this.loadApprovals();
      if (this.registry.accessPending) this.loadAccess();
    } catch (e) {
      if (e.status === 401) { this.me = null; }
    }
  }

  #again = false;
  baseSeconds() {
    const pref = Number(this.prefs.refresh);
    return pref > 0 ? Math.max(5, pref) : this.live ? 30 : REFRESH_MS / 1000;
  }

  // force (default): every module now (after an action, tab back in view). force=false: only modules that are due.
  async refresh(force = true) {
    // a refresh asked for while one runs (e.g. a module's task just ended) runs once more afterwards, not never
    if (this.loading) { if (force) this.#again = true; return; }
    const now = Date.now() / 1000;
    const base = this.baseSeconds();
    const due = this.active.filter((m) => force || now - (this.#lastLoad[m.id] || 0) >= Math.max(5, Number(m.ui.poll) || base) - 1);
    if (!due.length) return;
    this.loading = true;
    const jobs = due.map((m) => this.#loadModule(m, now));
    if (this.role !== 'guest' && (force || now - (this.#lastLoad._audit || 0) >= base - 1)) {
      this.#lastLoad._audit = now;
      jobs.push(api.get('/api/audit', { limit: 30 }).then((r) => (this.audit = r.audit)).catch(() => {}));
    }
    await Promise.all(jobs);
    this.loading = false;
    this.lastRefresh = Date.now() / 1000;
    if (this.#again) { this.#again = false; setTimeout(() => this.refresh(), 0); }
    for (const o of this.objects.values()) {
      if (o.cpu == null) continue;
      const h = this.hist[o.id] || [];
      h.push(o.cpu);
      this.hist[o.id] = h.slice(-40);
    }
    this.#keepHist();
    this.#reportAlerts();
  }

  // the CPU graphs survive a reload: this tab's storage, this user, not older than a few minutes (a gap would be a lie)
  #keepHist() {
    const h = Object.fromEntries(Object.entries(this.hist).map(([k, v]) => [k, v.map((x) => Math.round(x * 10) / 10)]));
    try { sessionStorage.setItem('lab.hist', JSON.stringify({ who: this.me?.username, at: Date.now(), h })); } catch { /* full or private mode */ }
  }
  #oldHist() {
    try {
      const x = JSON.parse(sessionStorage.getItem('lab.hist') || 'null');
      if (x && x.who === this.me.username && Date.now() - x.at < 5 * 60000) this.hist = x.h;
    } catch { /* starts empty */ }
  }

  // a write reached module mid (remote: the gateway's push hint): see changeTracker in sdk-core.js
  changed(mid, remote = false) { return this.#changed(mid, remote); }

  // one module now (a push hint said it changed)
  async refreshModule(id) {
    const m = this.active.find((x) => x.id === id);
    if (!m) return;
    await this.#loadModule(m, Date.now() / 1000);
    this.lastRefresh = Date.now() / 1000;
    this.#reportAlerts();
  }

  async #loadModule(m, now) {
    if (typeof m.ui.load !== 'function') return;
    if (this.denied[m.id] && now - this.denied[m.id] < 300) return;  // "no access" is asked again every 5 min, not every 15 s
    this.#lastLoad[m.id] = now;
    try {
      this.data[m.id] = await m.ui.load(this.ctx(m.id));
      delete this.errors[m.id];
      delete this.denied[m.id];
    } catch (e) {
      // the app itself says "nothing for you" (no account there): quiet, not an error, and tiles say so instead of
      // spinning forever. A 401 from lab's own gateway ("not logged in") is a real logout, handled below.
      if (e.status === 403 || (e.status === 401 && e.body?.error !== 'not logged in')) {
        delete this.data[m.id];
        delete this.errors[m.id];
        this.denied[m.id] = Date.now() / 1000;
        return;
      }
      this.errors[m.id] = e.message;
      if (e.status === 401 && e.body?.error === 'not logged in') this.me = null;
    }
  }

  // Push hints from the gateway (gateway/lab/events.py): which module to reload now. EventSource reconnects by itself;
  // while it is down the tabs simply poll at the normal pace.
  #events = null;
  #pending = {};
  #connectEvents() {
    if (typeof EventSource === 'undefined' || this.#events) return;
    const es = (this.#events = new EventSource('/api/events'));
    es.onopen = () => { this.live = true; };
    es.onerror = () => { this.live = false; };
    es.onmessage = (msg) => {
      let ev;
      try { ev = JSON.parse(msg.data); } catch { return; }
      if ((ev.t === 'invalidate' || ev.t === 'health') && ev.m) {
        if (ev.t === 'invalidate') this.changed(ev.m, true);  // someone's write: cached values + open panels too
        clearTimeout(this.#pending[ev.m]);  // a burst of writes → one reload
        this.#pending[ev.m] = setTimeout(() => this.refreshModule(ev.m), 300);
      } else if (ev.t === 'registry') {
        this.loadRegistry().then(() => this.refresh());
      } else if (ev.t === 'approvals') {
        this.loadRegistry();
        this.loadApprovals();
      } else if (ev.t === 'alerts') this.#loadAlerts();
      else if (ev.t === 'access') this.loadAccess();
    };
  }

  // from a mail or a notification (/?approvals=1). The address loses it, so a reload doesn't open them again
  #openApprovals() {
    this.drawer = 'approvals';
    this.loadApprovals();
    if (location.search) history.replaceState(history.state, '', location.pathname + location.hash);
  }

  async loadApprovals() {
    try { this.approvals = (await api.get('/api/approvals')).approvals; } catch { /* ignore */ }
  }

  async loadAccess() {
    try { this.access = (await api.get('/api/access')).requests; } catch { /* ignore */ }
  }

  // --- navigation --------------------------------------------------------------------------------------------
  // The address is #/<view>[/<object in the panel>]. Every view and every object opened is one step in the browser's
  // history, so Back leaves them in order (on a phone: closes the object sheet). A step's state is {panel: n}: how
  // many steps ago the panel opened; closing the panel goes back those n steps, so it leaves no dead step behind.
  #leaving = false;     // a close() is on its way back (history.go is asynchronous)…
  #wanted = null;       // …and this navigation came in meanwhile: done when it has arrived
  #hash() {
    const view = this.view === 'settings' && this.tab !== 'you' ? `settings-${this.tab}` : this.nav.route(this.view);
    return `#/${view}${this.panelOpen && this.sel ? `/${encodeURIComponent(this.sel)}` : ''}`;
  }
  #writeHash(how = 'push', panel = 0) {
    if (this.#leaving) { this.#wanted = [how, panel]; return; }
    const h = this.#hash();
    if (h === location.hash) return;
    if (how === 'replace') history.replaceState(history.state, '', h);
    else history.pushState({ panel }, '', h);
  }
  #popped() {
    const wanted = this.#wanted;
    this.#leaving = false;
    this.#wanted = null;
    if (wanted) this.#writeHash(...wanted);
    else this.#readHash();
  }

  #readHash() {
    const h = location.hash.replace(/^#\/?/, '');
    const [view, obj] = h.split('/');
    if (/^[a-z][a-z0-9-]{0,30}$/.test(view || '')) {
      // a view this user doesn't have (a guest typing #/overview, an old bookmark) falls back to the first one
      const v = this.registry ? this.nav.resolve(view) : view;  // #/cloudflare, #/edge and #/mod-cdn style links
      this.view = !this.registry || this.views.includes(v) ? v : this.views[0];
      if (this.registry) this.tab = this.nav.tab(view) || 'you';
    }
    let id = '';
    try { id = decodeURIComponent(obj || ''); } catch { /* a cut-off %xx in a pasted link */ }
    if (id) this.sel = id;
    this.panelOpen = !!id;
  }

  go(view) {
    const tab = this.nav.tab(view) || 'you';
    view = this.nav.resolve(view) || view;  // a module id or short route works too (kpis, ticker items)
    if (!this.views.includes(view)) return;
    this.view = view;
    this.tab = tab;
    this.panelOpen = view === 'map' && !!this.sel;
    this.#writeHash();
    this.#visited(`v:${view}`);
  }

  open(id) {
    const steps = this.panelOpen ? history.state?.panel || 0 : 0;
    const linked = this.panelOpen && !steps;  // the panel came with the address: no step without it to go back to
    this.sel = id;
    this.panelOpen = true;
    this.#writeHash('push', linked ? 0 : steps + 1);
    this.#visited(`o:${id}`);
  }

  // --- shortcuts: what you pinned (a pref, so on every device) and what you opened last (this browser) ----------
  // A key is 'v:<view id>' or 'o:<object id>'. → {key, label, icon | status, active, run} | null (not there for you now)
  shortcut(key) {
    const id = key.slice(2);
    if (key.startsWith('v:')) {
      const e = this.nav.byId.get(id);
      return e ? { key, label: e.label, icon: e.icon, active: this.view === id && !this.panelOpen, run: () => this.go(id) } : null;
    }
    const o = this.objects.get(id);
    return o ? { key, label: o.name || id, status: o.status, active: this.panelOpen && this.sel === id, run: () => this.open(id) } : null;
  }
  pins = $derived(Array.isArray(this.prefs['nav.pins']) ? this.prefs['nav.pins'] : []);
  togglePin(key) {
    const has = this.pins.includes(key);
    if (!has && this.pins.length >= 20) return this.notify('20 pins is the most: unpin something first', 'bad');
    return this.savePref('nav.pins', has ? this.pins.filter((k) => k !== key) : [...this.pins, key]);
  }
  #visited(key) {
    if (this.recent.slice(0, 4).includes(key) || this.nav.byId.get(key.slice(2))?.core) return;  // no reshuffling under the pointer
    this.recent = [key, ...this.recent.filter((k) => k !== key)].slice(0, 12);
    localSet(`lab.recent.${this.me?.username}`, JSON.stringify(this.recent));
  }

  close() {
    if (!this.panelOpen) return;
    this.panelOpen = false;
    const steps = this.#leaving ? 0 : history.state?.panel || 0;
    if (steps) { this.#leaving = true; history.go(-steps); } else this.#writeHash('replace');
  }

  // where an alert, a kpi or an event leads: its object (when some module knows it), its view, else its module's first
  // page → {run, to: label} | null
  target(x) {
    const id = x.object || x.open;
    if (id && this.objects.has(id)) return { run: () => this.open(id), to: this.objects.get(id).name };
    const v = x.view && this.nav.resolve(x.view);
    const e = v && this.views.includes(v) ? this.nav.byId.get(v) : this.nav.entries.find((n) => n.module === x.module);
    return e ? { run: () => this.go(e.id), to: e.label } : null;
  }

  setTheme(t) {
    this.theme = t;
    localSet('lab.theme', t);
    this.applyTheme();
  }

  applyTheme() {
    if (this.theme === 'auto') delete document.documentElement.dataset.theme;
    else document.documentElement.dataset.theme = this.theme;
  }

  async savePref(key, value) {
    this.prefs[key] = value;
    try { await api.post('/api/prefs', { key, value }); } catch (e) { this.notify(e.message, 'bad'); }
  }

  notify(msg, kind = 'ok') {
    this.toast = { msg, kind, at: Date.now() };
    const at = this.toast.at;
    setTimeout(() => { if (this.toast?.at === at) this.toast = null; }, 4000);
  }

  // --- actions + approvals -------------------------------------------------------------------------------------
  // Asks in the shell's dialog → true / false. text: "Question? What it means." (split at the first question mark).
  // action: the button (a verb: "reboot"), affects: names of other things it hits, from: the module that asks.
  // One at a time: a second question waits for the first answer.
  #askQueue = Promise.resolve();
  confirm(text, { action = 'continue', affects = [], from = '' } = {}) {
    const s = String(text);
    const i = s.search(/\?(\s|$)/);
    const title = i < 0 ? s : s.slice(0, i + 1), detail = i < 0 ? '' : s.slice(i + 1).trim();
    const next = this.#askQueue.then(() => new Promise((resolve) => {
      this.asking = { title, detail, action, affects, from, answer: (yes) => { this.asking = null; resolve(yes); } };
    }));
    this.#askQueue = next;
    return next;
  }
  // what goes down with an object: the guests that run on it
  #affected(id) {
    return [...this.objects.values()].filter((o) => o.parent === id && o.type === 'machine' && o.status !== 'off').map((o) => o.name || o.id);
  }

  async run(action) {
    if (action.url && !action.method) { const u = safeUrl(action.url); if (u) window.open(u, '_blank', 'noopener'); return; }
    // the path must stay this module's: fetch() would resolve ".." (also "%2e%2e") into any gateway endpoint with the
    // viewer's session (an action or an alert's snooze from a sandboxed module, docs/sdk.md#sandbox)
    try { safePath(action.module, action.path, location.origin); } catch { this.notify(`${action.label}: refused (bad path)`, 'bad'); return; }
    if (action.confirm && !await this.confirm(typeof action.confirm === 'string' ? action.confirm : `${action.label}?`,
      { action: action.label, affects: action.on ? this.#affected(action.on) : [] })) return;
    const ctx = this.ctx(action.module);
    if (action.verdict === 'ask') return this.ask(action.module, action.method, action.path, action.body, action.label);
    try {
      const m = { GET: () => ctx.api.get(action.path), PATCH: () => ctx.api.patch(action.path, action.body || {}),
        PUT: () => ctx.api.put(action.path, action.body || {}),
        DELETE: () => ctx.api.del(action.path) }[action.method] || (() => ctx.api.post(action.path, action.body || {}));
      const r = await m();
      this.changed(action.module);  // the open panel's lazy() data and the module's cached() values reload now
      // a module may follow up itself (e.g. proxmox watches the async task it started and reports when it ends)
      if (typeof action.done === 'function') action.done(r, ctx);
      else { this.notify(`${action.label} ✓${r?.queued === true ? ' (queued: runs at the next check-in)' : ''}`); this.refresh(); }
    } catch (e) {
      if (e.body?.approval) return this.ask(action.module, action.method, action.path, action.body, action.label);
      this.notify(`${action.label}: ${e.message}`, 'bad');
    }
  }

  async ask(module, method, path, body, label, reason = '') {
    const [p, query = ''] = String(path).split('?');  // the gateway stores the query separately and replays it
    try {
      const r = await api.post('/api/approvals', { module, method, path: p, query, body, label, reason });
      this.notify(`asked the owner: ${r.approval.label}`);
      this.loadApprovals();
      this.loadRegistry();
      return r.approval;
    } catch (e) { this.notify(e.message, 'bad'); return null; }
  }

  async decide(id, verb) {
    try {
      const r = await api.post(`/api/approvals/${id}/${verb}`, {});
      this.notify(`#${id} ${r.approval.status}`, r.approval.status === 'failed' ? 'bad' : 'ok');
    } catch (e) { this.notify(e.message, 'bad'); }
    this.loadApprovals();
    this.loadRegistry();
  }

  // demo mode: look at the sample lab as another role (the gateway reads the cookie; there is no login)
  demoRole(role) {
    if (!this.demo || !this.demo.roles.includes(role)) return;
    document.cookie = `${this.demo.cookie}=${role}; path=/; SameSite=Lax`;
    location.reload();
  }

  async logout() {
    if (this.demo) return;
    try { await api.post('/auth/logout'); } catch { /* ignore */ }
    try { sessionStorage.removeItem('lab.hist'); } catch { /* nothing kept */ }
    location.href = '/';
  }
}

export const lab = new Lab();

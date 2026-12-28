// The shell's side of the module sandbox (design: docs/sdk.md#sandbox). A sandboxed module's UI never runs in this
// page: loadUi (lib/modules.js) gets a stand-in UI object from sandboxUi() that looks like any module's to the shell,
//   * its hooks (load, objects, alerts, kpis, ticker, status, search, lookup, actions) run in one hidden frame per
//     module (the "runtime" frame) and come back as plain data;
//   * its facets, tiles and views are Part.svelte: one frame each, sized to its content.
// Every request a frame makes is checked by serve() against the module's manifest before the shell acts on it.
import { untrack } from 'svelte';
import { safeUrl } from '../lib/fmt.js';
import { qs } from '../lib/sdk-core.js';
import { HOST, METHODS, Refused, checkDescribe, checkHash, checkPref, checkSave, clip, clone, imageSrc, limiter, objectView,
  required, safePath, safeQuery, size, snapshot, statusRefs } from './bridge.js';
import { activated, download, fetchImage } from './files.js';
import Part from './Part.svelte';
import { Frame } from './frame-host.js';

const LOAD_MS = 120000;

let holder = null;
function hidden() {
  if (!holder) {
    holder = document.createElement('div');
    holder.hidden = true;
    holder.setAttribute('aria-hidden', 'true');
    document.body.append(holder);
  }
  return holder;
}

// A part (facet, tile, view) bound to its module: a component the shell renders like any other
function bound(host, part, name) {
  return (anchor, props) => Part(anchor, new Proxy(props, {
    get: (t, k) => (k === 'host' ? host : k === 'part' ? part : k === 'name' ? name : t[k]),
    has: (t, k) => k === 'host' || k === 'part' || k === 'name' || k in t,
  }));
}

export class Host {
  derived = {};
  acts = $state.raw({});
  #inflight = new Set();
  #seq = 0;
  #notes = [];
  #refreshed = 0;
  #saves = limiter(3, 10000, 'files saved');
  // a question or an approval request blocks or interrupts the viewer: a few per 10 s, and only right after a click or
  // key press (in the module's frame or the shell), never from a timer or a hook in the hidden frame (review S3)
  #asks = limiter(3, 10000, 'questions');
  #images = limiter(240, 60000, 'images');
  #imagesOut = 0;
  ctx = null;

  constructor(entry, code) {
    this.entry = entry;
    this.code = code;   // an installed module's bundle (text); undefined = a bundled module's chunk
  }

  get id() { return this.entry.id; }
  get name() { return this.entry.name || this.entry.id; }

  // an object as this module may see it (bridge.js objectView: without ui.reads "objects" only its own part of it)
  view(obj) {
    return objectView(obj, this.id, new Set(this.entry.ui?.reads || []));
  }

  // the plain data a frame builds its ctx from (bridge.js snapshot); never makes the caller depend on it
  state(c, shown = null) {
    return untrack(() => snapshot(c, c?.[HOST] || { entry: this.entry }, shown));
  }

  async start() {
    this.frame = new Frame({ title: `${this.name} (sandboxed)`, handle: (op, a) => this.serve(this.ctx, op, a) });
    hidden().append(this.frame.el);
    await this.frame.ready;
    this.describe = checkDescribe(await this.frame.request('init', { id: this.id, code: this.code }, LOAD_MS),
      this.entry.ui?.reads || []);
    return this;
  }

  dispose() {
    this.frame?.kill('module unloaded');
  }

  async load(c) {
    this.ctx = c;
    const topo = untrack(() => c.topology?.());
    const r = await this.frame.request('load', { state: this.state(c), refs: statusRefs(topo, this.id) }, LOAD_MS);
    this.derived = r?.derived && typeof r.derived === 'object' ? r.derived : {};
    this.#seq++;
    this.acts = {};
    return r?.data ?? null;
  }

  // object actions are asked for when the panel shows an object; they arrive a moment later (acts is reactive)
  actions(obj) {
    const key = `${this.#seq}:${obj?.id}`;
    const got = this.acts[key];
    if (got) return got;
    if (!this.#inflight.has(key) && this.ctx && obj) {
      this.#inflight.add(key);
      const args = { object: clone(this.view(obj)), state: this.state(this.ctx, obj.id) };
      this.frame.request('actions', args)
        .then((list) => this.#wrapActions(list), () => [])
        .then((list) => { this.acts = { ...this.acts, [key]: list }; })
        .finally(() => this.#inflight.delete(key));
    }
    return [];
  }

  #wrapActions(list) {
    const out = [];
    for (const a of Array.isArray(list) ? list : []) {
      if (!a || typeof a !== 'object' || typeof a.label !== 'string') continue;
      const x = { label: clip(a.label, 120), icon: typeof a.icon === 'string' ? a.icon : undefined };
      if (a.url && !a.method) {
        const u = safeUrl(a.url);
        if (u) out.push({ ...x, url: u });
        continue;
      }
      const method = String(a.method || 'POST').toUpperCase();
      try {
        if (!METHODS.includes(method)) continue;
        x.method = method;
        x.path = safePath(this.id, a.path, location.origin);
      } catch { continue; }
      if (a.body !== undefined) x.body = a.body;
      if (a.confirm) x.confirm = typeof a.confirm === 'string' ? clip(a.confirm, 300) : true;
      if (a.doneKey) x.done = (r) => this.frame.send('done', { key: a.doneKey, result: clone(r) });
      out.push(x);
    }
    return out;
  }

  #runnable(list) {
    return (Array.isArray(list) ? list : []).filter((x) => x && typeof x === 'object').map(({ runKey, ...x }) =>
      (runKey ? { ...x, run: () => this.frame.request('run', { key: runKey }).catch(() => null) } : x));
  }

  search() { return this.#runnable(this.derived.search); }

  async lookup(q, c) {
    this.ctx ||= c;
    return this.#runnable(await this.frame.request('lookup', { q: clip(q, 200), state: this.state(c) }));
  }

  // The bridge: one request from a frame of this module, checked before anything happens.
  async serve(c, op, a, part = null) {
    if (!c) throw new Refused('not ready');
    const target = (id) => {
      if (id == null || id === this.id) return c;
      if (!required(this.entry).includes(id)) throw new Refused(`${id} is not in this module's requires`);
      const v = c.via?.(id);
      if (!v) throw new Refused(`${id} is not available`);
      return v;
    };
    switch (op) {
      case 'api': {
        const t = target(a.module);
        const method = String(a.method || '').toUpperCase();
        if (!METHODS.includes(method)) throw new Refused('bad method');
        let path = safePath(t.id, a.path, location.origin);
        const query = safeQuery(a.query);
        if (a.blob !== undefined) {
          if (!(a.blob instanceof Blob)) throw new Refused('upload needs a Blob');
          return t.api.upload(path, a.blob, method);
        }
        if (method === 'GET') return a.text ? t.api.text(path, query) : t.api.get(path, query);
        const q = qs(query);
        if (q) path += (path.includes('?') ? '&' : '?') + q;
        const body = a.body === undefined ? undefined : clone(a.body);
        return { DELETE: () => t.api.del(path), PUT: () => t.api.put(path, body), PATCH: () => t.api.patch(path, body) }[method]?.()
          ?? t.api.post(path, body);
      }
      case 'ask': {
        this.#gesture('an approval request');
        const t = target(a.module);
        const method = String(a.method || '').toUpperCase();
        if (!METHODS.includes(method)) throw new Refused('bad method');
        return clone(await t.ask(method, safePath(t.id, a.path, location.origin), clone(a.body ?? null),
          clip(a.label || `${method} ${a.path}`, 200), clip(a.reason || '', 500)));
      }
      case 'confirm':
        this.#gesture('a question');
        return c.confirm(clip(a.text, 300), { from: this.name, action: clip(a.action, 60) || 'continue' });
      case 'notify': {
        const now = Date.now();
        this.#notes = this.#notes.filter((t) => now - t < 10000);
        if (this.#notes.length >= 5) throw new Refused('too many notifications');
        this.#notes.push(now);
        return c.notify(`${this.name}: ${clip(a.text, 300)}`, a.kind === 'bad' ? 'bad' : 'ok');
      }
      case 'refresh':
        if (Date.now() - this.#refreshed < 2000) return;
        this.#refreshed = Date.now();
        return c.refresh();
      case 'changed':
        return target(a.module).changed();
      case 'open':
        if (typeof a.id === 'string' && a.id.length <= 300) c.open(a.id);
        return;
      case 'close':
        return c.close();
      case 'go':
        if (typeof a.view === 'string' && a.view.length <= 64) c.go(a.view);
        return;
      case 'pref':
        checkPref(a.key, a.value);
        return c.prefs.set(a.key, clone(a.value));
      case 'link': {
        if (!activated()) throw new Refused('a link opens only after a click');
        const u = safeUrl(a.url);
        if (u) window.open(u, '_blank', 'noopener,noreferrer');
        return;
      }
      case 'hash': {
        const h = checkHash(a.hash);
        if (h) location.hash = h;
        return;
      }
      case 'key':
        if (a.key === 'k') window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true }));
        else if (a.key === 'Escape' || a.key === '?') window.dispatchEvent(new KeyboardEvent('keydown', { key: a.key }));
        return;
      case 'save': {
        // a file for the viewer (ctx.save): checked name/type/size, offered by the shell. Right after a click or key in
        // the module (or the shell) it downloads at once; otherwise (a timer, a hook, the hidden runtime frame) the
        // shell asks first, naming the module, the file and its size
        this.#saves();
        const f = checkSave(a);
        if (!activated() && (this.#asks(), !await c.confirm(`Save the file "${f.name}" (${size(f.blob.size)})?`, { from: this.name, action: 'save' }))) {
          throw new Refused('not saved');
        }
        download(f.blob, f.name, f.type);
        return { name: f.name, size: f.blob.size };
      }
      case 'image': {
        // an image from a route of this module (or one in requires), fetched by the shell, handed back as a Blob: the
        // frame shows it from a blob: URL of its own. Paths only (safePath), never a URL of any other origin
        this.#images();
        if (this.#imagesOut >= 16) throw new Refused('too many images at once');
        const t = target(a.module);
        const src = imageSrc(a.path);
        if (!src.path) throw new Refused('bad image path');
        let path = safePath(t.id, src.path, location.origin);
        const q = qs(safeQuery(a.query));
        if (q) path += (path.includes('?') ? '&' : '?') + q;
        this.#imagesOut++;
        try { return await fetchImage(`/api/m/${t.id}${path}`); } finally { this.#imagesOut--; }
      }
      case 'height':
        if (part && Number.isFinite(a.h)) part.onheight(Math.max(0, Math.min(20000, a.h)));
        return;
      default:
        throw new Refused(`unknown request ${clip(op, 40)}`);
    }
  }

  // confirm/ask: right after a user gesture, and a few per 10 s (S3)
  #gesture(what) {
    if (!activated()) throw new Refused(`${what} needs a click first`);
    this.#asks();
  }
}

// The stand-in UI object for a sandboxed registry entry ({id, name, routes, requires, ui, bundle?}).
export async function sandboxUi(entry) {
  let code;
  if (entry.bundle) {
    const r = await fetch(entry.bundle, { credentials: 'same-origin' });
    if (!r.ok) throw new Error(`bundle: HTTP ${r.status}`);
    code = await r.text();
  }
  const host = await new Host(entry, code).start();
  const d = host.describe;
  const has = (h) => d.hooks.includes(h);
  const ui = { id: entry.id, sandboxed: true, dispose: () => host.dispose() };
  if (d.poll) ui.poll = d.poll;
  if (has('load')) ui.load = (c) => host.load(c);
  for (const h of ['objects', 'alerts', 'kpis', 'ticker']) {
    if (has(h)) ui[h] = () => (Array.isArray(host.derived[h]) ? host.derived[h] : []);
  }
  if (has('status')) ui.status = (_d, ref) => host.derived.status?.[JSON.stringify(ref ?? null)] ?? null;
  if (has('search')) ui.search = () => host.search();
  if (has('lookup')) ui.lookup = (q, c) => host.lookup(q, c);
  if (has('actions')) ui.actions = (obj) => host.actions(obj);
  ui.tiles = d.tiles.map((t) => ({ ...t, component: bound(host, 'tile', t.id) }));
  ui.views = d.views.map((v) => ({ ...v, component: bound(host, 'view', v.id) }));
  ui.facets = Object.fromEntries(d.facets.map((f) => [f, bound(host, 'facet', f)]));
  return ui;
}

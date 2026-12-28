// Inside the module sandbox (ui/sandbox.html, an opaque-origin iframe; design: docs/sdk.md#sandbox). This is the only
// code that runs before the module's own: it takes the MessageChannel port the shell hands it, loads the module's UI
// (an installed bundle the shell passes as text, or a bundled module's chunk), and gives it a ctx whose every member
// goes over the port. The shell checks each request (bridge.js); nothing here is trusted by the shell.
import '@fontsource-variable/geist';
import '@fontsource-variable/geist-mono';
import '../app.css';
import { mount } from 'svelte';
import bundled from 'virtual:lab-modules';
import { verdict } from '../lib/routes.js';
import { forget } from '../lib/sdk-core.js';
import { clone, toBlob } from './bridge.js';

const S = $state({ state: { id: '', routes: [], views: [], prefs: {}, objects: [], alerts: [], via: {}, peers: {}, rev: 0, now: Date.now() / 1000 } });
const P = $state({ data: null, object: null });  // a part's props (data, object, a view's extra props)
let ui = null;
let data = null;
let port = null;
let seq = 0;
const pending = new Map();
const dones = new Map();   // action key → its done(); search/lookup key → its run()
const runs = new Map();

function post(msg, transfer) {
  port?.postMessage(msg, transfer || []);
}
function request(op, args = {}) {
  const id = ++seq;
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject });
    post({ t: 'req', id, op, args });
  });
}
const send = (op, args = {}) => post({ t: 'cmd', op, args });

function fail(e) {
  return { message: String(e?.message || e || 'failed').slice(0, 500), status: e?.status ?? null, body: clone(e?.body ?? null) };
}
function asError(err) {
  return Object.assign(new Error(err?.message || 'failed'), { status: err?.status ?? undefined, body: err?.body || {} });
}

// --- ctx.image: images from a module's routes come through the shell as Blobs, shown from blob: URLs of this frame ---
const images = new Map();   // module + path + query → Promise of a blob: URL
let imgRunning = 0;
const imgQueue = [];
function imgSlot(fn) {
  return new Promise((resolve, reject) => {
    const go = () => {
      imgRunning++;
      fn().then(resolve, reject).finally(() => { imgRunning--; imgQueue.shift()?.(); });
    };
    if (imgRunning < 4) go(); else imgQueue.push(go);
  });
}
function image(mid, src, query) {
  if (typeof src === 'string' && (/^data:image\//i.test(src) || /^blob:/i.test(src))) return Promise.resolve(src);
  const key = `${mid} ${src} ${query ? JSON.stringify(query) : ''}`;
  let p = images.get(key);
  if (!p) {
    p = imgSlot(() => request('image', { module: mid, path: src, query })).then((b) => URL.createObjectURL(b));
    images.set(key, p);
    p.catch(() => images.delete(key));
    if (images.size > 300) {
      const [k, old] = images.entries().next().value;
      images.delete(k);
      old.then((u) => setTimeout(() => URL.revokeObjectURL(u), 30000), () => {});
    }
  }
  return p;
}

// --- ctx: the module SDK's view of the shell, built from the shell's snapshot (bridge.js snapshot) --------------------
const ctxs = new Map();
function makeCtx(mid) {
  if (ctxs.has(mid)) return ctxs.get(mid);
  const own = () => mid === S.state.id;
  const st = () => (own() ? S.state : S.state.via?.[mid] || {});
  const call = (method, path, extra = {}) => request('api', { module: mid, method, path, ...extra });
  let objMap = null, objSrc = null;
  const objects = () => {
    if (objSrc !== S.state.objects) { objSrc = S.state.objects; objMap = new Map((objSrc || []).map((o) => [o.id, o])); }
    return objMap;
  };
  const ctx = {
    id: mid,
    get role() { return S.state.role; },
    get settings() { return st().settings || {}; },
    get me() { return S.state.me; },
    get now() { return S.state.now; },
    get rev() { return st().rev || 0; },
    sandboxed: true,
    api: {
      get: (path, query) => call('GET', path, { query }),
      text: (path, query) => call('GET', path, { query, text: true }),
      post: (path, body = {}) => call('POST', path, { body }),
      put: (path, body = {}) => call('PUT', path, { body }),
      patch: (path, body = {}) => call('PATCH', path, { body }),
      del: (path) => call('DELETE', path),
      upload: (path, blob, method = 'PUT') => call(method, path, { blob }),
    },
    can: (method, path) => verdict({ routes: st().routes || [] }, method, path),
    ask: (method, path, body, label, reason) => request('ask', { module: mid, method, path, body, label, reason }),
    confirm: (text, opts) => request('confirm', { text: String(text), action: String(opts?.action ?? '') }),
    save: (body, filename, type) => request('save', { blob: toBlob(body, type), name: String(filename ?? ''), type: type ?? '' }),
    image: (src, query) => image(mid, src, query),
    notify: (text, kind) => send('notify', { text: String(text), kind }),
    refresh: () => send('refresh'),
    changed: () => { forget(`${mid}:*`); send('changed', { module: mid }); },
    data: () => (own() ? data : S.state.peers?.[mid] ?? null),
    open: (id) => send('open', { id: String(id) }),
    close: () => send('close'),
    go: (view) => send('go', { view: String(view) }),
    canGo: (view) => (S.state.views || []).includes(view),
    selected: () => S.state.selected ?? null,
    object: (id) => objects().get(id) ?? null,
    objects,
    alerts: () => S.state.alerts || [],
    topology: () => S.state.topology || { zones: [], nodes: [], links: [] },
    prefs: {
      get: (key, dflt) => S.state.prefs?.[key] ?? dflt,
      set: (key, value) => { S.state.prefs = { ...S.state.prefs, [key]: value }; send('pref', { key, value }); },
    },
    peer: (id) => S.state.peers?.[id] ?? null,
    via: (id) => (S.state.via?.[id] ? makeCtx(id) : null),
  };
  ctxs.set(mid, ctx);
  return ctx;
}

// --- the module's UI ---------------------------------------------------------------------------------------------------
async function loadModule(id, code) {
  let mod;
  if (typeof code === 'string') {
    const url = URL.createObjectURL(new Blob([code], { type: 'text/javascript' }));
    try { mod = await import(/* @vite-ignore */ url); } finally { URL.revokeObjectURL(url); }
  } else if (bundled[id]) {
    mod = await bundled[id]();
  } else throw new Error(`no UI for ${id}`);
  const m = mod?.default;
  if (!m || m.id !== id) throw new Error(`its UI says it is ${m?.id ?? 'nothing'}`);
  return m;
}

function describe(m) {
  return {
    hooks: ['load', 'objects', 'alerts', 'kpis', 'ticker', 'status', 'actions', 'search', 'lookup'].filter((h) => typeof m[h] === 'function'),
    poll: m.poll,
    tiles: (m.tiles || []).map(({ id, label, w, h, min }) => ({ id, label, w, h, min })),
    views: (m.views || []).map(({ id, label, icon, min }) => ({ id, label, icon, min })),
    facets: Object.keys(m.facets || {}),
  };
}

const list = (f) => { try { return f() || []; } catch (e) { console.error(S.state.id, e); return []; } };
// entries with functions (search run(), action done()) keep them here; the shell gets a key to call back with
function keyed(items, fn, store) {
  return items.map((x) => {
    if (typeof x?.[fn] !== 'function') return x;
    const key = `${fn}:${++seq}`;
    store.set(key, x[fn]);
    if (store.size > 500) store.delete(store.keys().next().value);
    return { ...x, [fn]: undefined, [`${fn}Key`]: key };
  });
}

function derive(refs) {
  const ctx = makeCtx(S.state.id);
  const out = {};
  for (const h of ['objects', 'alerts', 'kpis', 'ticker']) if (typeof ui[h] === 'function') out[h] = list(() => ui[h](data, ctx));
  if (typeof ui.search === 'function') out.search = keyed(list(() => ui.search(data, ctx)), 'run', runs);
  if (typeof ui.status === 'function') {
    out.status = {};
    for (const r of refs || []) { try { out.status[JSON.stringify(r ?? null)] = ui.status(data, r) ?? null; } catch { /* none */ } }
  }
  return out;
}

function mountPart(part, name) {
  const c = part === 'facet' ? ui.facets?.[name]
    : (part === 'tile' ? ui.tiles : ui.views)?.find((x) => x.id === name)?.component;
  if (!c) throw new Error(`no ${part} ${name}`);
  P.ctx = makeCtx(S.state.id);
  mount(c, { target: document.getElementById('part'), props: P });
  // the shell sizes the frame to its content
  let last = -1;
  const el = document.getElementById('part');
  new ResizeObserver(() => {
    const h = Math.ceil(el.getBoundingClientRect().height);
    if (h !== last) { last = h; send('height', { h }); }
  }).observe(el);
}

function theme(t) {
  if (t === 'light' || t === 'dark') document.documentElement.dataset.theme = t;
  else delete document.documentElement.dataset.theme;
}

const ops = {
  async init(a) {
    S.state = { ...S.state, ...(a.state || {}), id: a.id };
    theme(S.state.theme);
    ui = await loadModule(a.id, a.code);
    if (a.part) {
      Object.assign(P, a.props || {});
      mountPart(a.part, a.name);
    }
    return describe(ui);
  },
  state(a) { S.state = a; theme(a.theme); },
  props(a) { for (const [k, v] of Object.entries(a || {})) if (k !== 'ctx') P[k] = v; },
  async load(a) {
    S.state = a.state;
    data = typeof ui.load === 'function' ? await ui.load(makeCtx(S.state.id)) : null;
    return { data, derived: derive(a.refs) };
  },
  actions(a) {
    if (a.state) S.state = a.state;
    if (typeof ui.actions !== 'function') return [];
    return keyed(list(() => ui.actions(a.object, data, makeCtx(S.state.id))), 'done', dones);
  },
  done(a) { dones.get(a.key)?.(a.result, makeCtx(S.state.id)); },
  run(a) { return runs.get(a.key)?.(); },
  async lookup(a) {
    if (a.state) S.state = a.state;
    return keyed(await ui.lookup(String(a.q || ''), makeCtx(S.state.id)) || [], 'run', runs);
  },
};

async function onMessage(e) {
  const m = e.data || {};
  if (m.t === 'reply') {
    const p = pending.get(m.id);
    if (!p) return;
    pending.delete(m.id);
    if (m.ok) p.resolve(m.value); else p.reject(asError(m.error));
    return;
  }
  const fn = ops[m.op];
  try {
    if (!fn) throw new Error(`unknown op ${m.op}`);
    const v = await fn(m.args || {});
    if (m.t === 'req') post({ t: 'reply', id: m.id, ok: true, value: clone(v) });
  } catch (err) {
    if (m.t === 'req') post({ t: 'reply', id: m.id, ok: false, error: fail(err) });
    else console.error('sandbox', m.op, err);
  }
}

// one port, from the parent only, once: everything else (another window, a second hand-over) is ignored
window.addEventListener('message', (e) => {
  if (port || e.source !== window.parent || e.data?.t !== 'lab-sandbox-port' || !e.ports?.[0]) return;
  port = e.ports[0];
  port.onmessage = onMessage;
});
window.parent.postMessage({ t: 'lab-sandbox-hello' }, '*');

// links: no popups and no navigation from in here; the shell opens http(s) links (safeUrl) and lab routes (#/…)
document.addEventListener('click', (e) => {
  const a = e.target?.closest?.('a[href]');
  if (!a) return;
  const href = a.getAttribute('href') || '';
  e.preventDefault();
  if (href.startsWith('#/')) send('hash', { hash: href });
  else if (/^https?:\/\//i.test(href)) send('link', { url: href });
}, true);
// the shell's own keys (Ctrl-K palette, ? help, Escape) work while the focus is in a module's frame
document.addEventListener('keydown', (e) => {
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(e.target?.tagName);
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); send('key', { key: 'k' }); }
  else if ((e.key === 'Escape' || e.key === '?') && !typing) send('key', { key: e.key });
});

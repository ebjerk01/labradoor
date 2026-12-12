// The module sandbox's pure half (no runes, no DOM): what the shell checks on every message from a sandboxed module and
// what it hands it. Node tests import this file (tests/sandbox.test.mjs). The design: docs/sdk.md#sandbox.
//
// A sandboxed module runs in <iframe sandbox="allow-scripts" src="/sandbox.html">: an opaque origin with no cookie,
// no storage and no way into the shell's DOM, and a CSP (gateway: SANDBOX_CSP) with connect-src 'none'. Everything it
// needs comes over one MessageChannel port, and every request on it is checked here against the module's manifest
// (its own routes, the modules in `requires`, the shell-wide reads in `ui.reads`) before the shell acts on it.

// The shell's ctx carries this (lab.svelte.js), for the sandbox host only: the registry entry, the view ids, the
// module's prefs and the theme. Never handed to a sandboxed module (it only ever sees a ctx the frame builds).
export const HOST = Symbol.for('labradoor.sandbox.host');
// The shell's merged objects carry this (lab.svelte.js #buildObjects): module id → the fields that module itself emitted
// for the object. A symbol key, so it never crosses the bridge (clone() is JSON) and no module sees another's part.
export const CONTRIB = Symbol.for('labradoor.sandbox.contrib');
// what every module may know about an object the shell lists for it or hands it (an id it emitted, the facet's object)
const IDENTITY = ['id', 'name', 'kind', 'type', 'types', 'parent'];

export const METHODS = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE'];
export const READS = ['objects', 'alerts', 'topology'];
export const HOOKS = ['load', 'objects', 'alerts', 'kpis', 'ticker', 'status', 'actions', 'search', 'lookup'];
const KEY_RE = /^[A-Za-z0-9._-]{1,64}$/;
const ID_RE = /^[a-z][a-z0-9-]{1,30}$/;

export class Refused extends Error {
  constructor(why) { super(why); this.status = 403; this.body = { error: why }; }
}

// plain data only: what crosses the bridge is JSON (functions, proxies, Maps of the shell never do)
export function clone(x) {
  if (x === undefined) return null;
  return JSON.parse(JSON.stringify(x, (_k, v) => (v instanceof Map ? [...v.values()] : v)));
}

export const clip = (s, n) => {
  s = String(s ?? '');
  return s.length > n ? s.slice(0, n - 1) + '…' : s;
};

// A path a module asked for, made safe to append to /api/m/<id>: it must stay under that prefix after the browser's
// own URL parsing ("..", "%2e%2e", backslashes and "//host" would otherwise let fetch() normalise it into any gateway
// endpoint with the viewer's cookie). → the path relative to /api/m/<id> (with its ?query), or a Refused error.
export function safePath(mid, path, origin = 'http://lab.invalid') {
  if (!ID_RE.test(mid)) throw new Refused('bad module');
  if (typeof path !== 'string' || !path.startsWith('/') || path.length > 4096 || /[\0-\x1f\x7f#\\]/.test(path)) {
    throw new Refused('bad path');
  }
  const base = `/api/m/${mid}`;
  let u;
  try { u = new URL(base + path, origin); } catch { throw new Refused('bad path'); }
  if (u.origin !== new URL(origin).origin || !(u.pathname === base || u.pathname.startsWith(base + '/'))) {
    throw new Refused('path leaves the module');
  }
  const segs = path.split('?')[0].split('/').slice(1);
  if (segs.some((s) => /^(?:\.|%2e){1,2}$/i.test(s))) throw new Refused('dot segments in path');
  if (segs.slice(0, -1).some((s) => s === '')) throw new Refused('empty segment in path');   // the gateway refuses them too
  return u.pathname.slice(base.length) + u.search;
}

// a query the module passes next to the path: an object of plain values (or arrays of them), or a string
export function safeQuery(q) {
  if (q == null) return undefined;
  if (typeof q === 'string') return q.length <= 4096 ? q : (() => { throw new Refused('query too long'); })();
  if (typeof q !== 'object' || Array.isArray(q)) throw new Refused('bad query');
  const ok = (v) => v == null || ['string', 'number', 'boolean'].includes(typeof v);
  for (const v of Object.values(q)) if (!(ok(v) || (Array.isArray(v) && v.every(ok)))) throw new Refused('bad query');
  return q;
}

// The modules a sandboxed module may act through (ctx.via) or read (ctx.peer): its manifest's `requires`, never "*"
// (a delegating module reads everything as the user: that is not something a sandboxed UI gets).
export function required(entry) {
  return (entry?.requires || []).map((r) => (typeof r === 'string' ? r : r.id)).filter((id) => id && id !== '*');
}

// An object as a sandboxed module may see it. With ui.reads "objects": the merged object, every module's fields. Without:
// its identity (id, name, kind, type, types, parent) and the fields this module emitted itself, never what other
// modules merged into it: a module that emits an object with a guessed id (or opens one, or has a facet for its type)
// must not get the other modules' fields (addresses, notes, status …) that way (review 2026-12-10, S1).
export function objectView(o, mid, reads) {
  if (!o || typeof o !== 'object') return null;
  if (reads?.has?.('objects')) return o;
  const out = {};
  for (const k of IDENTITY) if (o[k] !== undefined) out[k] = o[k];
  const own = o[CONTRIB]?.[mid];
  if (own && typeof own === 'object') for (const [k, v] of Object.entries(own)) if (!(k in out) && k !== 'sources') out[k] = v;
  return out;
}

// What a sandboxed module's ctx is built from, inside its frame: plain data, refreshed by the shell. Shell-wide data
// (every object, alert, the topology) only when the manifest lists it in ui.reads; otherwise the objects it emitted
// itself (objectView: its own fields only) and its own alerts. `shown` = an object the shell itself handed it (the
// facet's object): its identity only, unless the module emitted it too.
export function snapshot(c, host, shown = null) {
  const entry = host.entry || {};
  const mid = entry.id;
  const reads = new Set(entry.ui?.reads || []);
  const objs = [...(c.objects?.() || new Map()).values()];
  const mine = (o) => (o.sources || []).includes(mid) || (shown && o.id === shown);
  const objects = reads.has('objects') ? objs : objs.filter(mine).map((o) => objectView(o, mid, reads));
  const sel = c.selected?.();
  const via = {};
  const peers = {};
  for (const id of required(entry)) {
    const v = c.via?.(id);
    if (v) via[id] = { routes: v[HOST]?.entry?.routes || [], settings: v.settings || {}, rev: v.rev || 0, name: v[HOST]?.entry?.name || id };
    const p = c.peer?.(id);
    if (p != null) peers[id] = p;
  }
  return clone({
    id: mid, name: entry.name || mid, role: c.role, settings: c.settings || {}, me: c.me, now: c.now, rev: c.rev || 0,
    routes: entry.routes || [], views: host.views || [], prefs: host.prefs || {}, theme: host.theme || 'auto',
    selected: sel && (reads.has('objects') || objects.some((o) => o.id === sel)) ? sel : null,
    objects,
    alerts: (c.alerts?.() || []).filter((a) => reads.has('alerts') || a.module === mid),
    topology: reads.has('topology') ? c.topology?.() || {} : { zones: [], nodes: [], links: [] },
    via, peers,
  });
}

// the map's status references that point at this module ({module, ref}), for its status() hook
export function statusRefs(topology, mid) {
  const out = [];
  for (const n of topology?.nodes || []) {
    for (const r of n.status ? (Array.isArray(n.status) ? n.status : [n.status]) : []) if (r?.module === mid) out.push(r.ref);
  }
  return out;
}

// --- checks for the commands a frame sends (host.svelte.js applies them) -----------------------------------------------
export function checkPref(key, value) {
  if (typeof key !== 'string' || !KEY_RE.test(key)) throw new Refused('bad pref key');
  if (JSON.stringify(value ?? null).length > 64 * 1024) throw new Refused('pref too large');
}

export function checkHash(h) {
  return typeof h === 'string' && /^#\/[a-z][a-z0-9-]{0,30}(\/[^#\s]{0,300})?$/.test(h) ? h : null;
}

// --- files: ctx.save (a file the module hands the viewer) and ctx.image (an image from a module's route) --------------
export const SAVE_MAX = 25 * 1024 * 1024;
export const IMAGE_MAX = 10 * 1024 * 1024;
// types a saved file keeps; anything else is saved as application/octet-stream (the shell makes the blob: URL, in the
// shell's origin, so a module must never get it to hold text/html, SVG, XML or script)
const SAVE_TYPES = new Set(['text/plain', 'text/csv', 'text/tab-separated-values', 'text/markdown', 'text/calendar',
  'text/vcard', 'application/json', 'application/x-ndjson', 'application/yaml', 'application/pdf', 'application/zip',
  'application/gzip', 'application/x-tar', 'application/octet-stream', 'image/png', 'image/jpeg', 'image/gif',
  'image/webp', 'image/avif']);
// file names a module may not hand out: programs, scripts, shortcuts, disk images and pages a click would run or render
const BLOCKED_EXT = new Set(['exe', 'com', 'scr', 'pif', 'cpl', 'msi', 'msp', 'msix', 'appx', 'appxbundle', 'dll', 'sys',
  'bat', 'cmd', 'ps1', 'psm1', 'vbs', 'vbe', 'js', 'mjs', 'cjs', 'jse', 'wsf', 'wsh', 'hta', 'jar', 'lnk', 'url', 'scf',
  'reg', 'inf', 'gadget', 'application', 'chm', 'iso', 'img', 'vhd', 'vhdx', 'sh', 'bash', 'zsh', 'csh', 'command',
  'tool', 'app', 'pkg', 'dmg', 'desktop', 'deb', 'rpm', 'appimage', 'run', 'bin', 'elf', 'html', 'htm', 'xhtml',
  'shtml', 'mht', 'mhtml', 'svg', 'svgz', 'xml', 'xsl', 'xslt', 'webloc', 'website', 'library-ms', 'settingcontent-ms']);
// what an image route may answer with (shown with <img> inside the module's frame only: SVG can't run script there)
const IMAGE_TYPES = new Set(['image/png', 'image/jpeg', 'image/gif', 'image/webp', 'image/avif', 'image/bmp',
  'image/x-icon', 'image/vnd.microsoft.icon', 'image/svg+xml']);
const WIN_RESERVED = /^(con|prn|aux|nul|com[0-9]|lpt[0-9])$/i;

// A file name a module asked for, made safe to offer: no folders, no control, bidi or reserved characters, no leading
// dots, at most 120 characters (the extension kept), no Windows device names. A name whose (last) extension is an
// executable or active one ("report.pdf.exe", "page.html") is refused; earlier dots are just part of the name (a zone
// export "shop.app.csv" is a CSV).
export function safeFilename(name) {
  let s = typeof name === 'string' ? name.normalize('NFC') : '';
  s = s.split(/[/\\]/).pop();                                       // a path: its last part
  s = s.replace(/[\0-\x1f\x7f-\x9f<>:"|?*​-‏‪-‮⁦-⁩﻿]/g, '_');
  s = s.replace(/\s+/g, ' ').replace(/^[\s.]+/, '').replace(/[\s.]+$/, '');
  if (!s) s = 'download';
  const last = s.includes('.') ? s.slice(s.lastIndexOf('.') + 1).trim().toLowerCase() : '';
  if (BLOCKED_EXT.has(last)) throw new Refused(`files of type .${last} can't be saved from a module`);
  const dot = s.lastIndexOf('.');
  let stem = dot > 0 ? s.slice(0, dot) : s;
  let ext = dot > 0 ? s.slice(dot + 1).toLowerCase() : '';
  if (ext.length > 16 || !/^[a-z0-9][a-z0-9-]*$/.test(ext)) { stem = s; ext = ''; }
  if (WIN_RESERVED.test(stem.split('.')[0])) stem = `_${stem}`;
  stem = stem.slice(0, 120 - (ext ? ext.length + 1 : 0)).replace(/[\s.]+$/, '') || 'download';
  return ext ? `${stem}.${ext}` : stem;
}

export function saveType(mime) {
  const t = typeof mime === 'string' ? mime.split(';')[0].trim().toLowerCase() : '';
  return SAVE_TYPES.has(t) ? t : 'application/octet-stream';
}

// A save request from a frame: {blob, name, type} → {blob, name, type} the shell may offer, or Refused
export function checkSave(a) {
  const blob = a?.blob;
  if (typeof Blob === 'undefined' || !(blob instanceof Blob)) throw new Refused('save needs a Blob');
  if (blob.size > SAVE_MAX) throw new Refused(`file too large (over ${SAVE_MAX / 1048576} MB)`);
  return { blob, name: safeFilename(a.name), type: saveType(a.type || blob.type) };
}

// the Content-Type an image route answered with → the image type the frame gets, or Refused
export function imageType(ctype) {
  const t = typeof ctype === 'string' ? ctype.split(';')[0].trim().toLowerCase() : '';
  if (!IMAGE_TYPES.has(t)) throw new Refused(`not an image (${clip(t || 'no type', 60)})`);
  return t;
}

// What ctx.image(src) takes: a data:image URL or a blob: URL (used as is, no request), or a path of the module's
// backend ("/…", fetched by the shell through the gateway, checked by safePath). Never an http(s) URL: the shell
// fetches with the viewer's session, so it only ever fetches a module's own routes. → {inline: src} | {path}, or Refused
export function imageSrc(src) {
  if (typeof src !== 'string' || src.length > 2 * 1024 * 1024) throw new Refused('bad image');
  if (/^data:image\/(png|jpeg|gif|webp|avif|bmp|x-icon|svg\+xml)[;,]/i.test(src) || /^blob:/i.test(src)) return { inline: src };
  if (src.startsWith('/') && !src.startsWith('//')) return { path: src };
  throw new Refused("images come from the module's own routes, or data:/blob: URLs");
}

// n events per ms window (one per module host and kind): hit() throws Refused once over
export function limiter(n, ms, what = 'requests', now = () => Date.now()) {
  let times = [];
  return () => {
    const t = now();
    times = times.filter((x) => t - x < ms);
    if (times.length >= n) throw new Refused(`too many ${what}`);
    times.push(t);
  };
}

// what ctx.save(data, …) takes, as a Blob: a Blob as is, bytes, text, or anything else as JSON
export function toBlob(data, type) {
  if (typeof Blob !== 'undefined' && data instanceof Blob) return data;
  if (data instanceof ArrayBuffer || ArrayBuffer.isView(data)) return new Blob([data], { type: type || 'application/octet-stream' });
  if (typeof data === 'string') return new Blob([data], { type: type || 'text/plain' });
  return new Blob([JSON.stringify(data ?? null, null, 2)], { type: type || 'application/json' });
}

export const size = (n) => (n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);

// the hooks a sandboxed module's describe() message may claim, and the parts it may show. A facet for every object
// ('*') only with ui.reads "objects" (`reads`): it would be handed each object the viewer opens
export function checkDescribe(d, reads = []) {
  const str = (v, n = 80) => (typeof v === 'string' ? clip(v, n) : '');
  const min = (v) => (v === 'admin' || v === 'owner' ? v : undefined);
  const num = (v, lo, hi, dflt) => (Number.isFinite(v) ? Math.min(hi, Math.max(lo, v)) : dflt);
  const id = (v) => (typeof v === 'string' && /^[a-z0-9][a-z0-9_.-]{0,60}$/i.test(v) ? v : null);
  return {
    hooks: (Array.isArray(d?.hooks) ? d.hooks : []).filter((h) => HOOKS.includes(h)),
    poll: d?.poll == null ? undefined : num(Number(d.poll), 5, 3600, undefined),
    tiles: (Array.isArray(d?.tiles) ? d.tiles : []).filter((t) => id(t?.id)).slice(0, 50)
      .map((t) => ({ id: t.id, label: str(t.label), w: num(t.w, 1, 12, 1), h: num(t.h, 1, 12, 1), min: min(t.min) })),
    views: (Array.isArray(d?.views) ? d.views : []).filter((v) => id(v?.id)).slice(0, 50)
      .map((v) => ({ id: v.id, label: str(v.label), icon: str(v.icon, 30), min: min(v.min) })),
    facets: (Array.isArray(d?.facets) ? d.facets : []).filter((f) => (f === '*' ? reads.includes('objects') : id(f))).slice(0, 50),
  };
}

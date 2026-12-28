// Headless-Chromium check of ctx.save / ctx.image (docs/sdk.md#files) in a demo gateway: the DNS zone export (a
// download, asked about without a click), seerr's posters (images through the shell), and requests no SDK call would
// send (a stand-in for hostile module code holding the frame's bridge port). Needs a browser, so it is not one of the
// *.test.mjs suites. Run from the repo root after `npm run build`:
//
//   (cd gateway && LAB_STATIC=../ui/dist LAB_MODULES=../modules LAB_SANDBOX_ALL=1 python3 -m lab --demo --port 8399) &
//   npm i --no-save playwright-core && CHROMIUM=/usr/bin/chromium node tests/e2e/sandbox_files.e2e.mjs http://localhost:8399
//
// Without LAB_SANDBOX_ALL (modules in the page), pass --in-page: the same SDK calls, the page's own behaviour.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { chromium } from 'playwright-core';

const BASE = process.argv.find((a) => /^https?:/.test(a)) || 'http://localhost:8399';
const IN_PAGE = process.argv.includes('--in-page');
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM || '/usr/bin/chromium', args: ['--no-sandbox'] });
const bctx = await browser.newContext({ acceptDownloads: true, viewport: { width: 1400, height: 900 } });

// In each sandbox frame, before its own code: keep the bridge port the shell hands over (the frame's code gets the
// same port) and expose a raw request function. Replies to these ids are ignored by the frame's own code.
await bctx.addInitScript(() => {
  if (location.pathname !== '/sandbox.html') return;
  addEventListener('message', (e) => {
    if (e.data?.t !== 'lab-sandbox-port' || !e.ports?.[0] || globalThis.__labReq) return;
    const port = e.ports[0];
    const waiting = new Map();
    port.addEventListener('message', (ev) => {
      const w = ev.data?.t === 'reply' && waiting.get(ev.data.id);
      if (w) { waiting.delete(ev.data.id); w(ev.data); }
    });
    let id = 1e9;
    globalThis.__labReq = (op, args) => new Promise((resolve) => {
      const i = ++id;
      waiting.set(i, resolve);
      port.postMessage({ t: 'req', id: i, op, args });
    });
  });
});

const page = await bctx.newPage();
const errors = [];
const dialogs = [];
const downloads = [];
let answer = false;   // what the shell's question (shell/Confirm.svelte) gets
page.on('pageerror', (e) => errors.push(e.message));
page.on('dialog', (d) => { errors.push(`a browser dialog: ${d.message()}`); d.dismiss(); });
await page.exposeFunction('__asked', (text) => { dialogs.push(text); return answer; });
await page.addInitScript(() => {
  if (location.pathname === '/sandbox.html') return;
  let seen = null;
  setInterval(async () => {
    const d = document.querySelector('.dlg');
    if (!d || d === seen) return;
    seen = d;
    const yes = await globalThis.__asked(d.innerText);
    d.querySelector(yes ? '.yes' : '[data-first]').click();
  }, 100);
});
page.on('download', (d) => downloads.push(d));
const sleep = (ms) => page.waitForTimeout(ms);
async function until(fn, ms, what) {
  const end = Date.now() + ms;
  while (Date.now() < end) { if (await fn()) return; await sleep(200); }
  throw new Error(`timed out: ${what}`);
}
// the frame (a sandboxed part, or the page itself with --in-page) that shows `sel`
async function where(sel, ms = 30000) {
  let found = null;
  await until(async () => {
    for (const f of IN_PAGE ? [page.mainFrame()] : page.frames().filter((x) => x.url().endsWith('/sandbox.html'))) {
      try { if (await f.locator(sel).count()) { found = f; return true; } } catch { /* frame gone */ }
    }
    return false;
  }, ms, `a frame with ${sel}`);
  return found;
}
// a raw bridge request from inside frame f; {__blob: {text, type, repeat}} in args becomes a Blob there
const raw = (f, op, args = {}) => f.evaluate(async ([op, args]) => {
  if (args.__blob) { args.blob = new Blob([args.__blob.text.repeat(args.__blob.repeat || 1)], { type: args.__blob.type }); delete args.__blob; }
  const m = await globalThis.__labReq(op, args);
  const v = m.value;
  return { ok: m.ok, err: m.error?.message, v: typeof Blob !== 'undefined' && v instanceof Blob ? { blob: true, type: v.type, size: v.size } : v };
}, [op, args]);
const text = async (d) => readFileSync(await d.path(), 'utf8');
let n = 0;
const ok = (what) => { n++; console.log(`ok ${n} - ${what}`); };

// --- ctx.save: the DNS zone export --------------------------------------------------------------------------------
await page.goto(`${BASE}/#/resolver`);
const dns = await where('tr.row button.lnk');
const zone = (await dns.locator('tr.row button.lnk').first().innerText()).trim();
await dns.locator('tr.row button.lnk').first().click();
await dns.locator('button.export:not([disabled])').waitFor({ timeout: 15000 });
let [dl] = await Promise.all([page.waitForEvent('download', { timeout: 10000 }), dns.locator('button.export').click()]);
assert.equal(dl.suggestedFilename(), `${zone}.csv`);
assert.match(await text(dl), /^name,type,ttl,value,disabled\r\n/);
assert.equal(dialogs.length, 0, 'a click in the module saves without asking');
ok(`a click saves ${zone}.csv at once`);

if (!IN_PAGE) {
  // no fresh click (a timer, after the last activation lapsed): the shell asks, naming the module, file and size
  await sleep(5500);
  const before = downloads.length;
  answer = false;
  await dns.evaluate(() => setTimeout(() => document.querySelector('button.export').click(), 5500));
  await until(() => dialogs.length === 1, 15000, 'the save question');
  assert.match(dialogs[0], /Save the file "[^"]+\.csv" \(\d+ KB\)\?/);
  await sleep(1500);
  assert.equal(downloads.length, before, 'a "no" saves nothing');
  ok('without a click the shell asks first; "no" saves nothing');
  answer = true;
  await dns.evaluate(() => setTimeout(() => document.querySelector('button.export').click(), 5500));
  await until(() => downloads.length === before + 1, 15000, 'the download after "yes"');
  assert.equal(dialogs.length, 2);
  ok('"yes" saves it');

  // what the bridge refuses (requests no SDK call would make)
  const refused = async (op, args, re, what) => {
    const r = await raw(dns, op, args);
    assert.equal(r.ok, false, `${what}: ${JSON.stringify(r)}`);
    assert.match(r.err, re, what);
    ok(`refused: ${what} (${r.err})`);
  };
  await refused('image', { path: 'https://example.com/x.png' }, /own routes/, 'an image from another origin');
  await refused('image', { path: '//example.com/x.png' }, /own routes/, 'a protocol-relative image URL');
  await refused('image', { path: '/../../registry' }, /leaves the module|dot segments/, 'an image path leaving the module');
  await refused('image', { path: '/%2e%2e/%2e%2e/registry' }, /leaves the module|dot segments/, 'an encoded dot-dot image path');
  await refused('image', { module: 'proxmox', path: '/cluster/resources' }, /requires/, "another module's image (not in requires)");
  await refused('image', { path: '/api/zones/records/get', query: { domain: zone, zone, listZone: 'true' } }, /not an image/, 'a JSON route as an image');
  await refused('image', { path: '/api/not/a/route.png' }, /./, 'an image path that is no manifest route');
  await sleep(10500);   // the save limit's window: the saves above are out of it
  await refused('save', { __blob: { text: 'x' }, name: 'setup.exe' }, /can't be saved/, 'saving setup.exe');
  await refused('save', { __blob: { text: 'x' }, name: 'notes.pdf.exe' }, /can't be saved/, 'saving notes.pdf.exe');
  await refused('save', { __blob: { text: 'x'.repeat(1024 * 1024), repeat: 26 }, name: 'big.bin' }, /too large/, 'a 26 MB file');
  await refused('save', { __blob: { text: 'x' }, name: 'a.txt' }, /too many files saved/, 'a 4th file within 10 s');
  await refused('save', { blob: 'just text', name: 'a.txt' }, /too many|Blob/, 'a save without a Blob');
  assert.equal(dialogs.length, 2, 'refused saves never reach a question');

  // a name made safe, a type made inert (after the limit's window)
  await sleep(10500);
  const r = await raw(dns, 'save', { __blob: { text: '<script>alert(1)</script>', type: 'text/html' }, name: '../../.hidden‮txt.html.csv' });
  assert.equal(r.ok, true, JSON.stringify(r));
  assert.equal(r.v.name, 'hidden_txt.html.csv');
  await until(() => downloads.length === before + 2, 15000, 'the sanitised download');
  assert.equal(downloads.at(-1).suggestedFilename(), 'hidden_txt.html.csv');
  ok('a hostile name is cut down to hidden_txt.html.csv, saved as an inert type');
}

// --- ctx.image: seerr's posters -----------------------------------------------------------------------------------
await page.goto(`${BASE}/#/seerr-discover`);
const poster = IN_PAGE ? 'img[src^="/api/m/seerr/api/img/"]' : 'img[src^="blob:"]';
const sr = await where(poster);
const w = await sr.locator(poster).first().evaluate((img) => (img.complete && img.naturalWidth ? img.naturalWidth
  : new Promise((res) => { img.onload = () => res(img.naturalWidth); img.onerror = () => res(-1); })));
assert.equal(w, 40);
ok(`posters load through ctx.image (${IN_PAGE ? 'the route URL' : 'blob: URLs of the frame'})`);
if (!IN_PAGE) {
  const r = await raw(sr, 'image', { path: '/api/img/w185/demo-poster-2.png' });
  assert.deepEqual([r.ok, r.v?.blob, r.v?.type], [true, true, 'image/png'], JSON.stringify(r));
  ok(`an own image route comes back as a typed Blob (${r.v.size} bytes)`);
  // the frame still can't fetch anything itself (connect-src 'none'), cookie or not
  const direct = await sr.evaluate(async () => { try { await fetch('/api/m/seerr/api/img/w185/demo-poster-1.png'); return 'fetched'; } catch (e) { return e.name; } });
  assert.equal(direct, 'TypeError');
  ok('the frame itself still cannot fetch');
}

assert.deepEqual(errors, [], 'no page errors');
ok('no page errors');
await browser.close();
console.log(`sandbox files e2e${IN_PAGE ? ' (in page)' : ''}: ${n} checks ok`);

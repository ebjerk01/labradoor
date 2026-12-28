// Headless-Chromium checks of the shell in a demo gateway: navigation (Back, links, panels), clicks, status colours,
// contrast and the phone layout. Needs a browser, so it is not one of the *.test.mjs suites (deploy/build-tree.sh).
//
//   npm run build && node tests/e2e/shell.e2e.mjs [only-this-check …]      CHROMIUM=/path/to/chromium
import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { browser, demo } from './cdp.mjs';

const only = process.argv.slice(2);
const checks = [];
const check = (name, fn, opts = {}) => checks.push({ name, fn, ...opts });

const hash = (p) => p.ev(() => location.hash);
const panel = (p) => p.ev(() => document.querySelector('aside.panel h2')?.innerText || null);
const hasPanel = (p, name) => p.until(`panel ${name}`, (n) => document.querySelector('aside.panel h2')?.innerText === n, name);
const noPanel = (p) => p.until('no panel', () => !document.querySelector('aside.panel h2'));
const atHash = (p, h) => p.until(`hash ${h}`, (x) => location.hash === x, h);
const back = (p) => p.ev(() => history.back());
// loaded: the rail is there and the first refresh is done
const open = async (p, url, h = '') => {
  await p.goto(`${url}/${h}`);
  await p.until('the shell', () => document.querySelector('nav.rail [data-nav]') && / · \d+\w$/.test(document.querySelector('.live')?.title || '')
    && !document.querySelector('.live .spin'));
};

check('back: view → view → object → back out again', async (p, url) => {
  await open(p, url, '#/overview');
  await p.click('nav.rail [data-nav]', 'Map');
  await atHash(p, '#/map');
  await p.click('nav.rail [data-nav]', 'Log');
  await atHash(p, '#/log');
  await back(p); await atHash(p, '#/map');
  await back(p); await atHash(p, '#/overview');
  await p.click('.kid .nm2', 'proxy');
  await hasPanel(p, 'proxy');
  await back(p); await atHash(p, '#/overview'); await noPanel(p);
  await p.ev(() => history.forward()); await hasPanel(p, 'proxy');
});

check('back: closing a panel adds no dead step', async (p, url) => {
  await open(p, url, '#/overview');
  await p.click('nav.rail [data-nav]', 'Map');
  await atHash(p, '#/map');
  await p.click('nav.rail [data-nav]', 'Overview');
  await atHash(p, '#/overview');
  await p.click('.kid .nm2', 'proxy');
  await hasPanel(p, 'proxy');
  await p.click('aside.panel .x');
  await noPanel(p); await atHash(p, '#/overview');
  await back(p); await atHash(p, '#/map');
});

check('back: picking the open view again adds no step', async (p, url) => {
  await open(p, url, '#/overview');
  const n = await p.ev(() => history.length);
  await p.click('nav.rail [data-nav]', 'Overview');
  assert.equal(await p.ev(() => history.length), n);
});

check('a deep link opens its object, also on pages without a list', async (p, url) => {
  for (const v of ['overview', 'wall', 'map', 'log', 'people', 'settings']) {
    await open(p, url, `#/${v}/proxy`);
    await hasPanel(p, 'proxy');
    assert.equal(await hash(p), `#/${v}/proxy`);
  }
});

check('overview: a node opens by name, folds by its arrow; a guest opens anywhere in its row', async (p, url) => {
  await open(p, url, '#/overview');
  await p.click('.grp .nm2', 'pve1');
  await hasPanel(p, 'pve1');
  const kids = () => p.ev(() => document.querySelectorAll('.kid').length);
  const before = await kids();
  await p.click('.grp .fold');
  await p.until('folded', (n) => document.querySelectorAll('.kid').length < n, before);
  assert.equal(await panel(p), 'pve1', 'folding does not change the panel');
  await p.click('.grp .fold');
  await p.until('unfolded', (n) => document.querySelectorAll('.kid').length === n, before);
  await p.ev(() => [...document.querySelectorAll('.kid')].find((k) => k.innerText.includes('media')).children[2].click());
  await hasPanel(p, 'media');
});

check('wall: opening an object stays on the wall', async (p, url) => {
  await open(p, url, '#/wall');
  await p.key('k', 2);
  await p.until('the palette', () => document.querySelector('.pal input'));
  await p.type('proxy');
  await p.until('a hit', () => document.querySelector('.pal li .on')?.innerText.includes('proxy'));
  await p.key('Enter');
  await hasPanel(p, 'proxy');
  assert.equal(await hash(p), '#/wall/proxy');
});

check('wall: a module\'s warning does not colour its tiles\' text', async (p, url) => {
  await open(p, url, '#/wall');
  await p.until('tiles', () => document.querySelectorAll('.tile').length > 5);
  const bad = await p.ev(() => {
    const ink = getComputedStyle(document.body).color;
    return [...document.querySelectorAll('.tile')].filter((t) => getComputedStyle(t).color !== ink).map((t) => t.innerText.slice(0, 30));
  });
  assert.deepEqual(bad, []);
});

check('alerts: no empty ages, and every alert leads somewhere', async (p, url) => {
  await open(p, url, '#/overview');
  const ages = await p.ev(() => [...document.querySelectorAll('.needs .al')].map((a) => a.innerText).filter((t) => /–\s*ago/.test(t)));
  assert.deepEqual(ages, []);
  await p.click('.needs .fold', 'more');
  await p.until('all of them', () => document.querySelectorAll('.needs .al').length > 10);
  const n = await p.ev(() => document.querySelectorAll('.needs .al').length);
  assert.ok(n > 10, `${n} alerts`);
  for (let i = 0; i < n; i++) {
    const title = await p.ev((j) => { const b = document.querySelectorAll('.needs .al .t')[j]; b.click(); return b.innerText; }, i);
    await p.until(`alert “${title}” leads somewhere`, () => document.querySelector('aside.panel h2') || (location.hash !== '#/overview' && !/not known to any module/.test(document.body.innerText)));
    await back(p);
    await p.until('the alerts again', () => location.hash === '#/overview' && document.querySelectorAll('.needs .al').length > 5);
    if (await p.ev(() => /▸ \d+ more/.test(document.querySelector('.needs .fold')?.innerText || ''))) await p.click('.needs .fold', 'more');
    await p.until('all again', (k) => document.querySelectorAll('.needs .al').length === k, n);
  }
});

check('alerts: acknowledge, snooze, assign and note, seen by everyone, kept in the alert log', async (p, _shared, br) => {
  const gw = await demo();   // its own gateway: other checks count the alerts
  try {
    await p.cookie(gw.url, 'lab_demo_role', 'owner');
    await open(p, gw.url, '#/overview');
    const count = () => p.ev(() => Number(document.querySelector('nav.rail .cnt').innerText));
    const n = await count();
    const titles = () => p.ev(() => [...document.querySelectorAll('.needs .al .t')].map((t) => t.innerText));
    const [first, second] = await titles();
    await p.click('.needs .al .btns .btn', 'ack');
    await p.until('one less', (k) => Number(document.querySelector('nav.rail .cnt').innerText) === k, n - 1);
    assert.ok(!(await titles()).includes(first));
    // the second one: note, assign, snooze
    await p.click('.needs .al .btns [aria-expanded]');
    await p.until('the form', () => document.querySelector('.needs .al select option:nth-child(2)'));
    await p.ev(() => { const s = document.querySelector('.needs .al select'); s.value = s.options[1].value; s.dispatchEvent(new Event('change', { bubbles: true })); });
    await p.until('assigned', () => /assigned to \w+/.test(document.querySelector('.needs .al .st')?.innerText || ''));
    await p.ev(() => document.querySelector('.needs .al .more .field').focus());
    await p.type('new disk ordered');
    await p.click('.needs .al .more .btn', 'save');
    await p.until('the note', () => document.querySelector('.needs .al .note')?.innerText.includes('new disk ordered'));
    await p.click('.needs .al .btns [aria-expanded]');
    await p.click('.needs .al .more .btn', '7d');
    await p.until('two less', (k) => Number(document.querySelector('nav.rail .cnt').innerText) === k, n - 2);
    await p.click('.needs .fold', '2 acknowledged or snoozed');
    await p.until('both in the fold', ([a, b]) => { const t = [...document.querySelectorAll('.needs .al.quiet .t')].map((x) => x.innerText); return t.includes(a) && t.includes(b); }, [first, second]);
    // another admin sees the same, and puts one back
    const p2 = await br.page();
    try {
      await p2.size(1440, 900);
      await p2.cookie(gw.url, 'lab_demo_role', 'admin');
      await open(p2, gw.url, '#/overview');
      await p2.click('.needs .fold', '2 acknowledged or snoozed');
      await p2.until('the fold', () => document.querySelectorAll('.needs .al.quiet').length === 2);
      await p2.ev((t) => [...document.querySelectorAll('.needs .al.quiet')].find((r) => r.querySelector('.t').innerText === t).querySelector('.btns .btn').click(), first);
      await p.until('back here too, without a reload', (k) => Number(document.querySelector('nav.rail .cnt').innerText) === k, n - 1);
    } finally { await p2.close(); }
    await open(p, gw.url, '#/alert-log');
    await p.until('the log', () => document.querySelectorAll('.r').length > 10);
    assert.match(await p.ev(() => document.querySelector('.view').innerText), /snoozed by [\w-]+ · assigned to [\w-]+[^]*new disk ordered/);
    await p.cookie(gw.url, 'lab_demo_role', 'guest');
    await open(p, gw.url, '#/alert-log');
    assert.equal(await hash(p), '#/my-apps', 'not for guests');
  } finally { gw.stop(); }
});

// readable text: every visible text node against the background it sits on
check('contrast: the shell\'s text is readable in both themes', async (p, url) => {
  for (const theme of ['dark', 'light']) {
    await p.theme(theme);
    for (const v of ['overview/proxy', 'wall', 'alert-log', 'log', 'settings', 'settings-modules', 'settings-login', 'people']) {
      await open(p, url, `#/${v}`);
      const low = await p.ev(() => {
        const rgb = (c) => (c.match(/[\d.]+/g) || []).map(Number);
        const lum = (c) => { const v = c.slice(0, 3).map((x) => x / 255).map((x) => (x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4)); return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]; };
        const bg = (e) => { for (; e; e = e.parentElement) { const c = rgb(getComputedStyle(e).backgroundColor); if (c.length === 3 || c[3] > 0.9) return c; } return [255, 255, 255]; };
        const out = new Set();
        const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
        for (let n = walk.nextNode(); n; n = walk.nextNode()) {
          const e = n.parentElement;
          const t = n.textContent.trim();
          if (!/[\p{L}\p{N}]{2}/u.test(t) || !e.getClientRects().length || e.closest('.tile .body, .panel section, button:disabled, script, style, option')) continue;
          const [a, b] = [lum(rgb(getComputedStyle(e).color)), lum(bg(e))].sort((x, y) => y - x);
          const r = (a + 0.05) / (b + 0.05);
          if (r < 4.5) out.add(`${t.slice(0, 24)} (${e.className || e.tagName}) ${r.toFixed(2)}`);
        }
        return [...out];
      });
      assert.deepEqual(low, [], `${theme} ${v}`);
    }
  }
});

check('phone: no sideways scroll; Back closes the object sheet', async (p, url) => {
  await p.size(390, 844, true);
  for (const v of ['overview', 'wall', 'map', 'alert-log', 'log', 'people', 'settings']) {
    await open(p, url, `#/${v}`);
    assert.ok(await p.ev(() => document.documentElement.scrollWidth) <= 390, v);
  }
  await open(p, url, '#/overview');
  assert.deepEqual(await p.ev(() => [...document.querySelector('.kid').children].filter((c) => c.getClientRects().length).length), 5, 'name, cpu, mem, alerts and the status');
  await p.click('.kid .nm2', 'proxy');
  await hasPanel(p, 'proxy');
  await back(p);
  await noPanel(p);
  assert.equal(await hash(p), '#/overview');
});

check('menu: pins, recent, and folded categories that keep your choice', async (p, url) => {
  await open(p, url, '#/overview');
  const rail = () => p.ev(() => document.querySelector('nav.rail').innerText);
  assert.ok(!(await rail()).includes('Cloudflare'), 'categories start closed');
  await p.click('nav.rail .cat', '~/network');
  await p.click('nav.rail [data-nav]', 'Cloudflare');
  await p.click('.path .pin');
  await p.until('pinned', () => /~\/pinned\s+Cloudflare/.test(document.querySelector('nav.rail').innerText));
  await p.click('nav.rail [data-nav]', 'Overview');
  await p.click('.kid .nm2', 'media');
  await hasPanel(p, 'media');
  await p.until('recent', () => /~\/recent\s+(\S\s+)?media/.test(document.querySelector('nav.rail').innerText));
  await open(p, url, '#/overview');
  const again = await rail();
  assert.match(again, /~\/pinned\s+Cloudflare/, 'the pin is saved');
  assert.match(again, /~\/recent\s+(\S\s+)?media/, 'recent is kept');
  assert.match(again, /~\/network\s+Cloudflare/, 'the opened category stays open');
  await p.click('nav.rail .list [data-nav]', 'Cloudflare');
  await p.click('.path .pin');
  await p.until('unpinned', () => !/~\/pinned/.test(document.querySelector('nav.rail').innerText));
});

check('settings: tabs have addresses, Back walks them, roles see their own', async (p, url) => {
  await open(p, url, '#/settings');
  const tabs = () => p.ev(() => [...document.querySelectorAll('.tabs button')].map((b) => b.innerText));
  assert.deepEqual(await tabs(), ['you', 'modules', 'catalogs', 'login', 'updates']);
  await p.click('.tabs button', 'modules');
  await atHash(p, '#/settings-modules');
  await p.until('the module list', () => /~\/modules · \d+/.test(document.body.innerText));
  await back(p); await atHash(p, '#/settings');
  await p.until('the first tab', () => document.body.innerText.includes('start page'));
  await p.cookie(url, 'lab_demo_role', 'admin');
  await open(p, url, '#/settings-updates');
  assert.deepEqual(await tabs(), ['you', 'modules', 'login']);
  assert.equal(await hash(p), '#/settings');
});

check('the dialog names the action and what else it hits; Esc cancels, Tab stays inside', async (p, url) => {
  await open(p, url, '#/overview/proxy');
  await p.click('.acts .btn', 'reboot');
  await p.until('the dialog', () => document.querySelector('.dlg'));
  assert.match(await p.ev(() => document.querySelector('.dlg').innerText), /Reboot proxy[^]*cancel\s+reboot/);
  assert.equal(await p.ev(() => document.activeElement.innerText), 'cancel');
  for (let i = 0; i < 3; i++) { await p.key('Tab'); assert.ok(await p.ev(() => !!document.activeElement.closest('.dlg'))); }
  await p.key('Escape');
  await p.until('closed', () => !document.querySelector('.dlg'));
  assert.equal(await panel(p), 'proxy', 'Esc closes the dialog only');
  await p.click('.acts .btn', 'reboot');
  await p.click('.dlg .yes');
  await p.until('it ran', () => /reboot/i.test(document.querySelector('.toast')?.innerText || ''));
});

check('help: ? and the button open it, Esc closes only it, not while typing; guests get their own words', async (p, url) => {
  const text = () => p.ev(() => document.querySelector('.help')?.innerText || '');
  await open(p, url, '#/overview/proxy');
  await p.key('?');
  await p.until('the help', () => document.querySelector('.help'));
  assert.match(await text(), /Ctrl K[^]*needs a look[^]*snooze/);
  assert.ok(await p.ev(() => !!document.activeElement.closest('.help')));
  await p.key('Escape');
  await p.until('closed', () => !document.querySelector('.help'));
  assert.equal(await panel(p), 'proxy', 'the panel stays');
  await p.ev(() => document.querySelector('.grep input').focus());
  await p.key('?');
  assert.equal(await text(), '', 'a ? in a field is just a ?');
  await p.cookie(url, 'lab_demo_role', 'guest');
  await open(p, url);
  await p.click('nav.rail .q');
  await p.until('the help', () => document.querySelector('.help'));
  assert.match(await text(), /my apps/);
  assert.doesNotMatch(await text(), /snooze|the owner decides/);
});

check('every page has one h1 and its name in the tab title', async (p, url) => {
  for (const [v, name] of [['overview', 'Overview'], ['settings', 'Settings'], ['proxmox', 'Proxmox VE'], ['cloudflare', 'Cloudflare']]) {
    await open(p, url, `#/${v}`);
    assert.deepEqual(await p.ev(() => [...document.querySelectorAll('h1')].map((h) => h.innerText || h.textContent)), [name]);
    assert.ok((await p.ev(() => document.title)).includes(name), v);
  }
});

check('a guest sees their apps', async (p, url) => {
  await p.cookie(url, 'lab_demo_role', 'guest');
  await open(p, url);
  await p.until('a module in the menu', () => [...document.querySelectorAll('nav.rail [data-nav]')].some((b) => b.innerText.includes('Seerr')));
});

check('a guest asks for access; the owner sees it at once and answers', async (p, _shared, br) => {
  const gw = await demo();
  try {
    await p.cookie(gw.url, 'lab_demo_role', 'owner');
    await open(p, gw.url, '#/overview');
    const g = await br.page();
    try {
      await g.size(1280, 800);
      await g.cookie(gw.url, 'lab_demo_role', 'guest');
      await open(g, gw.url);
      assert.equal(await hash(g), '#/my-apps');
      await g.click('.apps .open', 'Seerr');
      await g.until('the app', () => location.hash !== '#/my-apps');
      await back(g);
      await g.until('back', () => document.querySelector('.ask .field'));
      await g.ev(() => document.querySelector('.ask .field').focus());
      await g.type('Films for <b>grandma</b>');
      await g.click('.ask .btn', 'ask the owner');
      await g.until('waiting', () => /grandma[^]*waiting for the owner/.test(document.querySelector('.ask').innerText));
      // roles share one cookie jar here: the owner's page is already open and only listens
      await p.until('the owner hears', () => /demo-guest asks for access: “Films for <b>grandma<\/b>”/.test(document.querySelector('.needs').innerText));
      await p.cookie(gw.url, 'lab_demo_role', 'owner');
      await p.click('.needs .rq .btn', 'answer');
      await p.until('the request', () => document.querySelector('.asks .field'));
      await p.ev(() => document.querySelector('.asks .field').focus());
      await p.type('done, look under Jellyfin');
      await p.click('.asks .btn', 'done');
      await p.until('answered', () => !document.querySelector('.asks'));
      await g.cookie(gw.url, 'lab_demo_role', 'guest');
      await open(g, gw.url, '#/my-apps');
      await g.until('the answer', () => /look under Jellyfin/.test(document.querySelector('.ask').innerText));
    } finally { await g.close(); }
  } finally { gw.stop(); }
});

check('overview: a few numbers, all on demand, your stars stay; graphs survive a reload', async (p) => {
  const gw = await demo();
  try {
    await p.cookie(gw.url, 'lab_demo_role', 'owner');
    await open(p, gw.url, '#/overview');
    const labels = () => p.ev(() => [...document.querySelectorAll('.kpis .cell')].map((k) => k.querySelector('.cap').innerText.replace('→', '').trim()));
    const first = await labels();
    assert.equal(first.length, 6);
    await p.click('.foot .lnk', 'numbers');
    await p.until('all of them', () => document.querySelectorAll('.kpis .cell').length > 10);
    await p.ev((l) => [...document.querySelectorAll('.kpis .cell')].find((c) => c.innerText.trim().startsWith(l)).querySelector('.star').click(), first[0]);
    await p.click('.foot .lnk', 'only the starred');
    await p.until('one less', () => document.querySelectorAll('.kpis .cell').length === 5);
    const pts = () => p.ev(() => Math.max(...[...document.querySelectorAll('.kid .spark polyline')].map((l) => l.getAttribute('points').split(' ').filter(Boolean).length)));
    await p.ev(() => { const x = JSON.parse(sessionStorage.getItem('lab.hist')); for (const k in x.h) x.h[k] = [1, 2, 3, 4, 5]; sessionStorage.setItem('lab.hist', JSON.stringify(x)); });
    await open(p, gw.url, '#/overview');
    assert.deepEqual(await labels(), first.slice(1), 'the choice is saved');
    assert.ok(await pts() >= 6, 'the old samples are still there');
  } finally { gw.stop(); }
});

check('phone app: installable, and a wake-up shows the request that waits; a tap opens the approvals', async (p) => {
  const gw = await demo();
  try {
    const m = await (await fetch(`${gw.url}/manifest.webmanifest`)).json();
    assert.equal(m.display, 'standalone');
    for (const i of m.icons) assert.equal((await fetch(gw.url + i.src)).headers.get('content-type'), 'image/png', i.src);
    await p.cookie(gw.url, 'lab_demo_role', 'admin');
    await open(p, gw.url, '#/overview/proxy');
    const label = await p.ev(async () => {   // any action an admin has to ask for
      for (const m of (await (await fetch('/api/registry')).json()).modules) {
        for (const r of m.routes.filter((x) => x.allow === 'ask' && x.method !== 'GET')) {
          const a = await fetch('/api/approvals', { method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ module: m.id, method: r.method, path: r.path.replace(/\*+/g, 'x'), label: 'turn it off and on' }) });
          if (a.ok) return (await a.json()).approval.label;
        }
      }
      return null;
    });
    assert.ok(label, 'the demo has an action that needs the owner');
    await p.cookie(gw.url, 'lab_demo_role', 'owner');
    await open(p, gw.url, '#/wall');
    await p.push(gw.url);
    await p.until('a notification', async () => { window.__n = (await (await navigator.serviceWorker.ready).getNotifications())[0]; return !!window.__n; });
    const n = await p.ev(() => ({ title: window.__n.title, body: window.__n.body, url: window.__n.data.url, tag: window.__n.tag }));
    assert.equal(n.title, 'demo-admin asks for approval');
    assert.ok(n.body.startsWith(label), n.body);
    assert.equal(n.url, '/?approvals=1');
    // the message the service worker sends the open page on a tap
    await p.ev(() => navigator.serviceWorker.dispatchEvent(new MessageEvent('message', { data: { t: 'open', url: '/?approvals=1' } })));
    await p.until('the approvals', () => document.querySelector('.drawer[aria-label="Approvals"]'));
    await open(p, gw.url, '?approvals=1#/wall');
    await p.until('the approvals again', () => document.querySelector('.drawer[aria-label="Approvals"]'));
    assert.equal(await p.ev(() => location.search), '', 'a reload does not open them again');
  } finally { gw.stop(); }
});

const gw = await demo();
const br = await browser();
let failed = 0;
try {
  // each check has its own tab; a few at a time
  const queue = checks.filter((c) => !only.length || only.some((o) => c.name.includes(o)));
  const run = async () => {
    for (let c = queue.shift(); c; c = queue.shift()) {
      const p = await br.page();
      try {
        await p.size(1440, 900);
        await p.theme('dark');
        await p.cookie(gw.url, 'lab_demo_role', 'owner');
        await c.fn(p, gw.url, br);
        assert.deepEqual(p.errors, [], 'no script errors');
        console.log(`ok    ${c.name}`);
      } catch (e) {
        failed++;
        console.log(`FAIL  ${c.name}\n      ${String(e.message).split('\n').slice(0, 24).join('\n      ')}`);
        if (process.env.SHOTS) { mkdirSync(process.env.SHOTS, { recursive: true }); writeFileSync(`${process.env.SHOTS}/${c.name.replace(/\W+/g, '-')}.png`, await p.shot()); }
      } finally { await p.close(); }
    }
  };
  await Promise.all([run(), run(), run()]);
} finally {
  await br.close();
  gw.stop();
}
console.log(failed ? `${failed} failed` : 'all ok');
process.exit(failed ? 1 : 0);

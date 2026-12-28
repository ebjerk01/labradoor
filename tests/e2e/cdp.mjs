// A tiny headless-Chromium driver over the DevTools protocol (Node 22's own WebSocket, no npm package), and a demo
// gateway to point it at. Used by the *.e2e.mjs checks in this folder.
import { spawn } from 'node:child_process';
import { mkdtempSync, rmSync } from 'node:fs';
import { createServer } from 'node:net';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

export const ROOT = fileURLToPath(new URL('../..', import.meta.url));
export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const freePort = () => new Promise((resolve) => {
  const s = createServer().listen(0, '127.0.0.1', () => { const { port } = s.address(); s.close(() => resolve(port)); });
});

// `python3 -m lab --demo` on a free port. → {url, stop()}
export async function demo(env = {}) {
  const port = await freePort();
  const p = spawn('python3', ['-m', 'lab', '--demo', '--port', String(port)], {
    cwd: path.join(ROOT, 'gateway'), stdio: 'ignore',
    env: { ...process.env, LAB_STATIC: '../ui/dist', LAB_MODULES: '../modules', ...env },
  });
  const url = `http://127.0.0.1:${port}`;
  for (let i = 0; ; i++) {
    try { if ((await fetch(`${url}/healthz`)).ok) break; } catch { /* not up yet */ }
    if (i > 80) { p.kill(); throw new Error('the demo gateway did not start'); }
    await sleep(125);
  }
  return { url, stop: () => p.kill('SIGTERM') };
}

export async function browser(bin = process.env.CHROMIUM || '/usr/bin/chromium') {
  const port = await freePort();
  const profile = mkdtempSync(path.join(tmpdir(), 'lab-e2e-'));
  const p = spawn(bin, ['--headless=new', '--no-sandbox', '--disable-gpu', '--hide-scrollbars',
    '--disable-features=BackForwardCache',  // a cached page would keep its event stream, one of the six connections
    `--remote-debugging-port=${port}`,
    `--user-data-dir=${profile}`, 'about:blank'], { stdio: 'ignore' });
  let root;
  for (let i = 0; ; i++) {
    try { root = await attach((await (await fetch(`http://127.0.0.1:${port}/json/version`)).json()).webSocketDebuggerUrl, true); break; } catch { /* not up yet */ }
    if (i > 80) { p.kill(); throw new Error('chromium did not start'); }
    await sleep(125);
  }
  return {
    // a tab in a profile of its own: own cookies, and own connections (an open event stream per tab would use up the
    // six Chromium allows per host)
    page: async () => {
      const { browserContextId } = await root.send('Target.createBrowserContext');
      const { targetId } = await root.send('Target.createTarget', { url: 'about:blank', browserContextId });
      const page = await attach(`ws://127.0.0.1:${port}/devtools/page/${targetId}`);
      // registers the site's service worker, allows notifications and hands the worker an empty push message
      const push = async (origin) => {
        await root.send('Browser.grantPermissions', { origin, permissions: ['notifications'], browserContextId });
        await page.send('ServiceWorker.enable');
        await page.ev(async () => { 
          await navigator.serviceWorker.register('/sw.js');
          const w = (await navigator.serviceWorker.ready).active;   // 'ready' may still be activating: a message now would be lost
          if (w.state !== 'activated') await new Promise((r) => { w.onstatechange = () => w.state === 'activated' && r(); });
        });
        for (let i = 0; !page.worker.id && i < 80; i++) await sleep(60);
        await page.send('ServiceWorker.deliverPushMessage', { origin, registrationId: page.worker.id, data: '' });
      };
      return { ...page, push, close: async () => { page.close(); await root.send('Target.disposeBrowserContext', { browserContextId }); } };
    },
    close: async () => {
      const gone = new Promise((r) => p.once('exit', r));
      p.kill();
      await Promise.race([gone, sleep(3000)]);
      for (let i = 0; i < 10; i++) {  // its helper processes may still write for a moment
        try { rmSync(profile, { recursive: true, force: true }); break; } catch { await sleep(200); }
      }
    },
  };
}

const KEYS = { Enter: 13, Escape: 27, Tab: 9, ArrowDown: 40, ArrowUp: 38, ArrowLeft: 37, ArrowRight: 39, ' ': 32 };

async function attach(wsUrl, bare = false) {
  const ws = new WebSocket(wsUrl);
  await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = () => reject(new Error(`no connection to ${wsUrl}`)); });
  const waiting = new Map();
  const errors = [], worker = {};
  let id = 0;
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.id) { waiting.get(m.id)?.(m); waiting.delete(m.id); }
    else if (m.method === 'ServiceWorker.workerRegistrationUpdated') worker.id = m.params.registrations.find((r) => !r.isDeleted)?.registrationId || worker.id;
    else if (m.method === 'Runtime.exceptionThrown') errors.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text);
  };
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    waiting.set(++id, (m) => (m.error ? reject(new Error(`${method}: ${m.error.message}`)) : resolve(m.result)));
    ws.send(JSON.stringify({ id, method, params }));
  });
  if (bare) return { send };
  await send('Page.enable');
  await send('Runtime.enable');
  const page = {
    send, errors, worker,
    // fn runs in the page with the (JSON) args; its result comes back as JSON
    ev: async (fn, ...args) => {
      const r = await send('Runtime.evaluate', { expression: `(${fn})(...${JSON.stringify(args)})`, awaitPromise: true, returnByValue: true });
      if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || 'evaluate failed');
      return r.result.value;
    },
    until: async (what, fn, ...args) => {
      for (const end = Date.now() + 10000; ;) {
        let v;
        try { v = await page.ev(fn, ...args); } catch { /* navigating */ }
        if (v) return v;
        if (Date.now() > end) throw new Error(`timed out: ${what} (at ${await page.ev(() => location.href)})`);
        await sleep(60);
      }
    },
    size: (width, height, mobile = false) => send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile }),
    theme: (value) => send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value }, { name: 'prefers-reduced-motion', value: 'reduce' }] }),
    cookie: (url, name, value) => send('Network.setCookie', { url, name, value }),
    goto: async (url) => {
      await send('Page.navigate', { url: 'about:blank' });
      await send('Page.navigate', { url });
    },
    // a real mouse click in the middle of the first element that matches (and, with `text`, contains it)
    click: async (sel, text = null) => {
      const at = await page.until(`click ${sel} ${text || ''}`, (s, t) => {
        const el = [...document.querySelectorAll(s)].find((x) => (t == null || x.innerText.includes(t)) && x.getClientRects().length);
        if (!el) return null;
        el.scrollIntoView({ block: 'center', inline: 'nearest' });
        const r = el.getBoundingClientRect();
        return [r.x + r.width / 2, r.y + r.height / 2];
      }, sel, text);
      for (const type of ['mousePressed', 'mouseReleased']) await send('Input.dispatchMouseEvent', { type, x: at[0], y: at[1], button: 'left', clickCount: 1 });
    },
    key: async (key, modifiers = 0) => {
      const code = KEYS[key] || key.toUpperCase().charCodeAt(0);
      const text = key === 'Enter' ? '\r' : key.length === 1 && !modifiers ? key : undefined;
      await send('Input.dispatchKeyEvent', { type: 'keyDown', key, modifiers, windowsVirtualKeyCode: code, text });
      await send('Input.dispatchKeyEvent', { type: 'keyUp', key, modifiers, windowsVirtualKeyCode: code });
    },
    type: (text) => send('Input.insertText', { text }),
    shot: async () => Buffer.from((await send('Page.captureScreenshot', { format: 'png' })).data, 'base64'),
    close: () => ws.close(),
  };
  return page;
}

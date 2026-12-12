// The shell's handle on one sandboxed frame (a module's runtime frame, or one facet/tile/view: Part.svelte): the iframe,
// the one-time handshake, requests both ways over its own MessageChannel port. Design: docs/sdk.md#sandbox.
import { Refused, clip, clone } from './bridge.js';

const READY_MS = 20000;
const CALL_MS = 60000;

// One sandboxed frame: the iframe, the one-time handshake, requests both ways over its own MessageChannel port.
export class Frame {
  #pending = new Map();
  #seq = 0;
  #loads = 0;
  port = null;
  dead = '';

  constructor({ title = 'module', handle, onkill } = {}) {
    this.handle = handle;
    this.onkill = onkill;
    const f = (this.el = document.createElement('iframe'));
    f.setAttribute('sandbox', 'allow-scripts');   // no allow-same-origin / popups / forms / modals / top navigation
    f.setAttribute('referrerpolicy', 'no-referrer');
    f.setAttribute('allow', '');
    f.title = title;
    f.className = 'lab-sandbox';
    this.ready = new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('module frame did not start')), READY_MS);
      this.onmsg = (e) => {
        // the frame's first message, from our own sandbox.html before any module code has run: hand it its port
        if (e.source !== f.contentWindow || this.port || e.data?.t !== 'lab-sandbox-hello') return;
        const ch = new MessageChannel();
        this.port = ch.port1;
        this.port.onmessage = (ev) => this.#recv(ev.data);
        f.contentWindow.postMessage({ t: 'lab-sandbox-port' }, '*', [ch.port2]);
        window.removeEventListener('message', this.onmsg);
        clearTimeout(timer);
        resolve();
      };
      window.addEventListener('message', this.onmsg);
    });
    this.ready.catch((e) => this.kill(e.message));
    // a second load = the frame navigated itself away from sandbox.html: whatever is there now gets nothing more
    f.addEventListener('load', () => { if (++this.#loads > 1) this.kill('the module frame navigated away'); });
    f.src = '/sandbox.html';
  }

  request(op, args = {}, ms = CALL_MS) {
    if (this.dead) return Promise.reject(new Error(this.dead));
    const id = ++this.#seq;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => { this.#pending.delete(id); reject(new Error(`module frame: ${op} timed out`)); }, ms);
      this.#pending.set(id, { resolve, reject, timer });
      this.port.postMessage({ t: 'req', id, op, args });
    });
  }

  send(op, args = {}) {
    if (!this.dead && this.port) this.port.postMessage({ t: 'cmd', op, args });
  }

  async #recv(m) {
    if (!m || typeof m !== 'object') return;
    if (m.t === 'reply') {
      const p = this.#pending.get(m.id);
      if (!p) return;
      this.#pending.delete(m.id);
      clearTimeout(p.timer);
      if (m.ok) p.resolve(m.value);
      else p.reject(Object.assign(new Error(clip(m.error?.message || 'failed', 300)), { status: m.error?.status ?? undefined, body: m.error?.body || {} }));
      return;
    }
    if (m.t !== 'req' && m.t !== 'cmd') return;
    try {
      const v = await this.handle(String(m.op), m.args && typeof m.args === 'object' ? m.args : {});
      // a Blob (ctx.image) crosses as is (structured clone); everything else as plain JSON
      if (m.t === 'req') this.port?.postMessage({ t: 'reply', id: m.id, ok: true, value: v instanceof Blob ? v : clone(v) });
    } catch (e) {
      if (m.t === 'req') this.port?.postMessage({ t: 'reply', id: m.id, ok: false, error: { message: String(e?.message || e), status: e?.status ?? null, body: clone(e?.body ?? null) } });
      else if (!(e instanceof Refused)) console.warn('sandbox', m.op, e);
      else console.warn('sandbox: refused', m.op, e.message);
    }
  }

  kill(why = 'stopped') {
    if (this.dead) return;
    this.dead = why;
    window.removeEventListener('message', this.onmsg);
    try { this.port?.close(); } catch { /* gone */ }
    this.port = null;
    for (const p of this.#pending.values()) { clearTimeout(p.timer); p.reject(new Error(why)); }
    this.#pending.clear();
    this.el.remove();
    this.onkill?.(why);
  }
}


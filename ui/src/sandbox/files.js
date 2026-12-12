// The DOM half of ctx.save and ctx.image (docs/sdk.md#files), used by the shell for in-page modules (lib/lab.svelte.js)
// and for sandboxed ones (host.svelte.js, after bridge.js checked the request). Runs in the shell's page only.
import { IMAGE_MAX, Refused, imageType } from './bridge.js';

// offer a file to the viewer: a blob: URL of the shell's own, typed by the caller (bridge.js saveType), revoked soon
export function download(blob, name, type) {
  const url = URL.createObjectURL(new Blob([blob], { type }));
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  a.rel = 'noopener';
  a.hidden = true;
  document.body.append(a);
  try { a.click(); } finally {
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  }
}

// Whether the page has a fresh user gesture: a click or key press in the shell, or in a module's frame (a frame's user
// activation also activates the pages that contain it). No such API in the browser: false (the shell then asks).
export const activated = () => !!globalThis.navigator?.userActivation?.isActive;

// GET an image from a gateway URL of a module's route (the caller built it with safePath): only image types, at most
// IMAGE_MAX bytes (counted while reading, whatever Content-Length says), no redirects followed. → a typed Blob
export async function fetchImage(url) {
  const r = await fetch(url, { credentials: 'same-origin', redirect: 'error', headers: { Accept: 'image/*' } });
  if (!r.ok) {
    let body = {};
    try { body = await r.json(); } catch { /* not JSON */ }
    throw Object.assign(new Error(body?.error || `image: HTTP ${r.status}`), { status: r.status, body });
  }
  const type = imageType(r.headers.get('Content-Type'));
  if (Number(r.headers.get('Content-Length') || 0) > IMAGE_MAX) throw new Refused('image too large');
  const parts = [];
  let n = 0;
  const reader = r.body.getReader();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    n += value.byteLength;
    if (n > IMAGE_MAX) {
      reader.cancel().catch(() => {});
      throw new Refused('image too large');
    }
    parts.push(value);
  }
  return new Blob(parts, { type });
}

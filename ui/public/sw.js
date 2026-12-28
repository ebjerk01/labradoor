// Labradoor's service worker: notifications only, no caching (the app is live data; an old copy would mislead).
// A push message is empty (gateway/lab/push.py): what to show is asked from the gateway with this browser's own login.
const hex = (buf) => [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, '0')).join('');
const hashOf = async (s) => hex(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(s)));

async function show() {
  // no login on this device any more, or no answer: say that something waits, not what
  let n = { title: 'Approval request', body: 'Someone waits for your answer. Log in to see it.', tag: 'approvals', url: '/?approvals=1' };
  try {
    const sub = await self.registration.pushManager.getSubscription();
    const r = await fetch(`/api/push/text?d=${sub ? await hashOf(sub.endpoint) : ''}`, { credentials: 'same-origin', cache: 'no-store' });
    if (r.ok) n = await r.json();
  } catch { /* the neutral line */ }
  await self.registration.showNotification(String(n.title), { body: String(n.body), tag: String(n.tag), renotify: !n.quiet, silent: !!n.quiet,
    icon: '/icon-192.png', badge: '/badge.png', data: { url: String(n.url) } });
}

async function open(url) {
  // only ever a page of this site
  const to = new URL(url, self.location.origin);
  const href = to.origin === self.location.origin ? to.href : self.location.origin;
  const tabs = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
  const tab = tabs.find((t) => new URL(t.url).origin === self.location.origin);
  if (!tab) return self.clients.openWindow(href);
  tab.postMessage({ t: 'open', url: to.pathname + to.search + to.hash });
  return tab.focus();
}

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (e) => e.waitUntil(self.clients.claim()));
self.addEventListener('push', (e) => e.waitUntil(show()));
self.addEventListener('notificationclick', (e) => { e.notification.close(); e.waitUntil(open(e.notification.data?.url || '/')); });
// the browser replaced the subscription by itself: tell the gateway the new address
self.addEventListener('pushsubscriptionchange', (e) => e.waitUntil((async () => {
  const key = e.oldSubscription?.options?.applicationServerKey;
  const sub = e.newSubscription || (key && await self.registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key }));
  if (sub) await fetch('/api/push', { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ endpoint: sub.endpoint }) });
})()));

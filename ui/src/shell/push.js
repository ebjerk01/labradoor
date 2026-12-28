// This device's notifications (gateway/lab/push.py, ui/public/sw.js). Everything here runs only after a click in Settings,
// except startWorker(): a device that has them on keeps its service worker current.
import { api } from '$lab/api.js';

export const supported = () => 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
// iPhone/iPad: Safari only allows push for an app on the home screen
export const needsInstall = () => /iPhone|iPad|iPod/.test(navigator.userAgent) && !(navigator.standalone || matchMedia('(display-mode: standalone)').matches);

const bytes = (b64) => Uint8Array.from(atob(b64.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0));
const hashOf = async (s) => [...new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(s)))].map((b) => b.toString(16).padStart(2, '0')).join('');
const registration = () => navigator.serviceWorker.getRegistration('/');

// → the hash by which the gateway knows this device, null when notifications are off here
export async function thisDevice() {
  const sub = await (await registration())?.pushManager.getSubscription();
  return sub ? hashOf(sub.endpoint) : null;
}

export async function turnOn(key) {
  if (await Notification.requestPermission() !== 'granted') throw new Error('the browser does not allow notifications for this site');
  await navigator.serviceWorker.register('/sw.js', { scope: '/' });
  const reg = await navigator.serviceWorker.ready;
  const want = bytes(key), old = await reg.pushManager.getSubscription();
  const same = old && old.options.applicationServerKey && new Uint8Array(old.options.applicationServerKey).join() === want.join();
  if (old && !same) await old.unsubscribe();   // made for another key: the push service would refuse ours
  const sub = same ? old : await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: want });
  return (await api.post('/api/push', { endpoint: sub.endpoint })).devices;
}

export async function turnOff() {
  await (await (await registration())?.pushManager.getSubscription())?.unsubscribe();
}

// a click on a notification while the app is open arrives here
export async function startWorker(onopen) {
  if (!('serviceWorker' in navigator)) return;
  navigator.serviceWorker.addEventListener('message', (e) => { if (e.data?.t === 'open') onopen(String(e.data.url)); });
  try { await (await registration())?.update(); } catch { /* offline: next time */ }
}

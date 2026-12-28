// What the gateway knows about an open alert (gateway/lab/alerts.py), put onto the alerts the modules compute here:
// since when, acknowledged, snoozed, assigned, note. Pure: tests/alert_state.test.mjs.

// the same clipping as the gateway's, so a long or odd key still finds its row
const clip = (s) => String(s ?? '').replace(/[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]+/g, ' ').trim().slice(0, 200);
export const alertKey = (a) => `${a.module} ${a.personal ? 1 : 0} ${clip(a.key)}`;

// alerts: [{module, key, …}] · rows: GET /api/alerts → the same alerts with
//   id (of its row), first (seen since: the age to show when the module gives no `since`), acked {by, at},
//   snoozed {by, until} (the module's own, else the gateway's), assignee, note, noteBy
export function mergeAlerts(alerts, rows, now) {
  const by = new Map((rows || []).map((r) => [alertKey(r), r]));
  const seen = new Set();   // a module that says the same key twice: one alert (lists are keyed)
  return alerts.filter((a) => { const k = alertKey(a); return !seen.has(k) && seen.add(k); }).map((a) => {
    const r = by.get(alertKey(a));
    const own = a.snoozed ? { ...(typeof a.snoozed === 'object' ? a.snoozed : {}), own: true } : null;
    // these fields are the gateway's word: a module that sets them itself is overruled, also without a row
    return { ...a, id: r?.id ?? null, first: r?.first ?? null, acked: r?.acked_by ? { by: r.acked_by, at: r.acked_at } : null,
      snoozed: own || (r?.snooze_until > now ? { by: r.snooze_by, until: r.snooze_until } : null),
      assignee: r?.assignee || null, note: r?.note || '', noteBy: r?.note_by || null };
  });
}

// someone said "I know": it stays in the full list, but no longer counts or colours
export const isQuiet = (a) => !!(a.acked || a.snoozed);

// What to tell the gateway. lists: Map(module → its alerts, complete) · sent: {module: signature}, updated here.
// all: everything, else only the modules whose alerts changed. → {module: [alert]} | null
export function reportOf(lists, sent, all = false) {
  const out = {};
  for (const [mid, list] of lists) {
    const items = list.filter((a) => a.status === 'warn' || a.status === 'bad').map((a) => ({ key: String(a.key), status: a.status, title: String(a.title || a.key),
      detail: String(a.detail || ''), object: a.object || '', view: a.view || '', ...(a.personal ? { personal: true } : {}), ...(a.partial ? { partial: true } : {}) }));
    const sig = items.map((a) => `${a.key} ${a.status} ${a.personal || ''} ${a.partial || ''}`).sort().join('\n');
    if (!all && sent[mid] === sig) continue;
    sent[mid] = sig;
    out[mid] = items;
  }
  return Object.keys(out).length ? out : null;
}

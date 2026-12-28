// The overview's numbers: which few are on top (pure: tests/overview.test.mjs). Modules rank theirs (kpi.rank, docs/sdk.md:
// 1 = the lab's health, 2 = good to know); what the user pinned wins.
export const TOP = 6, MAX_PINS = 12;
export const numberKey = (k) => `${k.module}/${k.label}`;

// → the keys shown on top: the user's pins, else the best ranked
export function topKeys(kpis, pins) {
  if (Array.isArray(pins)) return pins;
  return kpis.map((k, i) => ({ k, i })).sort((a, b) => (a.k.rank || 9) - (b.k.rank || 9) || a.i - b.i).slice(0, TOP).map((x) => numberKey(x.k));
}
export const topNumbers = (kpis, pins) => topKeys(kpis, pins).map((id) => kpis.find((k) => numberKey(k) === id)).filter(Boolean);
export const togglePin = (kpis, pins, id) => {
  const now = topKeys(kpis, pins);
  return now.includes(id) ? now.filter((x) => x !== id) : [...now, id].slice(-MAX_PINS);
};

// "needs you now": worst first; in each band yours first, then the oldest
export function byNeed(alerts, me) {
  const band = (a) => (a.status === 'bad' ? 0 : 1);
  const mine = (a) => (me && a.assignee === me ? 0 : 1);   // someone else's stays in place: the row must not jump away while assigning
  return [...alerts].sort((a, b) => band(a) - band(b) || mine(a) - mine(b) || (a.since || a.first || 0) - (b.since || b.first || 0));
}

// the last 24 hours from the alert history: per hour how many alerts were open, and what began or ended, newest first
export function lastDay(rows, now, hours = 24) {
  const from = now - hours * 3600;
  const bars = Array.from({ length: hours }, (_, i) => {
    const a = from + i * 3600, b = a + 3600;
    return { at: a, n: rows.filter((r) => r.first < b && (r.resolved ?? now) > a).length };
  });
  const events = rows.flatMap((r) => [r.first > from && { at: r.first, what: 'new', r }, r.resolved > from && { at: r.resolved, what: 'over', r }])
    .filter(Boolean).sort((a, b) => b.at - a.at);
  return { bars, events, began: events.filter((e) => e.what === 'new').length, ended: events.filter((e) => e.what === 'over').length };
}

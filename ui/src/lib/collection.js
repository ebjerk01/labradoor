// Config collections in the browser (pure; tests/collection.test.mjs). The gateway's view of a collection:
//   {key, label, help, max, title, testable, fields: [{key, type, label, required, default, ...}],
//    items: [{id, values: {non-secret field: value}, set: {secret field: bool}}]}

// the value a form shows for a field: the draft if touched, else the item's (or the default for a new item)
export function shownValue(f, item, draft) {
  if (f.key in draft) return draft[f.key];
  if (f.type === 'secret') return undefined;
  const v = item ? item.values?.[f.key] : f.default;
  return v ?? (f.type === 'bool' ? f.default ?? false : f.type === 'list' ? [] : f.type === 'int' ? null : '');
}

// what goes to the gateway: only touched fields; an untouched secret stays as stored; a new item also sends the
// non-secret values it shows (defaults) so required ones are there
export function changedValues(fields, item, draft) {
  const out = {};
  for (const f of fields) {
    if (!(f.key in draft)) continue;
    const v = draft[f.key];
    if (v === undefined) continue;
    if (f.type === 'int' && (v === null || Number.isNaN(v))) { if (item) out[f.key] = null; continue; }
    out[f.key] = v;
  }
  return out;
}

// required fields still empty (a secret counts as filled when it is set already, or typed now)
export function missingFields(fields, item, draft) {
  return fields.filter((f) => f.required).filter((f) => {
    if (f.type === 'secret') return !(draft[f.key] || item?.set?.[f.key]);
    const v = shownValue(f, item, draft);
    return v === '' || v == null || (Array.isArray(v) && !v.length);
  }).map((f) => f.key);
}

// one line per item for a list: the title field, then a few short non-secret values, then which secrets are set
export function itemSummary(coll, item, max = 4) {
  const title = coll.title ? item.values?.[coll.title] : '';
  const vals = coll.fields.filter((f) => f.type !== 'secret' && f.key !== coll.title && !f.multiline)
    .map((f) => [f.key, item.values?.[f.key]])
    .filter(([, v]) => v !== '' && v != null && !(Array.isArray(v) && !v.length) && v !== false)
    .slice(0, max).map(([k, v]) => `${k}=${Array.isArray(v) ? v.join(',') : v}`);
  const secrets = Object.entries(item.set || {}).filter(([, s]) => s).map(([k]) => k);
  return { title: title || item.id, text: vals.join(' · '), secrets };
}

// a test/save answer → one status line
export function resultText(r) {
  if (!r) return '';
  if (r.ok) return `● ok${r.detail ? ' · ' + r.detail : ''}${r.ms != null ? ` · ${r.ms} ms` : ''}`;
  return `■ ${r.error || 'failed'}`;
}

// Which wall tiles get a mark (pure: tests/severity.test.mjs). A tile is marked for an alert that names it
// (alert.tile, docs/sdk.md); an alert without one marks its module's tile only when the module has a single tile.
// An acknowledged or snoozed alert marks nothing. A backend that is down marks all of the module's tiles, a load error too.
import { worst } from '../lib/fmt.js';
import { isQuiet } from './alert-state.js';

// tiles: [{key, id, module}] · alerts: [{module, tile?, status}] · down / failed: (module id) → bool → {key: status}
export function tileSeverity(tiles, alerts, down = () => false, failed = () => false) {
  const count = {}, out = {};
  for (const t of tiles) count[t.module] = (count[t.module] || 0) + 1;
  for (const t of tiles) {
    const own = alerts.filter((a) => a.module === t.module && !isQuiet(a) && (a.tile ? a.tile === t.id : count[t.module] === 1)).map((a) => a.status);
    out[t.key] = down(t.module) ? 'bad' : worst(...own, failed(t.module) ? 'warn' : null);
  }
  return out;
}

// a big number is coloured only when something is wrong (docs/design.md §3): never green for "fine"
export const alarm = (status) => (status === 'warn' || status === 'bad' ? status : null);

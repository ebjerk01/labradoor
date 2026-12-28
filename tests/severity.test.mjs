// Wall tile marks and number colours (ui/src/shell/severity.js). Usage: node tests/severity.test.mjs  (exit 1 on failure)
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, existsSync } from 'node:fs';
const { tileSeverity, alarm } = await import('../ui/src/shell/severity.js');

const tiles = [{ key: 'mon.checks', id: 'checks', module: 'mon' }, { key: 'mon.wan', id: 'wan', module: 'mon' }, { key: 'pbs.pbs', id: 'pbs', module: 'pbs' }, { key: 'x.a', id: 'a', module: 'x' }];
const s = tileSeverity(tiles, [
  { module: 'mon', tile: 'checks', status: 'warn' }, { module: 'mon', tile: 'checks', status: 'bad' },
  { module: 'mon', status: 'bad' },                    // about no tile in particular: several tiles, so none is marked
  { module: 'mon', tile: 'wan', status: 'bad', snoozed: { by: 'a' } },
  { module: 'mon', tile: 'wan', status: 'warn', acked: { by: 'a' } },
  { module: 'pbs', status: 'warn' },                   // the module's only tile
], (m) => m === 'x');
assert.equal(s['mon.checks'], 'bad');
assert.equal(alarm(s['mon.wan']), null);
assert.equal(s['pbs.pbs'], 'warn');
assert.equal(s['x.a'], 'bad');
assert.equal(tileSeverity(tiles, [], () => false, (m) => m === 'pbs')['pbs.pbs'], 'warn');
assert.deepEqual(['ok', 'off', undefined, 'warn', 'bad'].map(alarm), [null, null, null, 'warn', 'bad']);

// every tile an alert names exists, and no module asks with the browser's own dialogs (ctx.confirm, docs/design.md)
const root = new URL('../modules/', import.meta.url);
const files = (d) => readdirSync(d, { withFileTypes: true }).flatMap((e) => (e.isDirectory() ? files(new URL(`${e.name}/`, d)) : /\.(js|svelte)$/.test(e.name) ? [new URL(e.name, d)] : []));
const bad = [];
for (const m of readdirSync(root, { withFileTypes: true }).filter((e) => e.isDirectory())) {
  const ui = new URL(`${m.name}/ui/`, root);
  if (!existsSync(ui)) continue;
  const src = files(ui).map((f) => [f.pathname.split('/modules/')[1], readFileSync(f, 'utf8')]);
  const index = src.find(([f]) => f.endsWith('ui/index.js'))?.[1] || '';
  const ids = new Set([...index.slice(index.indexOf('  tiles:')).matchAll(/\bid: '([\w-]+)', label:/g)].map((x) => x[1]));
  for (const [f, text] of src) {
    for (const x of text.matchAll(/\btile: '([\w-]+)'/g)) if (!ids.has(x[1])) bad.push(`${f}: no tile '${x[1]}'`);
    text.split('\n').forEach((l, i) => { if (!/^\s*(\/\/|\*)/.test(l) && /(^|[^.\w])(confirm|alert|prompt)\(/.test(l.replace(/'[^']*'/g, ''))) bad.push(`${f}:${i + 1}: a browser dialog`); });
  }
}
assert.deepEqual(bad, []);
console.log('severity ok');

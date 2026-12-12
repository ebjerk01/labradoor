// node tests/collection.test.mjs — config collections in the browser (ui/src/lib/collection.js, api.js collectionApi).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { shownValue, changedValues, missingFields, itemSummary, resultText } from '../ui/src/lib/collection.js';

const fields = [{ key: 'name', type: 'text', required: true }, { key: 'address', type: 'text', required: true },
  { key: 'password', type: 'secret', required: true }, { key: 'https', type: 'bool', default: true },
  { key: 'port', type: 'int' }, { key: 'labels', type: 'list', default: [] }, { key: 'key', type: 'secret', multiline: true }];
const coll = { key: 'devices', title: 'name', fields };
const item = { id: 'sw1', values: { name: 'SW 1', address: 'sw1.lan', https: false, port: null, labels: ['1=up'] }, set: { password: true, key: false } };

test('shown values: draft, then the item, then the default; secrets never', () => {
  assert.equal(shownValue(fields[0], item, {}), 'SW 1');
  assert.equal(shownValue(fields[0], item, { name: 'x' }), 'x');
  assert.equal(shownValue(fields[3], null, {}), true);
  assert.equal(shownValue(fields[3], item, {}), false);
  assert.equal(shownValue(fields[2], item, {}), undefined);
  assert.deepEqual(shownValue(fields[5], null, {}), []);
});

test('only touched fields are sent; an untouched secret stays', () => {
  assert.deepEqual(changedValues(fields, item, { name: 'x', password: undefined }), { name: 'x' });
  assert.deepEqual(changedValues(fields, item, { password: 'pw', port: null }), { password: 'pw', port: null });
  assert.deepEqual(changedValues(fields, null, { port: null }), {});
});

test('missing required fields: a set secret counts', () => {
  assert.deepEqual(missingFields(fields, item, {}), []);
  assert.deepEqual(missingFields(fields, null, {}), ['name', 'address', 'password']);
  assert.deepEqual(missingFields(fields, null, { name: 'n', address: 'a', password: 'p' }), []);
  assert.deepEqual(missingFields(fields, item, { name: '' }), ['name']);
});

test('item summary and results', () => {
  const s = itemSummary(coll, item);
  assert.equal(s.title, 'SW 1');
  assert.equal(s.text, 'address=sw1.lan · labels=1=up');
  assert.deepEqual(s.secrets, ['password']);
  assert.equal(resultText({ ok: true, detail: 'RouterOS 7', ms: 12 }), '● ok · RouterOS 7 · 12 ms');
  assert.equal(resultText({ ok: false, error: 'login refused' }), '■ login refused');
});

test('collectionApi paths', async () => {
  const seen = [];
  globalThis.fetch = async (url, opt) => { seen.push([opt.method, url, opt.body && JSON.parse(opt.body)]); return { ok: true, text: async () => '{}' }; };
  const { collectionApi } = await import('../ui/src/lib/api.js');
  const c = collectionApi('netmgmt', 'devices');
  await c.list();
  await c.test({ a: 1 });
  await c.test({ a: 1 }, 'sw1');
  await c.add({ a: 1 }, { id: 'sw2' });
  await c.edit('sw1', { a: 2 }, { force: true });
  await c.remove('sw1');
  assert.deepEqual(seen.map((x) => `${x[0]} ${x[1]}`), ['GET /api/config/netmgmt/devices', 'POST /api/config/netmgmt/devices/test',
    'POST /api/config/netmgmt/devices/sw1/test', 'POST /api/config/netmgmt/devices', 'POST /api/config/netmgmt/devices/sw1',
    'POST /api/config/netmgmt/devices/sw1/remove']);
  assert.deepEqual(seen[3][2], { id: 'sw2', values: { a: 1 }, force: false, test: true });
  assert.equal(seen[4][2].force, true);
});

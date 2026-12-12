// node --test tests/switch_ui.test.mjs — the shared switch UI's logic ($lab/switch/sw.js).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { parseVlans, vlanText, portFields, portValues, portSet, systemSet, stepRow, secondsLeft, refusal, swPath } from '../ui/src/lib/switch/sw.js';

const caps = { port: { enabled: true, description: 64, speed: ['auto', '100-full'], flowControl: ['on', 'off'], poe: ['on', 'off'], pvid: true, vlans: true }, system: ['name'] };
const port = { id: 'ether5', enabled: true, description: '', speedSetting: 'auto', flowControl: 'off', poe: { setting: 'on' }, pvid: 1, untagged: [], tagged: [10, 20, 21, 22] };

test('vlan lists', () => {
  assert.deepEqual(parseVlans('10, 20-22 5'), [5, 10, 20, 21, 22]);
  assert.deepEqual(parseVlans(''), []);
  for (const bad of ['x', '0', '4095', '9-3', '1-']) assert.throws(() => parseVlans(bad));
  assert.equal(vlanText([22, 20, 21, 10, 11, 5]), '5,10,11,20-22');
});

test('fields follow the capabilities', () => {
  assert.deepEqual(portFields(caps, port).map((f) => f.key), ['enabled', 'description', 'speed', 'flowControl', 'poe', 'pvid', 'untagged', 'tagged']);
  assert.deepEqual(portFields({ port: { speed: ['auto'], flowControl: ['on', 'off'] } }, { ...port, poe: null, pvid: null }).map((f) => f.key), ['speed', 'flowControl']);
  assert.deepEqual(portFields({ port: { poe: ['on'] } }, { ...port, poe: null }), []);
});

test('only what differs becomes a change', () => {
  const f = portFields(caps, port), cur = portValues(port);
  assert.equal(cur.tagged, '10,20-22');
  assert.deepEqual(portSet(f, cur, {}), {});
  assert.deepEqual(portSet(f, cur, { enabled: 'false', description: ' AP ', tagged: '20-22,10', pvid: '7' }), { enabled: false, description: 'AP', pvid: 7 });
  assert.deepEqual(portSet(f, cur, { untagged: '7' }), { untagged: [7] });
  assert.throws(() => portSet(f, cur, { pvid: '0' }));
  assert.deepEqual(systemSet(['name', 'location'], { name: 'a', location: '' }, { location: ' rack ' }), { location: 'rack' });
});

test('preview rows, countdown, refusals, paths', () => {
  assert.deepEqual(stepRow({ op: 'port', target: 'ether5', field: 'tagged', before: [10], after: [], critical: true }),
    { target: 'ether5', field: 'tagged', before: '10', after: 'none', critical: true });
  assert.equal(stepRow({ op: 'port', target: '1', field: 'enabled', before: true, after: false }).after, 'off');
  assert.equal(stepRow({ op: 'poe-cycle', target: 'ether1', field: 'poe', before: null, after: 'cycle' }).field, 'PoE power-cycle');
  assert.equal(secondsLeft({ deadline: 110.4 }, 100), 10);
  assert.equal(secondsLeft({}, 100), null);
  assert.equal(refusal({ status: 428, body: { error: 'type x', plan: { ack: 'x' } } }).plan.ack, 'x');
  assert.ok(refusal({ status: 409, body: { error: 'stale', plan: {} } }).stale);
  assert.equal(swPath('main', 'changes/1/confirm'), '/api/sw/devices/main/changes/1/confirm');
});

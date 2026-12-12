// The map's discovered overlay (ui/src/lib/overlay.js): new/conflicting edges between boxes the map has are drawn,
// confirmed ones are not (the hand-made link is there), the rest goes to the side list. Usage: node tests/map_overlay.test.mjs
import assert from 'node:assert/strict';
import { positions, nameIndex, mergeOverlays, short } from '../ui/src/lib/overlay.js';

const L = { hubs: [{ id: 'sw-core', x: 100, y: 50 }, { id: 'pve', x: 300, y: 50 }], badge: { id: 'inet', x: 200, y: 10 },
  guests: [{ id: 'nas', x: 310, y: 90 }] };
const pos = positions(L);
assert.deepEqual(Object.keys(pos).sort(), ['inet', 'nas', 'pve', 'sw-core']);
const names = nameIndex(pos, (id) => ({ pve: 'PVE1.lan' }[id] || ''));
assert.equal(names['pve1'], 'pve');
assert.equal(short('NAS.example.org'), 'nas');

const ov = { source: 'netmgmt', summary: {},
  edges: [
    { id: 'sw-core|pve', from: 'sw-core', to: 'pve', status: 'confirmed', evidence: [{ via: 'lldp' }] },
    { id: 'sw-core|host:pve1', from: 'sw-core', to: 'host:pve1', label: '5', status: 'new', evidence: [{ via: 'mac-table' }] },
    { id: 'sw-core|nas', from: 'sw-core', to: 'nas', label: '7', status: 'conflict', conflict: { why: 'the map puts nas on pve' },
      evidence: [{ via: 'lldp' }, { via: 'mac-table' }] },
    { id: 'sw-core|mac:02:00:00:00:00:01', from: 'sw-core', to: 'mac:02:00:00:00:00:01', label: '9', status: 'new', evidence: [] },
  ],
  nodes: [{ id: 'mac:02:00:00:00:00:01', label: '02:00:00:00:00:01', kind: 'host' }, { id: 'host:pve1', label: 'pve1', kind: 'host' }] };
const m = mergeOverlays([ov, null], pos, names);
assert.deepEqual(m.summary, { confirmed: 1, new: 2, conflict: 1 });
assert.deepEqual(m.lines.map((l) => [l.a, l.b, l.status]), [['sw-core', 'pve', 'new'], ['sw-core', 'nas', 'conflict']]);
assert.equal(m.lines[0].mx, 200);
assert.equal(m.conflicts[0].why, 'the map puts nas on pve');
assert.equal(m.conflicts[0].via, 'lldp, mac-table');
assert.deepEqual(m.offmap.map((e) => e.toName), ['02:00:00:00:00:01']);    // no box for it: listed
assert.deepEqual(m.nodes.map((n) => n.id), ['mac:02:00:00:00:00:01']);     // host:pve1 has a box (by name)
assert.deepEqual(mergeOverlays([], pos).lines, []);
console.log('map overlay: ok');

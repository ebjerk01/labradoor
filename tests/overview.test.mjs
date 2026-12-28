// The overview's numbers, order of alerts and last 24 hours (ui/src/shell/numbers.js). Usage: node tests/overview.test.mjs
import assert from 'node:assert/strict';
const { topKeys, topNumbers, togglePin, byNeed, lastDay, MAX_PINS } = await import('../ui/src/shell/numbers.js');

const k = (module, label, rank) => ({ module, label, rank });
const kpis = [k('a', 'x'), k('a', 'y', 2), k('b', 'x', 1), k('c', 'z', 1), ...Array.from({ length: 9 }, (_, i) => k('d', `n${i}`))];
assert.deepEqual(topKeys(kpis), ['b/x', 'c/z', 'a/y', 'a/x', 'd/n0', 'd/n1']);
assert.deepEqual(topKeys(kpis, null), topKeys(kpis), 'null = back to the default');
assert.deepEqual(topNumbers(kpis, ['d/n8', 'gone/away', 'a/x']).map((x) => x.label), ['n8', 'x'], 'your order; a number that is not there now is skipped');
assert.deepEqual(togglePin(kpis, undefined, 'b/x'), ['c/z', 'a/y', 'a/x', 'd/n0', 'd/n1'], 'the first star starts from what is shown');
assert.deepEqual(togglePin(kpis, ['a/x'], 'd/n3'), ['a/x', 'd/n3']);
assert.equal(togglePin(kpis, Array.from({ length: MAX_PINS }, (_, i) => `q/${i}`), 'a/x').length, MAX_PINS);
assert.deepEqual(topNumbers(kpis, []), []);

const a = (key, status, assignee, since) => ({ key, status, assignee, since });
assert.deepEqual(byNeed([a('w-old', 'warn', null, 1), a('w-mine', 'warn', 'me', 9), a('b-other', 'bad', 'kari', 1), a('b', 'bad', null, 5), a('b2', 'bad', null, 4)], 'me').map((x) => x.key),
  ['b-other', 'b2', 'b', 'w-mine', 'w-old']);

const NOW = 100 * 3600;
const day = lastDay([{ id: 1, first: NOW - 50 * 3600, resolved: null }, { id: 2, first: NOW - 1800, resolved: NOW - 60 }, { id: 3, first: NOW - 30 * 3600, resolved: NOW - 23.5 * 3600 }], NOW);
assert.equal(day.bars.length, 24);
assert.deepEqual([day.bars[0].n, day.bars[1].n, day.bars[23].n], [2, 1, 2]);
assert.deepEqual(day.events.map((e) => `${e.what}${e.r.id}`), ['over2', 'new2', 'over3']);
assert.deepEqual([day.began, day.ended], [1, 2]);
console.log('overview ok');

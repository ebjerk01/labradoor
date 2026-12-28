// Shared alert state in the browser (ui/src/shell/alert-state.js). Usage: node tests/alert_state.test.mjs  (exit 1 on failure)
import assert from 'node:assert/strict';
const { mergeAlerts, isQuiet, reportOf, alertKey } = await import('../ui/src/shell/alert-state.js');

const NOW = 1000;
const row = (key, x = {}) => ({ id: 1, module: 'mon', key, personal: false, first: 500, acked_by: null, snooze_until: null, assignee: null, note: null, ...x });
const al = (key, x = {}) => ({ module: 'mon', key, status: 'warn', title: key, ...x });
const one = (a, r, now = NOW) => mergeAlerts([a], r ? [r] : [], now)[0];

// what the gateway knows lands on the right alert
let a = one(al('disk'), row('disk', { acked_by: 'kari', acked_at: 900, assignee: 'ola', note: 'new disk ordered', note_by: 'kari' }));
assert.deepEqual([a.id, a.first, a.acked, a.assignee, a.note, a.noteBy, isQuiet(a)], [1, 500, { by: 'kari', at: 900 }, 'ola', 'new disk ordered', 'kari', true]);
assert.equal(isQuiet(one(al('disk'), row('cpu', { acked_by: 'kari' }))), false);
assert.equal(one(al('disk'), row('disk', { module: 'other' })).id, null);
// someone's own parcel and a shared alert with the same key are two things
assert.equal(one(al('p', { personal: true }), row('p')).id, null);
assert.equal(one(al('p', { personal: true }), row('p', { personal: true })).id, 1);
// a key the gateway clipped still matches
assert.equal(one(al(`a\nb${'x'.repeat(400)}`), row(`a b${'x'.repeat(197)}`)).id, 1);

// a snooze ends by itself; the module's own snooze counts too, and is marked as its own
assert.equal(isQuiet(one(al('d'), row('d', { snooze_until: NOW + 1, snooze_by: 'ola' }))), true);
assert.equal(isQuiet(one(al('d'), row('d', { snooze_until: NOW - 1, snooze_by: 'ola' }))), false);
a = one(al('d', { snoozed: { by: 'ola', until: null } }), null);
assert.deepEqual(a.snoozed, { by: 'ola', until: null, own: true });
// a module can't claim the gateway's fields (an id would act on another alert)
a = one(al('d', { id: 7, acked: { by: 'me' }, note: 'x', assignee: 'y' }), null);
assert.deepEqual([a.id, a.acked, a.note, a.assignee], [null, null, '', null]);
// the same key twice is one alert (lists are keyed by it)
assert.equal(mergeAlerts([al('d'), al('d')], [], NOW).length, 1);
assert.equal(alertKey(al('d')), alertKey(row('d')));

// reports: first everything, then only modules that changed, everything again when asked
const sent = {};
const lists = new Map([['mon', [al('disk', { since: 1, tile: 'x' })]], ['pbs', []]]);
assert.deepEqual(reportOf(lists, sent), { mon: [{ key: 'disk', status: 'warn', title: 'disk', detail: '', object: '', view: '' }], pbs: [] });
assert.equal(reportOf(lists, sent), null);
lists.set('mon', [al('disk', { detail: '91 %' })]);
assert.equal(reportOf(lists, sent), null, 'new wording waits for the next full report');
lists.set('mon', [al('disk', { status: 'bad' })]);
assert.deepEqual(Object.keys(reportOf(lists, sent)), ['mon']);
lists.delete('mon');   // did not load: says nothing, and what was sent stays valid
assert.equal(reportOf(lists, sent), null);
assert.deepEqual(Object.keys(reportOf(lists, sent, true)), ['pbs']);
lists.set('mon', [al('ok', { status: 'ok' }), al('p', { personal: true, partial: true })]);
assert.deepEqual(reportOf(lists, sent).mon.map((x) => [x.key, x.personal, x.partial]), [['p', true, true]]);
console.log('alert state ok');

// node --test modules/netmgmt/ui/netmgmt.test.mjs — the device list, inventory merge and the add-device form.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { merge, devStatus, objectId, problems, portLabels, portRows, deviceForm, deviceValues, formMissing, addressOk,
  whereTarget, whereRows, whereSub, neighbourText, seriesName, shortSha, backupText, diffLines, fwStatus, parseTargets } from './netmgmt.js';

test('where is: Ctrl-K target, rows, neighbour text', () => {
  assert.equal(whereTarget('where is nas'), 'nas');
  assert.equal(whereTarget('Where pve1.lan?'), 'pve1.lan');
  assert.equal(whereTarget('02:00:00:00:00:31'), '02:00:00:00:00:31');
  assert.equal(whereTarget('192.0.2.10'), '192.0.2.10');
  assert.equal(whereTarget('jellyfin'), null);                 // a plain word: no connector call per keystroke
  assert.equal(whereTarget('where '), null);
  const ans = { q: 'nas', results: [
    { device: 'crs', deviceName: 'sw-core', port: 'ether5', portLabel: 'nas', vlan: 10, mac: '02:00:00:00:00:31', ip: '192.0.2.10',
      via: 'mac-table', edge: true, last_seen: 1000 },
    { device: 'hp', port: '1', via: 'history', edge: false }] };
  const rows = whereRows(ans, [{ id: 'crs', name: 'sw-core', mapNode: 'crs328' }], 1600);
  assert.equal(rows[0].label, 'where is nas: sw-core port ether5 (nas)');
  assert.equal(rows[0].object, 'crs328');
  assert.equal(rows[0].status, 'ok');
  assert.match(rows[0].sub, /MAC table · vlan 10 · 02:00:00:00:00:31 · 192.0.2.10 · seen 10 min ago/);
  assert.equal(rows[1].object, undefined);
  assert.match(whereSub(ans.results[1]), /history.*uplink/);
  assert.equal(neighbourText({ neighbors: [{ sys_name: 'sw-b', port_id: '8', proto: 'lldp' }], macs: 3 }), 'sw-b 8 · 3 MACs');
  assert.equal(neighbourText({ neighbors: [], macs: 1 }), '1 MAC');
  assert.equal(neighbourText(null), '');
});

const devices = [{ id: 'crs', name: 'sw-core', mapNode: 'crs328', status: 'unknown', driver: 'routeros' },
  { id: 'hp', name: 'sw-desk', mapNode: '', status: 'unknown', driver: 'hp1810g' }];
const inv = { devices: [{ id: 'crs', model: 'CRS328', serial: 'S1', status: 'ok', portsUp: 5, portsTotal: 28 },
  { id: 'hp', status: 'error', error: 'unreachable' }] };

test('merge, status, objects and problems', () => {
  const rows = merge(devices, inv);
  assert.equal(rows[0].serial, 'S1');
  assert.equal(rows[0].status, 'ok');                  // the inventory's status wins over the list's
  assert.deepEqual(rows.map(devStatus), ['ok', 'bad']);
  assert.deepEqual(rows.map(objectId), ['crs328', 'sw-desk']);
  assert.deepEqual(problems(rows).map((p) => [p.key, p.object, p.detail]), [['netmgmt:hp', 'sw-desk', 'unreachable']]);
  assert.equal(devStatus({ status: 'busy' }), 'ok');    // someone else logged in is not a fault
  assert.deepEqual(merge(devices, null).length, 2);
});

test('port labels and rows', () => {
  assert.deepEqual(portLabels(['1=uplink', 'ether5: AP', 'junk']), { 1: 'uplink', ether5: 'AP' });
  const rows = portRows({ ports: [{ id: '2', index: 2, description: 'x', pvid: 10, tagged: [20] }, { id: '1', index: 1, pvid: 1 }] }, ['1=uplink']);
  assert.deepEqual(rows.map((r) => [r.id, r.label, r.vlan]), [['1', 'uplink', '1'], ['2', 'x', '10 +20']]);
});

const coll = [{ key: 'name', type: 'text', label: 'Name', required: true }, { key: 'site', type: 'text', label: 'Site' },
  { key: 'password', type: 'secret', label: 'Password' }, { key: 'community', type: 'secret', label: 'SNMP' },
  { key: 'use_https', type: 'bool', label: 'HTTPS', default: true }, { key: 'critical_ports', type: 'list', label: 'c', default: [] },
  { key: 'port_labels', type: 'list', label: 'p', default: [] }, { key: 'map_node', type: 'text', label: 'm' }];
const ros = { name: 'routeros', fields: [{ key: 'password', type: 'secret', required: true }, { key: 'use_https', type: 'bool', default: true }] };

test('the form follows the driver', () => {
  const form = deviceForm(ros, coll);
  assert.deepEqual(form.map((f) => f.key), ['name', 'site', 'password', 'use_https', 'community', 'critical_ports', 'port_labels', 'map_node']);
  assert.equal(form.find((f) => f.key === 'password').type, 'secret');
  const hp = deviceForm({ fields: [{ key: 'community' }] }, coll);
  assert.equal(hp.filter((f) => f.key === 'community').length, 1);
});

test('values for a new device and for an edit', () => {
  const form = deviceForm(ros, coll);
  const v = deviceValues(form, { name: 'sw', password: 'pw', critical_ports: 'ether1, ether2' }, { address: 'sw.lan', driver: 'routeros' });
  assert.deepEqual(v, { address: 'sw.lan', driver: 'routeros', name: 'sw', password: 'pw', use_https: true,
    critical_ports: ['ether1', 'ether2'], port_labels: [] });
  const item = { values: { address: 'sw.lan', driver: 'routeros', name: 'sw' }, set: { password: true } };
  assert.deepEqual(deviceValues(form, { site: 'rack' }, { address: 'sw.lan', driver: 'routeros', item }), { site: 'rack' });
  assert.deepEqual(formMissing(form, {}, item, 'sw.lan', 'routeros'), []);           // the password is set already
  assert.deepEqual(formMissing(form, {}, null, '', ''), ['address', 'driver', 'name', 'password']);
});

test('addresses', () => {
  for (const a of ['sw.lan', '192.0.2.1', '2001:db8::1', 'crs328']) assert.ok(addressOk(a), a);
  for (const a of ['http://sw', 'sw/x', 'a b', '']) assert.ok(!addressOk(a), a);
});

test('the manifest: owner-only writes and detect, admins read', () => {
  const m = JSON.parse(readFileSync(new URL('../manifest.json', import.meta.url), 'utf8'));
  const r = (method, path) => m.routes.find((x) => x.method === method && x.path === path);
  for (const p of ['/api/sw/devices/*/apply', '/api/sw/devices/*/changes/*/confirm', '/api/sw/devices/*/changes/*/revert', '/api/devices/_detect']) {
    assert.equal(r('POST', p).owner_only, true, p);
  }
  assert.equal(r('POST', '/api/sw/devices/*/plan').min, 'admin');
  assert.deepEqual(m.access.roles, ['owner', 'admin']);
  assert.equal(m.config.collections[0].key, 'devices');
  // no addresses or credentials in a manifest (docs/modules.md): the only IP is the connector's own
  assert.doesNotMatch(JSON.stringify(m).replace('http://127.0.0.1:8122', ''), /\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b/);
});

test('phase 3-5 helpers: backups, diffs, firmware, template targets, series names', () => {
  assert.equal(seriesName('crs328', 'ether5'), 'crs328:ether5');
  assert.equal(shortSha('0123456789abcdef'), '0123456789');
  const now = 100000;
  assert.match(backupText({ ok: true, at: now - 60, changedAt: now - 7200 }, now), /backed up 1 min ago · last change 2 h ago/);
  assert.match(backupText({ ok: false, at: now - 60, error: 'boom' }, now), /FAILED.*boom/);
  assert.match(backupText({ ok: false, supported: false, error: 'no export' }, now), /^no config export/);
  assert.equal(backupText(null), 'not backed up yet');
  assert.deepEqual(diffLines('--- a\n+++ b\n@@ -1 +1 @@\n-x\n+y\n z\n').map((l) => l.kind), ['hunk', 'hunk', 'hunk', 'del', 'add', '']);
  assert.equal(fwStatus({ current: '1', latest: '2', outdated: true }).s, 'warn');
  assert.equal(fwStatus({ current: '2', latest: '2', outdated: false }).s, 'ok');
  assert.equal(fwStatus({}).text, 'unknown');
  const rows = [{ id: 'crs328', name: 'sw-core' }, { id: 'hp1800', name: 'sw-desk' }];
  assert.deepEqual(parseTargets('sw-core: ether5, ether6; hp1800:3', rows).targets,
    [{ device: 'crs328', ports: ['ether5', 'ether6'] }, { device: 'hp1800', ports: ['3'] }]);
  assert.match(parseTargets('nope:1', rows).error, /no device/);
  assert.match(parseTargets('', rows).error, /targets/);
});

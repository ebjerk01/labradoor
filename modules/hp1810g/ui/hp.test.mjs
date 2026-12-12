// node --test modules/hp1810g/ui/hp.test.mjs — helpers on connector-shaped fixtures, plus the manifest rules.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { portLabels, portSet, grew, speedText, buildPorts, devices, uplinkPort, problems } from './hp.js';

const port = (n, o = {}) => ({ port: n, up: true, speed: 1000, duplex: 'full', rxBytes: 0, txBytes: 0, rxErr: 0, txErr: 0, macs: 1, ...o });
const d = { snmp: { ok: true }, web: { enabled: true, ok: true }, ports: [port(1, { macs: 20 }), port(2, { speed: 100 }), port(3, { up: false, speed: 0 }), port(4)] };

test('labels and port lists', () => {
  assert.deepEqual(portLabels(['1=uplink', ' 4 : media-host ', 'junk', '=x']), { 1: 'uplink', 4: 'media-host' });
  assert.deepEqual([...portSet(['1', 4, ' 2 ', 'x'])], [1, 4, 2]);
  assert.deepEqual(portLabels(null), {});
});

test('counter growth handles the 32-bit wrap and resets', () => {
  assert.equal(grew(150, 100), 50);
  assert.equal(grew(10, 2 ** 32 - 10), 20);
  assert.equal(grew(5, 3_000_000_000 - 2 ** 31), 0);  // went far back: a reset, not a wrap
  assert.equal(grew(5, null), 0);
});

test('speed text', () => {
  assert.deepEqual([port(1), port(1, { speed: 100, duplex: 'half' }), port(1, { up: false }), port(1, { speed: 0 })].map(speedText),
    ['1G', '100M half', 'down', 'up']);
});

test('buildPorts computes rates, error growth and labels', () => {
  const a = buildPorts({ ports: [port(1, { rxBytes: 1000, txBytes: 0, rxErr: 2 })] }, {}, 100, { 1: 'uplink' });
  assert.equal(a.ports[0].label, 'uplink');
  assert.equal(a.ports[0].rxRate, 0);
  const b = buildPorts({ ports: [port(1, { rxBytes: 3000, txBytes: 500, rxErr: 5 })] }, a.next, 110);
  assert.equal(b.ports[0].rxRate, 200);
  assert.equal(b.ports[0].txRate, 50);
  assert.equal(b.ports[0].errGrowth, 3);
  const c = buildPorts({ ports: [port(1, { rxBytes: 3000, txBytes: 500, rxErr: 5 })] }, b.next, 120);
  assert.equal(c.ports[0].errGrowth, 3, 'growth counts since the page opened');
});

test('devices match UniFi clients and the uplink is the busiest port', () => {
  const rows = devices([{ mac: '02:00:00:00:00:01', port: 4 }, { mac: '02:00:00:00:00:02', port: 1 }],
    { clients: [{ mac: '02:00:00:00:00:01', name: 'media', ip: '192.0.2.5', online: true }] });
  assert.deepEqual(rows[0], { mac: '02:00:00:00:00:01', port: 4, name: 'media', ip: '192.0.2.5', vendor: '', online: true, object: 'client:02:00:00:00:00:01' });
  assert.equal(rows[1].object, null);
  assert.equal(devices([{ mac: 'x', port: 1 }], null)[0].name, '');
  assert.equal(uplinkPort(d.ports), 1);
  assert.equal(uplinkPort([port(1), port(2)]), null);
});

test('problems: critical ports down, slow links, half duplex, errors, snmp/web, ignore list', () => {
  assert.deepEqual(problems(d).map((p) => p.key), ['hp1810g:slow:2']);
  assert.deepEqual(problems(d, { critical_ports: ['3'] }).map((p) => [p.key, p.status]), [['hp1810g:slow:2', 'warn'], ['hp1810g:down:3', 'bad']]);
  assert.deepEqual(problems(d, { slow_warn: false, ignore_ports: [3] }), []);
  const half = { ...d, ports: [port(4, { speed: 1000, duplex: 'half', errGrowth: 2 })] };
  assert.deepEqual(problems(half).map((p) => p.key), ['hp1810g:half:4', 'hp1810g:err:4']);
  assert.equal(problems({ ...d, ports: [], snmp: { ok: false, error: 'x' } })[0].status, 'bad');
  assert.equal(problems({ ...d, ports: [], web: { enabled: true, error: 'refused' } })[0].key, 'hp1810g:web');
  assert.deepEqual(problems({ ...d, ports: [], web: { enabled: false, error: 'refused' } }), []);
});

test('manifest: writes owner-only via the switch API, no installation values, connector config', () => {
  const m = JSON.parse(readFileSync(new URL('../manifest.json', import.meta.url), 'utf8'));
  assert.equal(m.manifest, 2);
  for (const r of m.routes.filter((x) => x.method !== 'GET')) {
    assert.ok(r.path.startsWith('/api/sw/devices/'), `${r.path}: writes only through the shared switch layer`);
    assert.ok(r.owner_only || r.path.endsWith('/plan'), `${r.path} must be owner-only`);
    assert.ok(r.label, `${r.path} needs a label`);
  }
  assert.ok(!/\b\d+\.\d+\.\d+\.\d+\b/.test(JSON.stringify({ ...m, backend: null })), 'no IP addresses in the manifest');
  assert.deepEqual(m.connector, {});
  assert.match(m.backend.url, /^http:\/\/127\.0\.0\.1:\d+$/);
  const f = Object.fromEntries(m.config.fields.map((x) => [x.key, x]));
  assert.equal(f.community.type, 'secret');
  assert.equal(f.password.type, 'secret');
  assert.ok(!f.password.required, 'the factory default is no password');
});

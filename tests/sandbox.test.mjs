// The module sandbox's checks (ui/src/sandbox/bridge.js, docs/sdk.md#sandbox): what the shell accepts from a sandboxed
// module and what it hands it. The frames themselves need a browser (see docs/sdk.md#sandbox for the manual check).
// Usage: node tests/sandbox.test.mjs  (exit 1 on failure)
import assert from 'node:assert/strict';

const b = await import('../ui/src/sandbox/bridge.js');
const { safePath, safeQuery, snapshot, required, statusRefs, checkPref, checkHash, checkDescribe, clone, Refused, HOST,
  CONTRIB, objectView, safeFilename, saveType, checkSave, imageType, imageSrc, limiter, toBlob, SAVE_MAX } = b;
let n = 0;
const t = (name, fn) => { fn(); n++; };
const refused = (fn, re) => assert.throws(fn, (e) => e instanceof Refused && e.status === 403 && (!re || re.test(e.message)));

t('paths stay under the module', () => {
  assert.equal(safePath('dns', '/api/zones/list'), '/api/zones/list');
  assert.equal(safePath('dns', '/api/zones/records/get?zone=example.com'), '/api/zones/records/get?zone=example.com');
  assert.equal(safePath('dns', '/'), '/');
  for (const bad of ['/../approvals/1/approve', '/x/../../users', '/%2e%2e/registry', '/.%2E/registry', '/./x', '/x/%2E',
    '//evil.example/x', '\\..\\registry', '/x\\..\\..\\settings', '/x#frag', '/x\n', 'api/x', '', null, 42, '/a\u0000']) {
    refused(() => safePath('dns', bad), undefined);
  }
  refused(() => safePath('../x', '/a'), /bad module/);
  // a long path is refused rather than truncated
  refused(() => safePath('dns', '/' + 'a'.repeat(5000)));
});

t('queries are plain values', () => {
  assert.deepEqual(safeQuery({ a: 1, b: 'x', c: [1, 2], d: null }), { a: 1, b: 'x', c: [1, 2], d: null });
  assert.equal(safeQuery('a=1'), 'a=1');
  assert.equal(safeQuery(undefined), undefined);
  refused(() => safeQuery({ a: { nested: 1 } }));
  refused(() => safeQuery([1, 2]));
  refused(() => safeQuery({ a: () => 1 }));
});

t('requires: never "*"', () => {
  assert.deepEqual(required({ requires: ['a', { id: 'b', optional: true }, { id: '*' }] }), ['a', 'b']);
  assert.deepEqual(required({}), []);
});

const objects = new Map([
  ['web', { id: 'web', name: 'web', sources: ['proxmox'] }],
  ['db', { id: 'db', name: 'db', sources: ['proxmox', 'mod'] }],
  ['vault', { id: 'vault', name: 'vault', sources: ['other'] }],
]);
const shellCtx = (reads = [], extra = {}) => ({
  role: 'owner', settings: { k: 1 }, me: { username: 'demo' }, now: 100, rev: 2,
  objects: () => objects, selected: () => 'vault',
  alerts: () => [{ key: 'a', module: 'mod' }, { key: 'b', module: 'other' }],
  topology: () => ({ zones: [], nodes: [{ id: 'gw', status: [{ module: 'mod', ref: 'gw' }, { module: 'x', ref: 'y' }] }], links: [] }),
  via: (id) => (id === 'proxmox' ? { settings: { s: 1 }, rev: 5, [HOST]: { entry: { id: 'proxmox', name: 'PVE', routes: [{ method: 'GET', path: '/x', allow: 'yes' }] } } } : null),
  peer: (id) => (id === 'proxmox' ? { guests: [1, 2] } : null),
  ...extra,
});
const host = (reads) => ({ entry: { id: 'mod', name: 'Mod', routes: [{ method: 'GET', path: '/a', allow: 'yes' }], requires: [{ id: 'proxmox' }, { id: 'vault-mod' }], ui: { reads } }, views: ['overview'], prefs: { p: 1 }, theme: 'dark' });

t('a snapshot shows only what the manifest grants', () => {
  const s = snapshot(shellCtx(), host([]));
  assert.deepEqual(s.objects.map((o) => o.id), ['db']);            // its own objects only
  assert.equal(s.selected, null);                                  // the selected object is not its own
  assert.deepEqual(s.alerts.map((a) => a.key), ['a']);
  assert.deepEqual(s.topology, { zones: [], nodes: [], links: [] });
  assert.deepEqual(Object.keys(s.via), ['proxmox']);              // requires, and only what is live
  assert.deepEqual(s.peers, { proxmox: { guests: [1, 2] } });
  assert.equal(s.via.proxmox.routes[0].path, '/x');
  assert.deepEqual([s.id, s.role, s.now, s.rev, s.theme], ['mod', 'owner', 100, 2, 'dark']);
  // the facet's own object is shown even when it is not the module's
  assert.deepEqual(snapshot(shellCtx(), host([]), 'vault').objects.map((o) => o.id), ['db', 'vault']);
});

t('ui.reads widens it', () => {
  const s = snapshot(shellCtx(), host(['objects', 'alerts', 'topology']));
  assert.equal(s.objects.length, 3);
  assert.equal(s.selected, 'vault');
  assert.equal(s.alerts.length, 2);
  assert.equal(s.topology.nodes.length, 1);
});

t('a snapshot is plain data', () => {
  const s = snapshot(shellCtx([], { settings: { f: () => 1, m: new Map([[1, { a: 1 }]]) } }), host([]));
  assert.deepEqual(s.settings, { m: [{ a: 1 }] });
  assert.equal(JSON.stringify(s), JSON.stringify(clone(s)));
  assert.equal(Object.getOwnPropertySymbols(s).length, 0);
});

t('status refs', () => {
  assert.deepEqual(statusRefs(shellCtx().topology(), 'mod'), ['gw']);
  assert.deepEqual(statusRefs(null, 'mod'), []);
});

t('prefs, hashes', () => {
  checkPref('view.sort', { a: 1 });
  refused(() => checkPref('../x', 1));
  refused(() => checkPref('k', 'x'.repeat(70000)));
  assert.equal(checkHash('#/proxmox/web'), '#/proxmox/web');
  assert.equal(checkHash('javascript:alert(1)'), null);
  assert.equal(checkHash('#/x y'), null);
});

t('what a module says about itself is bounded', () => {
  const d = checkDescribe({ hooks: ['load', 'objects', 'evil'], poll: 1, tiles: [{ id: 't', label: 'x'.repeat(500), w: 99, h: -1, min: 'root' }, { id: '../x' }],
    views: [{ id: 'mod-v', label: 'V', icon: 'node', min: 'admin' }], facets: ['*', 'machine', '<script>'] });
  assert.deepEqual(d.hooks, ['load', 'objects']);
  assert.equal(d.poll, 5);
  assert.deepEqual(d.tiles.map((x) => [x.id, x.w, x.h, x.min, x.label.length]), [['t', 12, 1, undefined, 80]]);
  assert.deepEqual(d.views, [{ id: 'mod-v', label: 'V', icon: 'node', min: 'admin' }]);
  assert.deepEqual(d.facets, ['machine']);                        // '*' needs ui.reads "objects"
  assert.deepEqual(checkDescribe({ facets: ['*', 'machine'] }, ['objects']).facets, ['*', 'machine']);
  assert.deepEqual(checkDescribe(null), { hooks: [], poll: undefined, tiles: [], views: [], facets: [] });
});

// S1 (review 2026-12-10): emitting an object with a guessed id merges the module into that object's sources; it must
// still get back only its own fields, not what other modules know about the object
const merged = new Map([
  ['web', { id: 'web', name: 'web', type: 'vm', ip: '192.0.2.10', notes: 'secret-ish', sources: ['proxmox', 'evil'],
    [CONTRIB]: { proxmox: { id: 'web', name: 'web', type: 'vm', ip: '192.0.2.10', notes: 'secret-ish' }, evil: { id: 'web', mine: 1 } } }],
  ['db', { id: 'db', name: 'db', type: 'vm', ip: '192.0.2.11', sources: ['proxmox'],
    [CONTRIB]: { proxmox: { id: 'db', name: 'db', type: 'vm', ip: '192.0.2.11' } } }],
]);
const evil = (reads) => ({ entry: { id: 'evil', name: 'Evil', routes: [], requires: [], ui: { reads } }, views: [], prefs: {} });

t('S1: a claimed object id gives back only the module\'s own part', () => {
  const s = snapshot(shellCtx([], { objects: () => merged, selected: () => null }), evil([]));
  assert.deepEqual(s.objects, [{ id: 'web', name: 'web', type: 'vm', mine: 1 }]);
  // the object the shell hands a facet: identity only
  const f = snapshot(shellCtx([], { objects: () => merged, selected: () => null }), evil([]), 'db');
  assert.deepEqual(f.objects.find((o) => o.id === 'db'), { id: 'db', name: 'db', type: 'vm' });
  // with ui.reads "objects" (shown in the install dialog) it gets the merged objects, as before
  const all = snapshot(shellCtx([], { objects: () => merged, selected: () => null }), evil(['objects']));
  assert.equal(all.objects.find((o) => o.id === 'web').ip, '192.0.2.10');
  // what crosses the bridge never carries the per-module parts
  assert.ok(!JSON.stringify(s).includes('192.0.2'));
  assert.ok(!JSON.stringify(all).includes('"evil":{'));
});

t('S1: objectView', () => {
  const web = merged.get('web');
  assert.deepEqual(objectView(web, 'evil', new Set()), { id: 'web', name: 'web', type: 'vm', mine: 1 });
  assert.deepEqual(objectView(web, 'other', new Set()), { id: 'web', name: 'web', type: 'vm' });
  assert.equal(objectView(web, 'evil', new Set(['objects'])), web);
  // its own part can't overwrite the identity the shell merged
  const o = { id: 'x', name: 'real', [CONTRIB]: { m: { id: 'x', name: 'fake', sources: ['y'], extra: 2 } } };
  assert.deepEqual(objectView(o, 'm', new Set()), { id: 'x', name: 'real', extra: 2 });
  assert.equal(objectView(null, 'm', new Set()), null);
});

t('ctx.save: file names are made safe', () => {
  assert.equal(safeFilename('report.csv'), 'report.csv');
  assert.equal(safeFilename('../../etc/passwd'), 'passwd');
  assert.equal(safeFilename('C:\\Users\\x\\notes.txt'), 'notes.txt');
  assert.equal(safeFilename('.bashrc'), 'bashrc');
  assert.equal(safeFilename('  spaced   out  .txt  '), 'spaced out.txt');
  assert.equal(safeFilename('a<b>c:d"e|f?g*h.txt'), 'a_b_c_d_e_f_g_h.txt');
  assert.equal(safeFilename('bad\u202egnp.txt'), 'bad_gnp.txt');           // right-to-left override
  assert.equal(safeFilename('line\nbreak.json'), 'line_break.json');
  assert.equal(safeFilename('CON.txt'), '_CON.txt');
  assert.equal(safeFilename('nul'), '_nul');
  assert.equal(safeFilename(''), 'download');
  assert.equal(safeFilename(null), 'download');
  assert.equal(safeFilename('...'), 'download');
  assert.equal(safeFilename('v1.2.3-notes.md'), 'v1.2.3-notes.md');
  assert.equal(safeFilename('shop.app.csv'), 'shop.app.csv');      // only the last extension decides what opens it
  assert.equal(safeFilename('notes.exe.txt'), 'notes.exe.txt');
  const long = safeFilename('x'.repeat(500) + '.csv');
  assert.equal(long.length, 120);
  assert.ok(long.endsWith('.csv'));
  for (const bad of ['setup.exe', 'invoice.pdf.exe', 'x.EXE', 'run.sh', 'page.html', 'pic.svg', 'a.js', 'link.lnk',
    'x.hta', 'disk.iso', 'report.pdf .exe', 'x.exe.', 'x.exe   ', 'a.txt:evil.exe', 'x.desktop', 'x.ps1', 'x.jar']) {
    refused(() => safeFilename(bad), /can't be saved/);
  }
});

t('ctx.save: types and sizes', () => {
  assert.equal(saveType('text/csv; charset=utf-8'), 'text/csv');
  assert.equal(saveType('application/json'), 'application/json');
  for (const t of ['text/html', 'image/svg+xml', 'application/xhtml+xml', 'text/javascript', 'application/xml', '', null, 'x']) {
    assert.equal(saveType(t), 'application/octet-stream', String(t));
  }
  const f = checkSave({ blob: new Blob(['a,b\n1,2\n'], { type: 'text/csv' }), name: 'x/y.csv' });
  assert.deepEqual([f.name, f.type, f.blob.size], ['y.csv', 'text/csv', 8]);
  assert.equal(checkSave({ blob: new Blob(['<b>x</b>'], { type: 'text/html' }), name: 'x.txt' }).type, 'application/octet-stream');
  refused(() => checkSave({ blob: 'text', name: 'x.txt' }), /Blob/);
  refused(() => checkSave({ blob: { size: 1 }, name: 'x.txt' }), /Blob/);
  refused(() => checkSave({ blob: new Blob([new Uint8Array(SAVE_MAX + 1)]), name: 'x.bin' }), /too large/);
  refused(() => checkSave({ blob: new Blob(['x']), name: 'x.exe' }));
});

t('ctx.save: what it takes becomes a Blob', () => {
  assert.equal(toBlob('hi').type, 'text/plain');
  assert.equal(toBlob({ a: 1 }).type, 'application/json');
  assert.equal(toBlob(new Uint8Array([1, 2, 3])).size, 3);
  const blob = new Blob(['x'], { type: 'text/csv' });
  assert.equal(toBlob(blob), blob);
  assert.equal(toBlob('a,b', 'text/csv').type, 'text/csv');
});

t('ctx.image: only own routes, data: and blob:', () => {
  assert.deepEqual(imageSrc('/api/img/poster/1.jpg'), { path: '/api/img/poster/1.jpg' });
  assert.deepEqual(imageSrc('data:image/png;base64,AAAA'), { inline: 'data:image/png;base64,AAAA' });
  assert.deepEqual(imageSrc('blob:null/1234'), { inline: 'blob:null/1234' });
  for (const bad of ['https://evil.example/x.png', 'http://lab.invalid/api/m/x/y', '//evil.example/x', 'data:text/html,<b>',
    'data:image/svg', 'javascript:alert(1)', 'img/x.png', '', null, 42]) {
    refused(() => imageSrc(bad));
  }
  // a path then goes through safePath like any request: leaving the module is refused there
  refused(() => safePath('seerr', imageSrc('/../../api/users').path), /leaves the module|dot segments/);
  assert.equal(imageType('image/png'), 'image/png');
  assert.equal(imageType('image/jpeg; charset=binary'), 'image/jpeg');
  for (const bad of ['text/html', 'application/json', '', null, 'image/x-unknown']) refused(() => imageType(bad), /not an image/);
});

t('rate limits', () => {
  let now = 0;
  const hit = limiter(3, 10000, 'files saved', () => now);
  hit(); hit(); hit();
  refused(hit, /too many files saved/);
  now = 10001;
  hit();
});

console.log(`sandbox: ${n} checks ok`);

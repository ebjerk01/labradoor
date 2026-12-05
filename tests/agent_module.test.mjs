// The module `agent` (optional AI agent add-on, docs/agent.md): its manifest stays read-only, its logic turns whatever
// the status page says into safe, fixed shapes, and it builds as a package against the shell's ABI.
// Usage: node tests/agent_module.test.mjs (after npm run build, like tests/module_abi.test.mjs)
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { normalize, guestOf, objectId, vmState, problems, aiLine, modeLine, uptimeText, EXTRAS, CONFIGURE }
  from '../modules/agent/ui/logic.js';

const root = fileURLToPath(new URL('..', import.meta.url));

// 1. the manifest: one GET, no writes, no connector, no delegation, nothing about one installation
const m = JSON.parse(readFileSync(path.join(root, 'modules/agent/manifest.json'), 'utf8'));
assert.equal(m.manifest, 2);
assert.equal(m.id, 'agent');
assert.deepEqual(m.routes.map((r) => `${r.method} ${r.path}`), ['GET /api/status']);
assert.ok(!('connector' in m) && !('delegate' in m) && !('guest_safe' in m), 'no connector, no delegation');
assert.ok(!m.backend.auth, 'its own backend: the gateway signs X-Lab-Auth, no shared credential');
assert.deepEqual(m.requires, [{ id: 'proxmox', optional: true }]);
const url = m.config.fields.find((f) => f.key === 'url');
assert.ok(url.required && !('default' in url), 'no address in the manifest: not set up until an installation gives one');
assert.ok(!/\d+\.\d+\.\d+\.\d+/.test(JSON.stringify(m)), 'no IP address in the manifest');

// 2. normalize: only known fields in known shapes reach the UI
const full = { ok: true, host: 'labradoor-agent', vmid: 200, uptime: 7200, auth: 'subscription', mode: 'guarded', proxmox: 'pool',
  ai: [{ id: 'claude', version: '2.1.326', primary: true }, { id: 'codex', version: '0.164.0', primary: false }],
  safeguards: ['destructive', 'exposure', 'secrets'], extras: ['app', 'advisor', 'problemlog', 'labradoor'],
  app: { enabled: true, running: true, name: 'homelab' }, at: 1 };
const d = { ...normalize(full), up: true };
assert.equal(aiLine(d), 'Claude Code (works) + Codex');
assert.equal(modeLine(d), 'guarded');
assert.deepEqual(problems(d, null), []);
const junk = normalize({ host: 7, vmid: '200', mode: 'root', ai: [{ id: 'evil', version: 'x' }, null, { id: 'codex', version: 9 }],
  safeguards: ['destructive', 'made-up', 3], extras: 'app', proxmox: 'all', auth: 'none', app: 'yes' });
assert.deepEqual(junk, { host: '', vmid: null, uptime: null, ai: [{ id: 'codex', name: 'Codex', version: '', primary: false }],
  auth: 'subscription', mode: 'guarded', safeguards: ['destructive'], proxmox: 'pool', extras: [],
  app: { enabled: false, running: false, name: 'homelab' } });
assert.deepEqual(normalize(null).ai, []);
assert.equal(aiLine({ ...normalize({ ai: [{ id: 'codex', primary: true }] }) }), 'Codex');
assert.equal(modeLine(normalize({ mode: 'readonly', proxmox: 'readonly' })), 'read-only · Proxmox read-only');

// 3. the VM: Proxmox knows it by VMID first, then by name; its object id is the guest's name (objects merge by name)
const pve = { resources: [{ type: 'node', node: 'pve' }, { type: 'qemu', vmid: 200, name: 'agent-vm', status: 'running' },
  { type: 'qemu', vmid: 201, name: 'labradoor-agent', status: 'stopped' }] };
assert.equal(guestOf(d, pve).vmid, 200);
assert.equal(objectId(d, pve), 'agent-vm');
assert.equal(objectId(d, null), 'labradoor-agent');
assert.equal(objectId({ ...d, vmid: null }, pve), 'labradoor-agent');
assert.equal(objectId(normalize(null), null), 'agent');
assert.deepEqual(vmState(d, pve), { status: 'ok', text: 'running' });

// 4. down: stopped on purpose is quiet, unreachable while running is an alert; a failed load still has data to show
const down = { ...normalize(null), up: false, error: 'HTTP 502', vmid: 201 };
assert.deepEqual(vmState(down, pve), { status: 'off', text: 'stopped' });
assert.deepEqual(problems(down, pve), []);
const lost = { ...down, vmid: 200 };
assert.equal(vmState(lost, pve).status, 'bad');
assert.deepEqual(problems(lost, pve).map((p) => p.key), ['agent:down']);
assert.equal(problems(lost, pve)[0].object, 'agent-vm');
assert.equal(vmState(down, null).text, 'unreachable');

// 5. alerts: the app connection down, mode full, no AI
assert.deepEqual(problems({ ...d, app: { enabled: true, running: false, name: 'x' } }, null).map((p) => p.key), ['agent:app']);
assert.deepEqual(problems({ ...d, mode: 'full' }, null).map((p) => p.key), ['agent:full']);
assert.deepEqual(problems({ ...d, ai: [] }, null).map((p) => p.key), ['agent:noai']);
assert.ok(problems({ ...d, mode: 'full' }, null)[0].detail.includes(CONFIGURE));
assert.deepEqual([uptimeText(null), uptimeText(30), uptimeText(7200), uptimeText(200000)], ['–', '1m', '2h', '2d']);

// 6. every extra the installer knows has a label here (tools/agent/features/<name>/)
for (const f of ['app', 'advisor', 'designer', 'problemlog', 'notesgit', 'uplink', 'labradoor']) {
  assert.ok(EXTRAS[f], `extra ${f} has a label`);
  assert.ok(existsSync(path.join(root, 'tools/agent/features', f, 'feature.conf')), `extra ${f} exists in the installer`);
}

// 7. the UI never builds a link from the backend's answer: the only href is the owner's setting, through safeUrl
const view = readFileSync(path.join(root, 'modules/agent/ui/AgentView.svelte'), 'utf8');
assert.deepEqual(view.match(/href=\{[^}]*\}/g), ['href={appUrl}']);
assert.ok(view.includes("safeUrl(ctx.settings?.app_url || 'https://claude.ai/code')") && view.includes('rel="noopener noreferrer"'));
assert.ok(!/\{@html/.test(view), 'no raw HTML');

// 8. it builds as a package of its own and imports only what the shell provides (so it can ship from a catalog too)
if (existsSync(path.join(root, 'ui/dist/abi.json'))) {
  const abi = JSON.parse(readFileSync(path.join(root, 'ui/dist/abi.json'), 'utf8'));
  const tmp = mkdtempSync(path.join(tmpdir(), 'lab-agent-'));
  try {
    const out = path.join(tmp, 'agent');
    execFileSync(path.join(root, 'node_modules', '.bin', 'vite'), ['build', '-c', 'vite.module.config.js'],
      { cwd: root, env: { ...process.env, LAB_MODULE_ID: 'agent', LAB_MODULE_OUT: out }, stdio: 'pipe' });
    const imports = JSON.parse(readFileSync(path.join(out, 'imports.json'), 'utf8'));
    const code = readFileSync(path.join(out, 'ui.js'), 'utf8');
    for (const [spec, names] of Object.entries(imports)) {
      assert.ok(abi.specifiers[spec], `agent imports ${spec}, which the shell does not provide`);
      const missing = names.filter((n) => n !== '*' && !abi.specifiers[spec].exports.includes(n));
      assert.deepEqual(missing, [], `agent: ${spec} does not export ${missing.join(', ')}`);
    }
    assert.ok(!code.includes('lab.svelte.js') && !/from\s*["']\.{1,2}\//.test(code), 'one file, never the shell state');
  } finally {
    rmSync(tmp, { recursive: true, force: true });
  }
} else {
  console.log('agent module: package build skipped (no ui/dist: run npm run build first)');
}
console.log('agent module ok');

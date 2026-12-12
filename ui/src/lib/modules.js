// Every module's UI half is its own chunk, loaded when the gateway's registry says this user has the module
// (/api/registry) — a guest downloads only their few modules, and a deploy that changes one module only invalidates
// that module's chunk in the browser cache. Code is not secret, data is.
//   * bundled modules (shipped in the release): modules/<id>/ui/index.js, compiled into this build (virtual:lab-modules,
//     ui/vite-abi.js);
//   * installed modules (from a signed catalog, docs/catalog.md): a prebuilt ES module the gateway serves at
//     /modules/<id>/<version>/ui.js (registry entry `bundle`). Its `svelte` and `$lab/…` imports resolve through the
//     import map in index.html to this build's own chunks (one svelte runtime, one SDK).
//   * sandboxed modules (registry entry `sandbox`: every third-party installed module; docs/sdk.md#sandbox): either
//     kind, but run in frames of their own origin; what the shell gets is a stand-in (ui/src/sandbox/host.svelte.js).
import bundled from 'virtual:lab-modules';
import { sandboxUi } from '../sandbox/host.svelte.js';

export const knownModules = Object.keys(bundled);

// where a registry entry's UI comes from: its installed bundle URL, else the bundled chunk ('' = none in this build);
// a change of sandboxing reloads it too
export const uiSource = (m) => {
  const src = m.bundle || (bundled[m.id] ? 'bundled' : '');
  return src && m.sandbox ? `sandbox:${src}` : src;
};

// {id: ui object} for the given registry entries ({id, bundle?}; a bare id = bundled); a module whose code fails to
// load (or whose bundle exports another id) is left out (logged)
export async function loadUi(entries) {
  const out = {};
  await Promise.all(entries.map((e) => (typeof e === 'string' ? { id: e } : e)).map(async (e) => {
    const { id, bundle } = e;
    if (e.sandbox) {
      if (!bundle && !bundled[id]) return;
      try { out[id] = await sandboxUi(e); } catch (err) { console.error(`module ${id}: sandboxed UI failed to start`, err); }
      return;
    }
    const load = bundle ? () => import(/* @vite-ignore */ bundle) : bundled[id];
    if (!load) return;
    try {
      const m = (await load()).default;
      if (m && m.id === id) out[id] = m;
      else console.error(`module ${id}: its UI says it is ${m?.id ?? 'nothing'}`);
    } catch (e) { console.error(`module ${id}: UI failed to load`, e); }
  }));
  return out;
}

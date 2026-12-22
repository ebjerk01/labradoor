# Changelog

What changed in each Labradoor release. Versions follow [semver](https://semver.org/); modules carry their own
versions (shown in Settings → `~/modules`).

## Unreleased

### Fixed

- `lab-admin keygen` writes the key file 0640 group `lab` whatever the caller's umask (`pct exec` passes the host's;
  with 077 the gateway couldn't read it). An unreadable key is now a 503 that names the file and the fix instead of an
  unhandled 500, and `lab-admin modules` flags it as `KEY UNREADABLE` (#28).
- Installer: Ctrl-C or a dropped session after Labradoor is installed (at the last questions) now says to run the
  installer again to finish, not that the container was left for a look (#31). The Debian template download says its
  size.
- docs/install.md uses the GitHub release URLs instead of `RELEASE-SERVER` placeholders (#30), and says how to let
  `local` hold containers on Proxmox installed over Debian (#32).
- docs/modules.md: where `keygen` puts the key and that it prints it once, that `lab-admin config` does not run the
  connection test, and a minimal own backend, `sdk/python/example_backend.py` (#32).

## 0.2.0 (2026-12-11)

### New

- **Demo mode** (#24): `python3 -m lab --demo` runs the gateway with sample data for the community modules, no
  backends, no login and a throwaway database; a bar switches between owner, admin and guest. It refuses to start on
  a real installation and can only be turned on from the command line. See [docs/demo.md](docs/demo.md).
- **Sandboxed module UIs** (#26): a module installed from a catalog whose package is not signed with the core's
  release key runs its UI in opaque-origin frames (`sandbox="allow-scripts"`, `connect-src 'none'`) and reaches the
  shell only through a checked bridge: its own routes and the modules in `requires`, shell-wide data only as its
  manifest's new `ui.reads` grants. Root can exempt one publisher of their own (`lab-admin publisher
  allow-unsandboxed NAME`); `LAB_SANDBOX_ALL=1` sandboxes every module for testing. See
  [docs/sdk.md](docs/sdk.md#sandbox).
- **SDK**: `ctx.save(data, filename, type?)` offers the viewer a file and `ctx.image(path)` shows an image from the
  module's backend; both work in the page and sandboxed, with checked names, types and sizes.
- **Network devices**: the `netmgmt` module manages any number of switches through one connector (MikroTik RouterOS,
  HP ProCurve 1800/1810G, Cisco SG300 skeleton): inventory, LLDP neighbours and MAC tables as a map overlay,
  "where is" a MAC/IP/host (also in Ctrl-K), port metrics at `/metrics/m/netmgmt`, and owner-only changes with a
  preview, a critical-port guard and a rollback timer. A shared switch layer (`sdk/python/labswitch`) makes adding a
  brand one driver. See [docs/netmgmt.md](docs/netmgmt.md) and [docs/switches.md](docs/switches.md).
- New module `hp1810g` (HP ProCurve 1810G web-managed switch); `mikrotik` now goes through a connector with the
  shared switch pages.
- **Config collections**: a module's `config` can hold repeated groups (a list of devices, each with its own sealed
  secrets), edited in Settings or with `lab-admin config ID KEY add|edit|remove`, and read by the UI with
  `ctx.collection(key)` (owner only).
- Gateway: `backend.metrics` passes a connector's `/metrics` on at `/metrics/m/<id>`; `connector.topology` hands a
  connector the map; modules can draw an overlay on the map; a connector's `X-Lab-Audit` detail lands in the audit log.
- `authentik` 3.0.0: runs through its own connector, which refuses changes to protected accounts, groups and
  applications for everyone, the owner too (its own service account, superusers, service accounts, RBAC role
  holders, and the installation's `protected_users/groups/apps` lists); apps and events tabs; recovery links and
  recovery e-mails; no deletes.
- `dns` 2.3.0: export a zone as CSV; setting `lan_resolver` for the stats note. `unifi`: local DNS records.
  `ad`: fails over to the next domain controller.

### Changed

- The manifest has a new top-level key `ui` (`reads`, `sandbox`). A 0.1.0 core refuses manifests that use it: give
  such a module `"min_core": "0.2.0"`.
- `deploy/install.sh` installs a release whose version is newer than the live one even when its history does not
  contain the live commit (official releases are built from the public history, #29); a refused install now says
  that `LAB_DEPLOY_ANY=1` installs it anyway.
- The map's topology file survives updates: a real map is never replaced by the example one.
- The installer passes `--yes` when you choose to trust the Labradoor module publisher.

### Security

- Sandbox review findings fixed before release: a sandboxed module without `ui.reads: ["objects"]` gets back only
  the fields it emitted itself for an object (plus its identity), also for facets and object actions, and can't
  overwrite another module's fields; facets for every object need `ui.reads: ["objects"]`; `ctx.confirm`, `ctx.ask`
  and links need a recent click and are rate-limited. Residual risks are listed in
  [docs/sdk.md](docs/sdk.md#threat-model).

## 0.1.0 (2026-11-26)

First public release: the gateway and UI, module format v2 with signed catalogs, the Proxmox VE installer, signed
releases with one-click update and rollback, local accounts with two-factor login and optional OIDC, and modules for
Proxmox VE, Proxmox Backup Server, Nginx Proxy Manager, Cloudflare, UniFi, Technitium DNS, MikroTik, Guacamole,
Graylog, Authentik, Active Directory, Stalwart, Jellyfin, Sonarr, Radarr, Prowlarr, Bazarr, qBittorrent and Seerr.

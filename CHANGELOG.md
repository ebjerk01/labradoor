# Changelog

What changed in each Labradoor release. Versions follow [semver](https://semver.org/); modules carry their own
versions (shown in Settings → `~/modules`).

## 0.3.0 (2026-12-28)

Easier to use every day: what needs you comes first, alerts are shared, guests have a page of their own, and it works as
an app on a phone.

### New

- Menu: pin a page or an object with the star next to its name; pins and what you opened last sit on top of the menu.
  Categories start folded when there are more than 8 modules, and show the worst mark of what is inside. What you
  folded or opened yourself is kept.
- Settings has tabs with their own addresses: you, modules, catalogs, login, updates (Ctrl-K finds them too).
- One confirmation dialog for everything that asks first. It names the action on its button, and rebooting or shutting
  down a node lists the guests that go down with it. Modules use it through `ctx.confirm(text, {action, affects})`;
  `ActionButton` no longer needs a second click on the same button.
- The overview starts with "needs you now": for the owner the requests waiting for an answer, then the worst six alerts
  nobody has taken care of (your own first), the rest one click away.
- The overview shows six numbers instead of all of them. Star the ones you want on top; "all numbers" shows the rest.
- Last 24 hours on the overview: open alerts per hour, and what began and ended.
- Guests start on "My apps": what they can use, whether it works, and a form to ask the owner for more. Asking grants
  nothing; the owner answers on People.
- Installable: put Labradoor on a phone's home screen or desktop like an app.
- Notifications for the owner when an admin asks for an approval, turned on per device in Settings, with a test button. The
  push services of the browser makers only get an empty message; the text comes from your own server.
- Alerts are shared: an admin or the owner can acknowledge, snooze (1h, 1d, 7d), assign or comment on any alert, for
  everyone. Acknowledged and snoozed ones leave the counts and fold away under the list, and come back by themselves when
  they get worse. Alerts about one person's things (a parcel, a car) stay with that person.
- Alert log: every alert of the last 90 days, how long it lasted and who did what. Alerts are recorded while an admin or
  the owner has Labradoor open.
- `?` opens a short page with the keys, what the signs mean and the words the pages use; also at the foot of the menu.
- Keyboard and screen readers: dialogs keep the focus inside and give it back, every page has a heading and its name in
  the browser tab.

### Changed

- Numbers on the overview are coloured only when something is wrong. Normal activity (transcoding, pending updates, a slow
  port next to a port count) no longer turns them amber, and nothing is green.
- On a phone the overview shows alerts first, two numbers per row, and a machine list that fits the screen.
- CPU graphs keep their samples over a page reload.
- Wall: an alert marks the tile it is about, not every tile of its module (`alert.tile`).
- Modules: alerts open the right page, their age is the real start or left out, readable text everywhere, and all their
  questions use the shared dialog instead of browser popups or a second click.
- The overview's backup column is filled from Proxmox Backup Server for guests no other module reports a backup for.

### Fixed

- The first page load no longer hangs for up to 10 seconds: the gateway and the connectors only let 5 new connections wait,
  and browsers retried the rest after 1, 3 and 7 seconds. Connectors of your own need the same line
  (`request_queue_size`, see `connectors/_template`).
- Back and Forward work: every page and every opened object is a step in the browser's history. On a phone, Back
  closes the object sheet. Closing a panel leaves no dead step behind.
- Overview: a node opens by clicking its row or name (it only folded before); its arrow folds it. A guest opens from
  anywhere in its row.
- An object opens on every page, also on Log, People and Settings, and opening one from the wall stays on the wall.
- Wall: a module's warning no longer turns the text and numbers of all its tiles amber.
- Alerts without a known start time no longer say "– ago", and an alert about something no module knows opens its
  module's page instead of an empty panel.
- Module names, menu hints and disabled rows are readable (contrast of at least 4.5:1 in both themes).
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

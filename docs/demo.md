# Demo mode

Try Labradoor without connecting anything, or take screenshots: the gateway runs with **sample data** for the
community modules in `demo/fixtures/` (Proxmox VE, Proxmox Backup Server, Technitium DNS, Nginx Proxy Manager, UniFi,
MikroTik, Cloudflare, qBittorrent, Sonarr, Radarr, Prowlarr, Bazarr, Jellyfin, Seerr and the media hub), with no
backends, no login and a throwaway database.

```
npm ci && npm run build
cd gateway && LAB_STATIC=../ui/dist LAB_MODULES=../modules python3 -m lab --demo
# open http://localhost:8199
```

`--port` and `--host` change where it listens (default `127.0.0.1:8199`). A bar at the top says it is a demo and lets
you look at the sample lab as **owner**, **admin** or **guest**.

## What it does

- Every module call is answered from `demo/fixtures/<module>.json`; the manifest's checks still apply (routes, roles,
  owner-only, bodies), so admins see "ask owner" where they would. Writes succeed and change nothing.
- Only the modules with sample data are on; nothing else is configured, so nothing else shows.
- No outgoing connections: no backend calls, health checks, connectors, single sign-on, mail, update checks or
  catalogs. Connection, login, update and catalog settings are refused.
- Prefs, approvals and the audit log work, in a database in a temporary folder that is deleted when it stops (Ctrl-C,
  or SIGTERM from `kill`, systemd or `docker stop`; a `kill -9` leaves `/tmp/labradoor-demo-*` behind).

**Keep it to yourself.** There is no login: anyone who reaches the port can switch to the owner role with the demo bar.
With `--host 0.0.0.0` that is everyone on your network. Nothing real is behind it, but don't expose it beyond a
network you trust; a public demo belongs behind a proxy that only lets `GET` through.

## Why it can't be switched on by accident

- Only the command line `python3 -m lab --demo` turns it on. There is no environment variable, setting or file for it,
  and the service (`deploy/lab.service`) runs the gateway without arguments.
- It refuses to start where a real installation lives (`/etc/lab/lab.env` or `/etc/lab/master.key`) and as the
  gateway's service user `lab`.
- It ignores every `LAB_*` setting except where the UI and modules are (`LAB_STATIC`, `LAB_MODULES`) and
  `LAB_SANDBOX_ALL`: database, keys, master key, installed modules, topology, SSO and mail all point into its
  temporary folder or are off.

## Sample data

A fixture is `{"config", "settings", "answers": [{"method", "path", "json" | "text" | "base64", "type"?, "query"?, "status"?}]}`
(`base64`: bytes such as an image, with their `type`). `path`
is the module's backend path (what its UI passes to `ctx.api`), with `*` for one segment and `**` for the rest; the
first match wins, and `query` (optional) must match too. Strings like `"$now-300"` (unix seconds), `"$nowms-300"`,
`"$iso-300"` and `"$date+86400"` become times relative to now, so the sample lab always looks current.
`demo/topology.json` is the map's outer part. A module that only reads others (the `arr` media hub) needs a fixture
too, with no answers (`{"config": {}, "settings": {}, "answers": []}`): without one it is off. Answers don't vary by
role (a guest gets the same sample answer as the owner; `"settings": {"_groups": ["demo"]}` lets the demo guest use the module), and counters don't move (rates computed from them stay 0).

Sample data must be **obviously fictional**: names under `example.com` (or `.example`, `.test`), addresses from
RFC 5737 (`192.0.2.0/24`, `198.51.100.0/24`, `203.0.113.0/24`) and RFC 3849 (`2001:db8::/32`), MACs from RFC 7042
(`00:00:5e:00:53:xx`), no real people, keys or serial numbers. `tests/test_demo.py` refuses other addresses, MACs and
host names, and answers for paths that are not routes of the module.

To add a module: write `demo/fixtures/<id>.json` with the answers its `load()` and its main views need, run
`python3 -m unittest tests.test_demo`, then click through it in the demo (with `LAB_SANDBOX_ALL=1` too, to see it
sandboxed).

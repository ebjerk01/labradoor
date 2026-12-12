# Network devices (`netmgmt`): managing switches

The `netmgmt` module manages any number of switches of any supported brand from **one device list**. Each device
has a driver (MikroTik RouterOS, HP ProCurve 1800-8G/-24G, Cisco SG300), an inventory row and the shared switch
pages with owner-only changes (preview, critical-port guard, rollback timer, journal: [switches.md](switches.md)).
The plan it belongs to: [netmgmt-plan.md](netmgmt-plan.md).

| part | where |
|---|---|
| device list | the module's config collection `devices` (gateway database, secrets sealed with the master key) |
| connector | `connectors/netmgmt/connector.py`, port 8122, one `labswitch.Engine` per device |
| drivers | `sdk/python/labswitch/registry.py` (which brands exist, what each needs) + `labswitch/drivers/<brand>.py` |
| detect | `sdk/python/labswitch/probe.py` (read-only: SNMP with a community you give, web page, ssh banner), matched against each driver class's `detect` hints |
| discovery, where is, metrics | `labswitch/discovery.py`, `labswitch/locate.py`, `labswitch/metrics.py` (pure), fed by the connector's scheduler |
| UI | `modules/netmgmt/ui/` (Network devices, where is, Ctrl-K), the map's discovered overlay (`ui/src/lib/overlay.js`), reusing `$lab/switch/` |

Who may do what: the owner adds, edits and removes devices and makes changes (admins get "ask owner"); admins see
the devices, the inventory, the ports and the journal. Credentials never reach a browser: after saving, the UI only
knows whether a secret is set.

## Add a switch in the UI

**Network devices → + add device** (owner):

1. **Address**: the switch's host name or IP (no `http://`). Optionally its SNMP read community. **Detect** asks,
   read-only: SNMP sysDescr/sysObjectID (only with the community you typed), the web page's title on http and
   https, and the ssh banner. Nothing logs in. It suggests drivers with the evidence and says when a device with this
   address is in the list already.
2. **Driver**: the best suggestion is picked; change it if it is wrong.
3. **Fields**: name (required), site, then exactly the fields that driver needs (user, password, ssh key,
   known_hosts, HTTPS …), the SNMP community, critical ports, port labels and the map node id (the node in
   `deploy/topology.json` the device is, so its status shows on the map).
4. **Test** builds the driver with these values and reads the device (nothing is changed on it). **Save device**
   tests again and saves; a failed test offers **save anyway**.

A device's page (click its row) has **edit** and **remove**. Changing a device's address asks for its secrets
again (a stored password never follows a new address). The same list is under **Settings → `~/modules` →
netmgmt → connection**, as a plain form with every field.

Every save restarts the connector (a few seconds). Pending changes with a rollback timer survive it (journal).

## Add a switch with lab-admin

On the lab host, as root (values with `@FILE` are read from a file before root is dropped; secrets are sealed):

```sh
# MikroTik CRS328 (RouterOS REST over https; a user with read,write,test,api,rest-api)
lab-admin config netmgmt devices add id=crs328 name=sw-core site=rack driver=routeros address=<crs-address> \
    username=<ros-user> password=@/root/crs.pw use_https=true verify_tls=false critical_ports=ether1 \
    map_node=<map-node-id>

# HP ProCurve 1800-8G (module id hp1810g; web UI password, blank = factory; SNMP read community)
lab-admin config netmgmt devices add id=hp1800 name=sw-desk driver=hp1810g address=<hp-address> \
    password=@/root/hp.pw community=@/root/hp.community critical_ports=1 port_labels=1=uplink \
    map_node=<map-node-id>

# Cisco SG300 (ssh key auth; the host key pinned in known_hosts)
lab-admin config netmgmt devices add id=sg300 name=sw-lab driver=sg300 address=<sg-address> username=<ssh-user> \
    ssh_key=@/root/sg300.key known_hosts=@/root/sg300.known_hosts

lab-admin config netmgmt devices                       # the list (secrets as (set))
lab-admin config netmgmt devices show hp1800
lab-admin config netmgmt devices edit hp1800 site=office password=     # key= clears a field
lab-admin config netmgmt devices remove sg300
systemctl restart lab-connector@netmgmt                 # the CLI doesn't restart it (the UI does)
```

The CLI doesn't run the connection test: open the device in the UI and use **edit → test**, or watch its status in
the inventory. `lab-admin config netmgmt` lists the module's settings and how many devices it has.

Module settings (Settings → netmgmt): `rollback_s` (the rollback timer), `protect_vlans` (VLAN changes need the
second confirmation), `inventory_s` (0 = each driver's own interval: MikroTik 60 s, SG300 5 min, HP 15 min; the
neighbours and the MAC table are read at the same time), `metrics_s` (0 = each driver's own: MikroTik and HP 60 s,
the HP over SNMP only; SG300 5 min), `hosts` (discovery hints, `name=map-node-id` entries: an LLDP system name, MAC or
IP that discovery should treat as that map node, e.g. `pve1.lan=pve1`; each device's own name and address count
as hints for its map node already).

### The HP 1800 has one admin session

Its web UI allows one admin session, bound to the client's IP address, and a new login silently takes it over. The
driver asks first and leaves a person alone (the inventory then says **in use**, a change is refused with "busy").
But the old `hp1810g` module's connector runs on the **same host IP**: while both read the same switch's web UI, one
connector's logout can end the other's session. **Once the HP is in netmgmt, switch the `hp1810g` module's
`web_ui` off** (Settings → hp1810g → connection → **Read the web UI too**), or turn that module off. The device page
reads its ports and config only when you click **read ports + config**.

Give the HP its SNMP read community: netmgmt then reads its inventory, LLDP neighbours, MAC table and counters over
SNMP and needs no web session for them. Only what SNMP lacks (serial / hardware revision when the agent has no
ENTITY-MIB, and the LLDP table without SNMP) is read from the web UI, at the inventory interval (15 min), never more
often; a person logged in is left alone (busy).

## How a new brand is added

1. **Driver**: `sdk/python/labswitch/drivers/<brand>.py` (contract and rules: [switches.md](switches.md), "Adding a
   brand"), with recorded fixtures and tests. Optional methods netmgmt uses when they exist: `inventory()` (model,
   serial, firmware, PoE … without a full read: a flat dict of the device fields, or the common model) and
   `probe()` (a light check for the device test, instead of `read()`).
2. **Registry entry** in `sdk/python/labswitch/registry.py` `DRIVERS`: label, vendor, module + class (imported only
   when a device uses it or a detect runs), `fields` (what the add-device form asks for, by key of the `devices`
   collection), `kwargs(values, files)` (device record → exactly the constructor's arguments; `files(name, text)`
   writes a private key file; tests compare them with the real signature), `poll_s`, `metrics_s` and
   `single_session`. The detection hints are the driver class's own `detect` attribute (`sys_object_id`,
   `sys_descr`, `lldp_sys_desc`, `http`, `ssh_banner`: [switches.md](switches.md)), not a registry field.
3. Only when the brand needs a kind of setting no device had before (say an SNMPv3 auth key): add that field to the
   `devices` collection in `modules/netmgmt/manifest.json`. `connectors/netmgmt/test_connector.py` checks that every
   registry field exists there.

Nothing else changes: the UI shows the new driver in the picker with its fields, detect suggests it, and the switch
pages work through the shared API.

## API (connector, through `/api/m/netmgmt/…`)

| | |
|---|---|
| `GET /api/sw/devices` | the devices with status (`ok`, `busy`, `error`, `unknown`), driver, address, critical ports, map node, caps |
| `GET /api/inventory[?fresh=1]` | per device: vendor, model, serial, firmware, hardware, uptime, PoE budget/used, ports up/total, last seen, error. Cached per driver interval; `fresh=1` reads again (at most every 30 s per device) |
| `GET /api/drivers` | the registry: drivers, labels, the fields each needs |
| `POST /api/devices/_detect {address, community?}` | owner: read-only probes → `suggestions` with their evidence |
| `/api/sw/devices/<id>/{state,plan,apply,changes,…}` | the shared switch API ([switches.md](switches.md)); apply/confirm/revert owner-only |
| `POST /api/_validate` | the gateway's per-device test (`{collection, item, values}`) |
| `GET /api/topology/overlay` | discovered edges + nodes compared with the map ([below](#discovery-the-map-overlay)) |
| `GET /api/locate?q=` | where is a MAC / IP / host name: `{q, kind, results: [{device, deviceName, port, portLabel, vlan, mac, ip, hostname, last_seen, via, edge, moves}]}` |
| `GET /api/devices/<id>/ports` | per port: LLDP neighbours and MAC count (the last scheduled read) |
| `GET /metrics` | Prometheus text; reached through the gateway at `/metrics/m/netmgmt` (not a browser route) |

## What the connector reads, and when

A scheduler (every 5 s it checks what is due) reads per device:

| every | what | how |
|---|---|---|
| `poll_s` (`inventory_s`) | inventory, LLDP/CDP/MNDP neighbours, MAC table | the driver's own `inventory()`/`neighbors()`/`macs()`; a driver with only `read()` is read once and the rest derived from that answer |
| `metrics_s` | `metrics()` (counters, link, speed, PoE, CPU/temp) | only for drivers that implement `metrics()` (RouterOS REST, HP SNMP, SG300 ssh); else taken from the inventory read |

Each MAC table read is also a sample in an in-memory ring buffer (288 per device: 4.8 h at 60 s, 3 days for the HP)
for "where was it". Nothing of it is written to disk; a restart (every device change) starts it again.

## Discovery: the map overlay

`GET /api/topology/overlay` runs `labswitch.discovery.build_overlay` over every device's neighbours and MAC table, the
map's `topology.json` (the gateway hands it to the connector: manifest `connector.topology`), the `hosts` hints and,
when the unifi module is on, UniFi's clients (called through the gateway as the person viewing the map:
`connector.uses_credentials_of: ["unifi"]`; the owner confirms that when turning netmgmt on). Each edge is
`confirmed` (the map has that link), `new` or `conflict` (the map says otherwise; why).

The **Map** view merges it (module hook `overlay(ctx)`, [sdk.md](sdk.md)): new and conflicting edges between boxes
the map has are drawn dashed with a **discovered** tag; conflicts, edges to things without a box and discovered nodes
are listed under the map in **~/discovered**, with a toggle to hide all of it. Nothing is ever written to
`topology.json`: to adopt a discovered link, edit `deploy/topology.json` by hand. A device's map node is its
`map_node` field; switches name each other by their LLDP system name, so give a device the same name as its
identity/sysName or add a `hosts` hint.

## Where is

**Network devices → where is** (and Ctrl-K: `where is <mac|ip|host>`, or just a MAC or an IP) answers with the switch
and port from the current MAC tables (an edge port before an uplink, the fewest MACs first), UniFi's own
wired/wireless uplink, and, when the MAC is gone, the last place in the history, with its port moves. IP and host
name are turned into a MAC through UniFi's client list (without UniFi only MACs are found).

## Metrics and monitoring

The connector serves `labswitch.metrics` families (`netmgmt_port_rx_bytes_total{device,port,label}`, errors,
discards, `netmgmt_port_up`, `_speed_mbps`, `netmgmt_poe_watts`, `netmgmt_device_up`, CPU/temp/uptime/memory,
`netmgmt_device_info{vendor,model,firmware,serial}`); `label` is the device record's port label. It listens on
127.0.0.1, so VictoriaMetrics scrapes it **through the gateway**: `GET /metrics/m/netmgmt` on the gateway's port, for
the addresses in `LAB_METRICS_ALLOW` (add your monitoring host there).

Any Prometheus-compatible monitoring system can scrape it. Add a scrape job in your monitoring system's own config,
for example:

```yaml
# a Prometheus / VictoriaMetrics scrape config
- job_name: netmgmt
  scrape_interval: 60s
  scrape_timeout: 30s
  metrics_path: /metrics/m/netmgmt
  static_configs:
    - targets: ["<lab-host>:8100"]
      labels: {name: netmgmt}
```

Add one reachability check per device as well (an ICMP probe, e.g. the blackbox exporter's `icmp` module). An
installation with the optional `drift` module (an external monitoring system behind a lab module) can add both
through that module's API instead. Alert ideas for the metrics: `netmgmt_device_up == 0` for 5 min;
`increase(netmgmt_port_rx_errors_total[15m]) > 0` on critical ports; `changes(netmgmt_port_up[30m]) > 4` (flapping); `netmgmt_poe_used_watts / netmgmt_poe_budget_watts > 0.9`.

**Port history charts**: the port panel (click a port on a device page) charts in/out (B/s), errors + discards (/s)
and PoE (W) from the optional `drift` module's `/api/series` keys `port_rx`, `port_tx`, `port_err`, `port_poe` (name
`<device>:<port>`, e.g. `crs328:ether24`), through `ctx.via('drift')` with the viewer's own rights (netmgmt
`requires` drift, optional: without it the charts are hidden).

Useful alerts on these metrics (in whatever monitoring system scrapes them): device down (`netmgmt_device_up` 0 for
5 min), backup failing, backup stale (last good backup > 26 h) and config drift (`netmgmt_config_drift`).

## Config backups (phase 3)

Every `backup_s` (default 6 h) the scheduler exports each device's config **read-only** and commits it to a private
Forgejo repository when it changed: one file per device, `devices/<id>.txt`, one commit per change ("crs328
(core-switch): config changed (schedule)"). Set it up in the module config (Settings → netmgmt, or
`lab-admin config netmgmt backup_url=http://<forgejo>:3000 backup_repo=<owner>/<repo> backup_token=@<file>`);
**test** checks the repository is private and the token can write it, and backups refuse a public repository. Give
the token to a Forgejo user that is a collaborator on that one repository only (scope `write:repository`).

| driver | what is exported | gap |
|---|---|---|
| `routeros` | ~35 config menus read with REST GET (`EXPORT_MENUS` in the driver: interfaces, ethernet, PoE, bridge/ports/VLANs, IP, routes, DNS, services, firewall, SNMP, users, groups, logging, scheduler, romon, mac-server), rendered `key=value` per row, counters/status/ids dropped, dynamic rows skipped | not a RouterOS `/export` script (REST has none; `/export file=` would write on the switch); an ssh `/export` needs a read-only ssh user the owner would create |
| `hp1810g` | system name/location/contact, per-port speed/flow control, jumbo frames, VLAN list + per-port PVID/frame types/ingress filter (web pages), and **size + SHA-256** of the switch's own config file (its "Download Configuration") | the config file is binary and holds the password and SNMP communities in clear: never stored, only hashed (so any change still shows as a changed hash); per-VLAN membership needs a POST to see: not read |
| `sg300` | `show running-config` with passwords, communities and keys redacted | untested on hardware |

**Secrets**: secret-named values (password, secret(s), community, key, token, psk …) become `<redacted>` (an SNMP
community `public` stays: that it is public is the finding), and the device's own password/community are replaced
wherever they appear. The HP's export uses its one web session: a person logged in is left alone (retried after
10 min).

**UI**: Network devices → "config backups" (every device's last backup, drift), and on a device page "config
backups": history, **last change**, **diff vs known-good**, a click on a commit diffs it with the one before, **show
newest**; the owner has **back up now** and **mark … known-good**. The known-good marks live in the repository
(`known-good.json`); **drift** = the newest backup differs from the marked one (metric `netmgmt_config_drift`,
for your monitoring system to alert on). No mark = no drift alert.

| API | |
|---|---|
| `GET /api/config` | configured?, repository, per device: ok, at, lastOk, changedAt, commit, drift, knownGood, error |
| `GET /api/devices/<id>/config[?commit=]` | the stored text (newest, or at a commit) |
| `GET /api/devices/<id>/config/history` | commits that touched the device's file, the known-good commit |
| `GET /api/devices/<id>/config/diff[?from=&to=]` | unified diff; default the newest vs the one before; `from=known-good` |
| `POST /api/devices/<id>/config/backup` | owner: back up now |
| `POST /api/devices/<id>/config/known-good {commit?}` | owner: mark a commit (default the newest) known-good |

Metrics: `netmgmt_config_backup_ok`, `netmgmt_config_backup_last_success_timestamp_seconds`,
`netmgmt_config_last_change_timestamp_seconds`, `netmgmt_config_drift` (per device).

Restore and compliance rules are not built (a restore would write to the switch).

## Port templates (phase 4): preview only

**Applying templates to the switches is OFF** (module setting `templates_live_apply`, default false). The owner
decided on 2026-12-11 to leave network separation (VLAN/port changes) out for now; leave the setting off. With it
off, `POST /api/templates/apply` answers 403 before reading anything.

What works: templates (built in `ap`, `server`, `unused`; more in the setting `port_templates`, one JSON object
each: `{"name": "cam", "label": "Camera", "set": {"poe": "on", "speed": "100-full", "pvid": 30}}`; fields
enabled, description, speed, flowControl, poe, pvid, untagged, tagged), and **preview**: Network devices → "port
templates" → template + `device:port,port; device:port` → one change set (`cs-…`) with, per device, the engine's own
plan (what changes, critical ports and why, consequences, the rollback timer) and the fields that device can't
change (skipped, e.g. PoE on the HP). The preview reads the switches; it changes nothing.

The apply path (tested against fakes only) would run each device's guarded apply (the preview's hash, the critical
ack, the rollback timer) as the owner. `GET /api/templates`, `POST /api/templates/plan` (admin), `POST
/api/templates/apply` (owner; 403 while off).

## Firmware (phase 5): read-only

Network devices → "firmware": per device the running version, the latest known (`labswitch/firmware_catalog.json`,
updated by hand; a RouterOS device's own `/system/package/update` latest-version wins when newer), end of support,
release notes, and on a click the manual upgrade steps and **what goes down while it reboots** (its critical ports
with labels, MACs seen behind it, an uplink). RouterOS also shows when the boot firmware lags RouterOS. Metric
`netmgmt_firmware_outdated` (no alert). **The lab never downloads, schedules or installs firmware.** `GET
/api/firmware[?fresh=1]`.

## Parity with the old switch modules

The `mikrotik` and `hp1810g` modules stay installed: netmgmt is not at full parity yet. Missing in netmgmt:

- map **facets**: the old modules add a switch facet to their map object, and `hp1810g` a client facet ("which HP
  port is this host on") to other objects; netmgmt has only the status of its map node;
- the dashboard **tiles** with live port traffic, and the per-port live traffic/error rates in the ports table (netmgmt
  has the history charts instead);
- MikroTik **system health** (PSU voltage/current, fans) shown in the old view;
- a **VLAN view** of the HP (port ↔ VLAN membership).

Until then the `hp1810g` module's `web_ui` should stay off while the HP is in netmgmt (one web session; see above).
To retire them later: add the facets and tiles to netmgmt, switch the map objects' refs to netmgmt, then turn the
old modules off.

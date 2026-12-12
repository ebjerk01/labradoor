# Switches: the shared switch layer

Every switch module (today `mikrotik`, `hp1810g`; a Cisco SG300 driver is ready for later) reads and changes its
device through one layer, so the UI, the safety rules and the API are the same whatever the brand:

| part | where | what |
|---|---|---|
| model + change vocabulary | `sdk/python/labswitch/model.py` | ports, VLANs, PoE, system; `port` / `poe-cycle` / `system` changes; capabilities |
| engine | `sdk/python/labswitch/engine.py` | preview, guards, apply, read-back, rollback timer, journal, audit text |
| HTTP API | `sdk/python/labswitch/http.py` | `/api/sw/devices/<id>/{state,plan,apply,changes}` served by every switch connector |
| drivers | `sdk/python/labswitch/drivers/<brand>.py` | `routeros` (MikroTik REST), `hp1810g` (web forms), `sg300` (Cisco CLI over ssh, untested) |
| UI | `ui/src/lib/switch/` (`$lab/switch/…`) | `PortConfig`, `SwitchAdmin` (system fields, pending changes, journal), `ChangeFlow` (preview → confirm → apply) |

## How a change goes

1. **Preview** (`POST …/plan {changes}`, admin and owner): the connector reads the device and answers every field
   that would change, before → after, plus which steps are **critical** and what that means ("everything behind this
   port loses its connection"). Fields already at the asked value are left out.
2. **Second confirmation**: a step is critical when its port is in the module setting `critical_ports`, or it is a
   VLAN/PVID change while `protect_vlans` is on (the default). The preview then names an `ack` phrase (the ports
   involved) that the owner must type; the connector refuses the apply (428) without it.
3. **Apply** (`POST …/apply {changes, hash, ack?, rollback?}`, **owner only**; an admin gets "ask owner"): the
   connector reads the device again and refuses (409) if it no longer matches the preview (`hash`), applies, reads
   back, and puts everything back if a field didn't take.
4. **Rollback timer**: risky steps (link on/off, speed, flow control, PoE, VLANs) get a timer (setting `rollback_s`,
   default 60 s; VLAN changes always). Unless the owner presses **keep** in time, the change is put back. On
   RouterOS the driver also arms a `/system/scheduler` entry on the switch (`lab-rollback-<id>`) that undoes the
   change by itself 20 s after the connector's own timer, so a change that cuts the lab off from the switch still
   comes back. (RouterOS safe mode exists only in an interactive terminal/winbox session, not in REST.) The HP
   1810G has no such thing: there the connector's timer is the only one.
5. **Journal + audit**: every change is a journal entry in the connector's state dir (who, when, steps, what became
   of it) and the gateway's audit line carries the before → after text (the connector's `X-Lab-Audit` answer
   header; only connector modules may add to the audit log). Timer reverts are in the journal.

The connector checks owner-or-approved again itself (defence in depth) and reads the module settings from the
gateway (`GET /api/connector/config` now carries `settings`; refreshed every 30 s).

## Adding a brand

A new brand is one driver file plus recorded fixtures and tests; nothing else changes. The device registry
(`labswitch/registry.py`) maps the driver name to its class, its config fields and its detection hints.

### The contract

```python
from labswitch.drivers.base import Driver, DriverError, inventory_shape, neighbor_shape, probe_ok, probe_fail
from labswitch.model import caps

class MyBrand(Driver):
    name, vendor = "mybrand", "MyBrand"
    detect = {"sys_object_id": ["1.3.6.1.4.1.99999"], "sys_descr": [r"^MyBrand "], "http": [r"<title>MyBrand"],
              "ssh_banner": [r"^SSH-2\.0-MyBrand"], "lldp_sys_desc": [r"^MyBrand "], "verified": []}
    def caps(self):          # what it can change: the UI shows only that, the engine refuses the rest
        return caps(port={"enabled": True, "description": 32, "speed": ["auto", "100-full"]}, rollback="connector")
    def read(self):          # the common model (labswitch/model.py docstring)
        ...
    def apply(self, steps, state):   # make each step's `after` true; DriverError when it can't
        ...
```

**Required:** `caps()`, `read()`, `apply(steps, state)`.

**Optional writes:** `check(steps, state)` (refuse at preview time what apply would fail on), `arm(cid, undo, state,
seconds)` / `disarm(cid)` (a rollback timer kept on the device, caps `rollback="device"`), `save()` (explicit
running → startup, caps `save="explicit"`).

**Optional reads for config + firmware** (netmgmt phases 3/5, read-only): `export_config()` → the configuration as
text, stable between reads (no counters, uptime or ids), secret-named values redacted (`labswitch/configs.py`
`redact_row`/`redact`; the connector redacts the device's known secrets again); `firmware()` → `{current, boot,
boot_upgrade, latest_seen_by_device, channel, model}` (unknown = None). RouterOS: ~35 menus read with GET (REST has no
`/export`); HP 1810G: the web pages + size/SHA-256 of its binary config file (`/system/cfgdownload.htm`, a POST
that only downloads; the fixture guard allows exactly that body and never records the answer); SG300: `show
running-config`.

**Optional reads** (network management). `drivers/base.py` has a default for each that derives what it can from
`read()`, so a driver with only `read()` still answers. `None` = this driver can't tell, `[]` = none. Every key is
always present (unknown = `None`); a driver may add an `extra` dict. The shape helpers (`inventory_shape`,
`neighbor_shape`, `shaped(PORT_METRIC_KEYS, …)`, `probe_ok`/`probe_fail`) fill in the keys.

| method | returns |
|---|---|
| `inventory()` | `{vendor, model, serial, firmware, hw_rev, uptime_s, poe: {budget_w, used_w} \| None, modules: [{slot, kind, vendor, model, serial}]}` |
| `neighbors()` | `[{local_port, chassis_id, port_id, port_desc, sys_name, sys_desc, mgmt_addr, caps, proto: lldp\|cdp\|mndp}]`; `local_port` is a port id of `read()`, MACs as lower-case `aa:bb:…` (`norm_mac`), caps from `CAPS` (`norm_caps`: bridge, router, wlan-ap, phone, station, …) |
| `macs()` | `[{mac, vlan, port, dynamic}]`, the device's own (local/self/CPU) entries and group addresses left out |
| `metrics()` | `{ports: [{port, rx_bytes, tx_bytes, rx_err, tx_err, rx_disc, tx_disc, up, speed_mbps, poe_w}], device: {cpu_pct, mem_used, mem_total, temp_c, uptime_s}}`; counters as the device counts them, `speed_mbps` 0 without link |
| `probe()` | `{ok, detail, error, busy, vendor, model, firmware}`: a cheap reachability + credential check for the add-device "Test" button; never raises `DriverError` |

What the three drivers read for them:

| | inventory | neighbors | macs | metrics |
|---|---|---|---|---|
| `routeros` | `/system/resource`, `/system/routerboard`, `/system/health`, monitor of `sfp*` ports | `/ip/neighbor` (LLDP, CDP, MNDP) | `/interface/bridge/host` | `/interface` counters, ethernet + PoE `monitor once`, resource, health |
| `hp1810g` | SNMP sysDescr/sysUpTime/ENTITY-MIB, web `status/status_ov.html` for what is missing | SNMP LLDP-MIB, else web `lldp/lldptbl.html` | SNMP Q-BRIDGE / BRIDGE-MIB | SNMP IF-MIB (no PoE, CPU, temperature) |
| `sg300` | `show version/system/inventory/power inline` | `show lldp neighbors` (+ per port detail) | `show mac address-table` | `show interfaces counters giN`, `show interfaces status`, `show power inline consumption`, `show cpu utilization`, `show system` |

**Detection hints** (`detect`: the only source; `labswitch/registry.py` `hints()`/`match()` read it when the owner
runs Detect): `sys_object_id` (SNMP sysObjectID prefixes, matched at a dot boundary; 5 points), `sys_descr` /
`lldp_sys_desc` (regexes on SNMP sysDescr / the LLDP system description; 3), `http` (regexes on the first 16 KB of the
web UI's `/` page, HTML included; 2 per page), `ssh_banner` (regexes on the SSH identification string; 2),
`verified` (which of them were seen on a real unit). Other keys are notes for people. Regexes are Python syntax,
matched with `re.search`, case-insensitive, multi-line.

**Rules:** return the common model (brand-specific bits under `extra`); never change what isn't a step; the
optional reads never change anything; a device with one admin session must never take it from a person
(`DriverError(..., busy=True)`; prefer a read path that needs no session, like SNMP on the 1810G); no credentials
in errors.

The library built on the optional reads (pure functions, no I/O): `labswitch/discovery.py` (`build_overlay`: L2
edges from neighbours + MAC tables + UniFi clients, each `confirmed` / `new` / `conflict` against
`deploy/topology.json`, which it never changes), `labswitch/metrics.py` (`render`: Prometheus text for
`/metrics`), `labswitch/locate.py` (`locate`: "where is MAC/IP/hostname X", `MacHistory`).

### Fixtures: record once, replay in tests

Every answer a driver gets is a file in `tests/fixtures/<brand>/`, named after the request:

| transport | request | file |
|---|---|---|
| CLI | `show lldp neighbors gi1` | `show_lldp_neighbors_gi1.txt` |
| web page | `GET /ports/ports_config.html` | `ports_config.html` (last path segment) |
| REST | `GET /rest/interface/bridge/host` | `GET_interface_bridge_host.json` |
| REST read command | `POST /rest/interface/ethernet/monitor` (once) | `POST_interface_ethernet_monitor.json` |
| SNMP | every get / walk | `snmpwalk.txt` (net-snmp `snmpwalk -On` lines) |

Text fixtures may start with `# ` header lines (provenance; stripped on replay). `_meta.json` says per directory
what is recorded and what is **synthetic** (written from vendor documentation, not from a device): `{"source":
"recorded"|"synthetic"|"mixed", "device", "firmware", "scrubbed", "note", "files"}`. The RouterOS fixtures and most
of the 1810G's in `routeros/` / `hp1810g/` are synthetic (the unit tests are written against them) and the SG300's
are representative; real recordings (2026-12-11, scrubbed) of the CRS328 (RouterOS 7.19.6, incl. the export menus)
and the 1800-8G (PA.03.01, incl. the LLDP and VLAN pages) are in `routeros-recorded/` and `hp1810g-recorded/`.

In tests, the replay transports in `labswitch/fixtures.py` stand in for the device: `ReplayRest` (RouterOS
`Rest.call`, with `.proplist` and filter semantics), `ReplayWeb` (an `HPWeb` opener with a login session and the
"Duplicate Administrator" page), `ReplayCli` (an sg300 `Cli`), `ReplaySnmp` (get/walk). They answer reads only and
raise `ReadOnly` for anything else.

Recording (`tools/record-fixtures`, **read-only**):

```
tools/record-fixtures routeros --url https://<switch> --user <ro-user> --password-file pw --out tests/fixtures/routeros --scrub
tools/record-fixtures hp1810g --url http://<switch> --password-file pw --community-file c --out tests/fixtures/hp1810g --scrub
tools/record-fixtures sg300 --host <switch> --user lab --identity key --known-hosts kh --out tests/fixtures/sg300 --scrub
```

It builds the driver over recording transports and calls only `read`, `inventory`, `neighbors`, `macs`,
`metrics` (`--methods export_config,firmware` adds those; review the files: a raw answer can hold an SNMP community
name). Every request is checked before it is sent: GET, RouterOS `monitor once`/`print`, CLI `show …`, SNMP
get/walk, and the 1810G's login/logout (never recorded); anything else stops the run with nothing sent. Without
`--out` it is a dry run. `--scrub` replaces MACs (`02:00:00:…`, also inside other values such as an STP bridge id
and inside EUI-64 IPv6 addresses), IPv4 and IPv6 addresses (`192.0.2.x`, `2001:db8:…`), serials and the names it
saw (device, neighbours, port descriptions, VLAN names; add more with `--scrub-word`) consistently across files. In
JSON answers (RouterOS) it also rewrites comments, VLAN ids and names, bridge names, serial numbers, software ids,
time stamps and the time zone. `tools/record-fixtures rescrub --out DIR` scrubs an existing recording again with what
the scrubber knows now; a test checks that every `*-recorded` directory is already fully scrubbed. Review the files
before committing anyway. Secrets come from files, never argv.

### Checklist for a new brand

1. `sdk/python/labswitch/drivers/<brand>.py`: `name`, `vendor`, `detect`, `caps()`, `read()`, `apply()`, and the
   optional reads the device can answer (cheapest read path first; never a person's session).
2. Record fixtures with `tools/record-fixtures` (add the brand's transport to its `build()`), or write synthetic
   ones from the vendor's documentation and say so in `_meta.json`. Documentation addresses only (the fixture
   hygiene test checks MACs and IPs).
3. Tests in `tests/test_labswitch_drivers*.py` / `tests/test_labswitch_<brand>.py`: every optional read against
   the fixtures (the shape test in `tests/test_labswitch_drivers.py` takes a new driver in one line), the parsers,
   and the engine round trip (preview → critical ack → apply → read back → timer revert) like
   `tests/test_labswitch.py`.
4. The registry entry (name → class, config fields, `detect`).
5. A row in "What each driver can change" below.

To serve it, a connector builds `Engine(device_id, Driver(...), settings=CONF.current_settings)` and routes
`/api/sw/…` to `labswitch.http_route` (see `connectors/mikrotik/connector.py`); the module's manifest lists the
`/api/sw/devices/*/…` routes with `apply`/`confirm`/`revert` `owner_only`.

## What each driver can change

| | MikroTik RouterOS 7 | HP J9029A (ProCurve 1800-8G, PA.03; module `hp1810g`) | Cisco SG300 (untested) |
|---|---|---|---|
| port on/off | yes | **no** (firmware) | yes |
| description | yes (comment) | **no** (firmware) | yes |
| speed/duplex | yes | yes | yes (no forced 1G) |
| flow control | yes | yes | no |
| PoE on/off, power-cycle | yes | no PoE | yes |
| PVID / VLAN membership | yes, on a bridge with vlan-filtering | not yet (see below) | yes |
| system | identity | name, location, contact | hostname |
| rollback | connector + on-switch scheduler | connector | connector |
| save | automatic | automatic (firmware) | explicit, after keep |

HP 1810G VLANs: the firmware's VLAN pages (`vlans/vlan_mconf.html` create/delete, `vlans/vlan_pconf.html` PVID /
frame types / ingress filter for every port in one POST) are mapped but not driven yet: membership is edited on a
sub-page that only a POST reveals, and the per-port form resubmits every port including the uplink, so it waits for
a recorded browser submission. The RouterOS user needs the policies read, write, test, api, rest-api (test = PoE
power-cycle; scheduler scripts run with read,write,test).

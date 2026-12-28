"""Labradoor connector `netmgmt`: every managed switch, whatever the brand, from ONE device list (docs/netmgmt.md).

The devices are the module's config collection `devices` (gateway/lab/confcoll.py): one item per switch with its
name, site, driver, address, transport options + credentials (sealed in the gateway, opened only for this connector),
critical ports, port labels and map node id. Each device gets a driver from the registry (sdk/python/labswitch/
registry.py) and one labswitch.Engine; the shared switch API (labswitch.http) serves them all:

    GET  /api/drivers                          the registry: driver names, labels, the fields each needs
    GET  /api/sw/devices                       the devices with their status (no credentials)
    *    /api/sw/devices/<id>/...              state, plan, apply, changes (labswitch.http_route; writes owner-only)
    GET  /api/inventory[?fresh=1]              per device: vendor, model, serial, firmware, hardware, uptime, PoE,
                                               ports up/total, last seen, error (cached; the driver's poll_s)
    POST /api/devices/_detect {address, community?}   read-only probes → suggested drivers with their evidence
    POST /api/_validate {collection, item, values}    the per-device test: build the driver, probe() or read()
    GET  /api/topology/overlay                 discovered L2 edges/nodes vs the map (labswitch.discovery; never written)
    GET  /api/locate?q=                        "where is" a MAC / IP / host name → switch ports (labswitch.locate)
    GET  /api/devices/<id>/ports               per port: LLDP neighbours, MAC count
    GET  /metrics                              Prometheus text (labswitch.metrics), via the gateway's /metrics/m/netmgmt
    GET  /api/config, /api/devices/<id>/config[/history|/diff]   config backups (phase 3: labswitch.configs, a private
    POST /api/devices/<id>/config/{backup,known-good}          Forgejo repo; owner-only POSTs; read-only on the switch)
    GET  /api/firmware                         firmware status + manual upgrade steps (phase 5; never upgrades)
    GET  /api/templates, POST /api/templates/{plan,apply}      port templates (phase 4): preview; apply 403 unless the
                                               owner setting templates_live_apply is on (default off)

A scheduler reads each device's inventory + neighbours + MAC table every poll_s (the HP 1800: 15 min, its one web
session) and metrics() every metrics_s (drivers with their own metrics(): RouterOS REST, HP SNMP only, SG300 ssh).
MAC-table samples go into an in-memory ring buffer ("where was it"); nothing is persisted. UniFi clients come from the
unifi module, called through the gateway as the person whose request it is (connector.uses_credentials_of).

A device with one admin session (HP 1800) is never taken from a person: the driver refuses with busy, and the
inventory keeps the last answer and says busy. The connector is restarted by the gateway after every device change.
"""
import json
import logging
import os
import re
import sys
import tempfile
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, "/opt/lab/sdk/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "sdk", "python"))
import labauth  # noqa: E402
import labconn  # noqa: E402
from labswitch import Engine, http_route  # noqa: E402
from labswitch import probe as probes  # noqa: E402
from labswitch import registry  # noqa: E402
from labswitch import discovery, metrics as prom  # noqa: E402
from labswitch import configs, firmware as fwlib, templates as tpls  # noqa: E402
from labswitch.locate import MacHistory, classify, locate  # noqa: E402
from labswitch.drivers.base import Driver as BaseDriver  # noqa: E402
from labswitch.engine import DriverError, Refused  # noqa: E402

ID = os.environ.get("CONNECTOR_ID", "netmgmt")
PORT = int(os.environ.get("PORT", "8122"))
KEY = labconn.load_key(ID)
COLLECTION = "devices"
SCRAPE_USER = "_scrape"   # who the gateway's GET /metrics/m/netmgmt is signed as (gateway/lab/connectors.py)
FRESH_MIN_S = 30          # ?fresh=1 reads a device again at most this often
FRESH_WAIT_S = 25         # a fresh inventory waits this long for the devices, then answers with what it has
log = logging.getLogger(ID)


class Device:
    """One managed switch: its record (no secrets kept here beyond the driver), driver, engine and inventory cache."""

    def __init__(self, rec, driver=None, engine=None, error=None):
        self.rec, self.driver, self.engine, self.error = rec, driver, engine, error
        self.lock = threading.Lock()
        self.inv, self.at, self.inv_error, self.busy, self.seen, self.polling = None, 0.0, None, False, None, False
        # discovery reads (same schedule as the inventory): LLDP/CDP/MNDP neighbours, the MAC table
        self.nbrs, self.macs, self.macs_at, self.read_errors = None, None, None, {}
        # metrics() for /metrics: its own schedule when the driver implements it, else derived at each inventory read
        self.metrics, self.metrics_at, self.metrics_error, self.mpolling = None, 0.0, None, False
        # config backup (phase 3): the last run's outcome; `bat` = when it last ran (the schedule's clock)
        self.backup, self.bat, self.bpolling = {}, 0.0, False
        # firmware (phase 5): the driver's firmware() answer, read with each backup (and on demand)
        self.fw, self.fw_at, self.fw_error = None, 0.0, None

    @property
    def id(self):
        return self.rec["id"]

    def _setting(self, key):
        try:
            return int((CONF.current_settings() if CONF.key else CONF.settings).get(key) or 0)
        except (TypeError, ValueError):
            return 0

    def poll_s(self):
        e = registry.DRIVERS.get(self.rec["driver"]) or {}
        return max(30, self._setting("inventory_s") or e.get("poll_s", 300))

    def metrics_s(self):
        e = registry.DRIVERS.get(self.rec["driver"]) or {}
        return max(15, self._setting("metrics_s") or e.get("metrics_s") or 60)

    def up(self):
        """Did the device answer its last reads? (busy = it answered: a person is logged in)"""
        return bool(self.driver and self.seen and not self.error and not self.inv_error and not self.metrics_error)


STATE = {"devices": {}, "engines": {}, "files": None, "store": None, "store_why": "not configured", "kg": (0.0, {})}


# --- device records ---------------------------------------------------------------------------------------------
def _list(v):
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    return [x.strip() for x in str(v or "").split(",") if x.strip()]


def record(item):
    """A collection item → the device record the connector works with (the values stay inside the connector)."""
    v = dict(item.get("values") or {})
    return {"id": item["id"], "name": str(v.get("name") or item["id"]).strip(), "site": str(v.get("site") or "").strip(),
            "driver": str(v.get("driver") or "").strip(), "address": str(v.get("address") or "").strip(),
            "critical_ports": _list(v.get("critical_ports")), "port_labels": _list(v.get("port_labels")),
            "map_node": str(v.get("map_node") or "").strip(), "values": v}


def public(rec):
    """What an admin's browser may see of a device: no credentials, no transport secrets."""
    e = registry.DRIVERS.get(rec["driver"]) or {}
    return {"id": rec["id"], "name": rec["name"], "site": rec["site"], "driver": rec["driver"],
            "driverLabel": e.get("label", rec["driver"]), "vendor": e.get("vendor", ""), "address": rec["address"],
            "criticalPorts": rec["critical_ports"], "portLabels": rec["port_labels"], "mapNode": rec["map_node"],
            "singleSession": bool(e.get("single_session"))}


def _files_dir():
    if STATE["files"] is None:
        rd = labconn.runtime_dir(ID)
        STATE["files"] = rd if os.path.isdir(rd) and os.access(rd, os.W_OK) else tempfile.mkdtemp(prefix="netmgmt-")
    return STATE["files"]


def file_writer(dev_id, scratch=None):
    """files(name, text) → path of a private (0600) file for one device: ssh keys, known_hosts."""
    base = scratch or os.path.join(_files_dir(), re.sub(r"[^a-z0-9_-]", "_", dev_id))

    def files(name, text):
        os.makedirs(base, mode=0o700, exist_ok=True)
        path = os.path.join(base, re.sub(r"[^a-z0-9_.-]", "_", name))
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        return path
    return files


def _msg(e):
    """An exception's text (a KeyError's without the quotes str() adds)."""
    return str(e.args[0]) if isinstance(e, KeyError) and e.args else str(e)


def device_settings(rec):
    """The engine's settings for one device: the module's (rollback_s, protect_vlans) + the device's own ports."""
    def get():
        s = dict(CONF.current_settings() if CONF.key else CONF.settings)
        s["critical_ports"] = rec["critical_ports"]
        s["port_labels"] = rec["port_labels"]
        return s
    return get


def configure(values, conf=None):
    devices = {}
    conf = conf or CONF
    sd = labconn.state_dir(ID)
    for item in (conf.collections.get(COLLECTION) or []):
        rec = record(item)
        try:
            registry.check_address(rec["address"])
            drv = registry.build(rec["driver"], rec["values"], file_writer(rec["id"]))
        except (KeyError, ValueError, OSError) as e:
            log.warning("device %s: not usable: %s", rec["id"], e)
            devices[rec["id"]] = Device(rec, error=_msg(e))
            continue
        journal = os.path.join(sd, f"journal-{rec['id']}.jsonl") if os.path.isdir(sd) else None
        eng = Engine(rec["id"], drv, settings=device_settings(rec), journal_path=journal)
        eng.on_timer = lambda e, text: log.warning("rollback timer: %s", text)
        devices[rec["id"]] = Device(rec, drv, eng)
    STATE["devices"] = devices
    STATE["engines"] = {k: d.engine for k, d in devices.items() if d.engine}
    configure_store(values or {})
    load_backup_state(devices)
    if AUTOPOLL:   # the first inventory answer should not wait for every device
        for i, d in enumerate(devices.values()):
            if d.driver:
                d.polling = True
                threading.Timer(1.0 + 2.0 * i, poll, args=(d,)).start()


AUTOPOLL = __name__ == "__main__"   # tests read devices themselves


CONF = labconn.Config(ID, KEY, apply=configure)


# --- inventory --------------------------------------------------------------------------------------------------
def _num(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def summarize(raw):
    """A driver's inventory() answer or read() state → the inventory fields. inventory() returns the driver contract's
    shape (drivers/base.py: vendor, model, serial, firmware, hw_rev, uptime_s, poe {budget_w, used_w}, modules); older
    or odd drivers may give the common model (with "device"/"ports") or a flat dict of the model's device fields."""
    raw = raw if isinstance(raw, dict) else {}
    d = raw.get("device") if isinstance(raw.get("device"), dict) else raw
    if "hw_rev" in d or "uptime_s" in d or "poe" in d:   # the contract's names → the inventory row's
        poe = d.get("poe") if isinstance(d.get("poe"), dict) else {}
        d = {**d, "hardware": d.get("hardware") or d.get("hw_rev"),
             "uptime": d.get("uptime") if d.get("uptime") is not None else d.get("uptime_s"),
             "poeBudgetW": poe.get("budget_w"), "poeUsedW": poe.get("used_w")}
        if isinstance(d.get("extra"), dict):
            d.setdefault("mac", d["extra"].get("mac"))
            d.setdefault("name", d["extra"].get("name") or d["extra"].get("identity"))
    ports = raw.get("ports") if isinstance(raw.get("ports"), list) else None
    up = _num(raw.get("portsUp"))
    total = _num(raw.get("portsTotal"))
    if ports is not None:
        known = [p for p in ports if isinstance(p, dict) and p.get("up") is not None]
        up = sum(1 for p in known if p.get("up")) if known else up
        total = len(ports)
    out = {k: (str(d.get(k)) if d.get(k) not in (None, "") else None)
           for k in ("vendor", "model", "serial", "firmware", "hardware", "name", "location", "mac")}
    out.update(uptime=_num(d.get("uptime")), poeBudgetW=_num(d.get("poeBudgetW")), poeUsedW=_num(d.get("poeUsedW")),
               cpu=_num(d.get("cpu")), temp=_num(d.get("temp")), portsUp=up, portsTotal=total)
    for k in ("modules", "sfps"):
        if isinstance(raw.get(k), list) and raw[k]:
            out[k] = raw[k][:64]
    return out


def own(drv, name):
    """Does the driver implement `name` itself (not drivers/base.py's default, which derives it from read())?"""
    fn = getattr(type(drv), name, None)
    return callable(fn) and fn is not getattr(BaseDriver, name, None)


class Frozen(BaseDriver):
    """One read() answer as a driver: the base defaults derive neighbours, MAC table and metrics from it (no 2nd read)."""

    def __init__(self, state):
        self.state = state

    def read(self):
        return self.state


def poll(dev):
    """Read one device once (driver.inventory() when it has one, else read()). Never raises."""
    if not dev.driver:
        return
    with dev.lock:
        now = time.time()
        try:
            # the driver's own inventory() (cheap: SNMP / a few REST calls), else the common model from read()
            state = None if own(dev.driver, "inventory") else dev.driver.read()
            raw = dev.driver.inventory() if state is None else state
            dev.inv, dev.inv_error, dev.busy, dev.seen = summarize(raw), None, False, now
            discovery_reads(dev, state, now)
        except DriverError as e:
            if getattr(e, "busy", False):
                dev.busy, dev.inv_error = True, None   # a person is logged in: leave them alone, keep the last answer
            else:
                dev.inv_error, dev.busy = str(e)[:300], False
        except Exception as e:  # noqa: BLE001  (a driver bug must not take the connector down)
            log.exception("device %s: inventory read failed", dev.id)
            dev.inv_error, dev.busy = f"read failed ({e.__class__.__name__})", False
        finally:
            dev.at = time.time()
            dev.polling = False


HIST = MacHistory(per_device=288)   # MAC-table samples (in memory only: nothing is written to disk)


def _optional(dev, name, src):
    """One optional read: the driver's own method, else derived from `src` (a Frozen read() answer). A failure is kept
    per read and never fails the inventory; busy (a person is logged in) keeps the last answer."""
    try:
        if own(dev.driver, name):
            val = getattr(dev.driver, name)()
        elif src is not None:
            val = getattr(src, name)()
        else:
            return False, None
        dev.read_errors.pop(name, None)
        return True, val
    except DriverError as e:
        if not getattr(e, "busy", False):
            dev.read_errors[name] = str(e)[:300]
    except Exception as e:  # noqa: BLE001
        log.exception("device %s: %s() failed", dev.id, name)
        dev.read_errors[name] = f"{name}() failed ({e.__class__.__name__})"
    return False, None


def discovery_reads(dev, state, now):
    """After an inventory read (dev.lock held): neighbours + MAC table (+ metrics when the driver has no metrics() of
    its own), each from the driver's own method or derived from the same read() answer. A driver that has its own
    inventory() but not its own neighbors()/macs() is read() once more for them. The MAC table is sampled into HIST."""
    need_state = state is None and not (own(dev.driver, "neighbors") and own(dev.driver, "macs"))
    if need_state:
        try:
            state = dev.driver.read()
        except DriverError as e:
            if not getattr(e, "busy", False):
                dev.read_errors["read"] = str(e)[:300]
        except Exception as e:  # noqa: BLE001
            log.exception("device %s: read() for discovery failed", dev.id)
            dev.read_errors["read"] = f"read() failed ({e.__class__.__name__})"
    src = Frozen(state) if state is not None else None
    ok, val = _optional(dev, "neighbors", src)
    if ok:
        dev.nbrs = val
    ok, val = _optional(dev, "macs", src)
    if ok:
        dev.macs, dev.macs_at = val, now
        if val is not None:
            HIST.add(dev.id, val, at=now)
    if not own(dev.driver, "metrics") and src is not None:
        ok, val = _optional(dev, "metrics", src)
        if ok:
            dev.metrics, dev.metrics_at, dev.metrics_error = val, now, None


def poll_metrics(dev):
    """metrics() of a driver that has its own (counters; HP: SNMP only, never its web UI). Never raises."""
    with dev.lock:
        try:
            dev.metrics, dev.metrics_error = dev.driver.metrics(), None
        except DriverError as e:
            if not getattr(e, "busy", False):
                dev.metrics_error = str(e)[:300]
        except Exception as e:  # noqa: BLE001
            log.exception("device %s: metrics() failed", dev.id)
            dev.metrics_error = f"metrics() failed ({e.__class__.__name__})"
        finally:
            dev.metrics_at = time.time()
            dev.mpolling = False


def tick(now=None, start=None):
    """What is due now: the inventory (+ neighbours, MAC table) at the device's poll_s, metrics at its metrics_s (only
    for drivers with their own metrics()). `start(fn, dev)` runs one in the background (tests run it inline)."""
    now = time.time() if now is None else now
    start = start or (lambda fn, dev: threading.Thread(target=fn, args=(dev,), name=f"{fn.__name__}-{dev.id}",
                                                       daemon=True).start())
    for dev in list(STATE["devices"].values()):
        if not dev.driver:
            continue
        if not dev.polling and now - dev.at >= dev.poll_s():
            dev.polling = True
            start(poll, dev)
        if own(dev.driver, "metrics") and not dev.mpolling and now - dev.metrics_at >= dev.metrics_s():
            dev.mpolling = True
            start(poll_metrics, dev)
        if STATE["store"] and not dev.bpolling and now - dev.bat >= backup_s() and dev.seen:
            dev.bpolling = True
            start(backup_job, dev)


def scheduler(every=5.0):
    while True:
        time.sleep(every)
        try:
            if CONF.ready:
                tick()
        except Exception:  # noqa: BLE001
            log.exception("scheduler")


def _background(dev):
    t = threading.Thread(target=poll, args=(dev,), name=f"inv-{dev.id}", daemon=True)
    t.start()
    return t


def inventory_row(dev):
    e = registry.DRIVERS.get(dev.rec["driver"]) or {}
    inv = dev.inv or {}
    status = ("error" if dev.error or dev.inv_error else "busy" if dev.busy else "ok" if dev.seen else "unknown")
    return {**public(dev.rec), **{k: inv.get(k) for k in ("model", "serial", "firmware", "hardware", "uptime", "poeBudgetW",
                                                           "poeUsedW", "portsUp", "portsTotal", "cpu", "temp", "mac")},
            "vendor": inv.get("vendor") or e.get("vendor", ""), "sysName": inv.get("name"),
            **({k: inv[k] for k in ("modules", "sfps") if k in inv}),
            "lastSeen": dev.seen, "readAt": dev.at or None, "status": status, "busy": dev.busy,
            "error": dev.error or dev.inv_error, "pollS": dev.poll_s()}


def inventory(fresh=False, now=None):
    """Every device's row. Stale (or never read) ones are read in the background: the answer has what is known now
    (status "unknown" until the first read). `fresh` waits up to FRESH_WAIT_S for a new read, at most every
    FRESH_MIN_S per device."""
    now = now or time.time()
    waits = []
    for dev in STATE["devices"].values():
        if not dev.driver or dev.polling:
            continue
        age = now - dev.at
        if fresh and age >= FRESH_MIN_S:
            dev.polling = True
            waits.append(_background(dev))
        elif age >= dev.poll_s():
            dev.polling = True
            _background(dev)
    until = time.monotonic() + FRESH_WAIT_S
    for t in waits:
        t.join(max(0.0, until - time.monotonic()))
    return {"at": time.time(), "devices": [inventory_row(d) for d in STATE["devices"].values()]}


def devices_list():
    """GET /api/sw/devices: the switch API's list, with each device's record and status (no credentials)."""
    out = []
    for dev in STATE["devices"].values():
        row = inventory_row(dev)
        caps = None
        if dev.driver:
            try:
                caps = dev.driver.caps()
            except Exception:  # noqa: BLE001
                caps = None
        out.append({**{k: row[k] for k in ("id", "name", "site", "driver", "driverLabel", "vendor", "address", "criticalPorts",
                                           "portLabels", "mapNode", "singleSession", "status", "busy", "error", "lastSeen",
                                           "model", "portsUp", "portsTotal")},
                    "caps": caps})
    return out


# --- /metrics, the discovery overlay, "where is" ------------------------------------------------------------------
def label_map(items):
    """The device record's port labels (["1=uplink", "ether5: AP"]) → {port: label}."""
    out = {}
    for s in items or []:
        m = re.match(r"^\s*([^=:]+?)\s*[=:]\s*(.+?)\s*$", str(s))
        if m:
            out[m.group(1)] = m.group(2)
    return out


def metrics_text():
    """GET /metrics: Prometheus text of every device (labswitch.metrics.render) from what was read last: never reads
    a device itself (the scheduler does). Port labels from the device record go into the `label` label."""
    out = []
    for dev in STATE["devices"].values():
        inv = dev.inv or {}
        out.append({"id": dev.id, "up": dev.up(), "metrics": dev.metrics, "labels": label_map(dev.rec["port_labels"]),
                    "inventory": {"vendor": inv.get("vendor"), "model": inv.get("model"), "firmware": inv.get("firmware"),
                                  "serial": inv.get("serial"),
                                  "poe": {"budget_w": inv.get("poeBudgetW"), "used_w": inv.get("poeUsedW")}} if dev.inv else None})
    return prom.render(out) + config_metrics()


def host_hints(v):
    """The `hosts` setting: "lldp-name=node-id" entries (a list; newlines and ; separate too; a MAC or IP works as the
    name) → {name: node id}."""
    out = {}
    for s in (v if isinstance(v, list) else [v]):
        for part in re.split(r"[\n;,]", str(s or "")):
            m = re.match(r"^\s*([^=\s]+)\s*=\s*([A-Za-z0-9_.:-]{1,80})\s*$", part)
            if m:
                out[m.group(1)] = m.group(2)
    return out


def _ip(a):
    try:
        import ipaddress
        return str(ipaddress.ip_address(a))
    except ValueError:
        return None


def overlay_devices():
    """Every usable device as a discovery.build_overlay() input (from the last reads; nothing is read here)."""
    out = []
    for dev in STATE["devices"].values():
        if not dev.driver:
            continue
        inv = dev.inv or {}
        ports = [str(p.get("port")) for p in (dev.metrics or {}).get("ports") or [] if p.get("port") is not None]
        out.append(discovery.device_input(
            dev.id, node=dev.rec["map_node"] or dev.id, name=inv.get("name") or dev.rec["name"],
            macs_self=[m for m in (inv.get("mac"),) if m], ip=_ip(dev.rec["address"]), ports=ports or None,
            neighbors=dev.nbrs, macs=dev.macs))
    return out


def _hints():
    """The owner's `hosts` setting + each device's record name and address → its map node (LLDP names a switch by
    its sysName, which may differ from the name in the device list)."""
    s = CONF.current_settings() if CONF.key else CONF.settings
    h = {}
    for dev in STATE["devices"].values():
        node = dev.rec["map_node"] or dev.id
        for k in (dev.rec["name"], dev.rec["address"]):
            if k:
                h[k] = node
    h.update(host_hints(s.get("hosts")))
    return h


def unifi_clients(act, call=None):
    """UniFi's clients through the unifi module (connector.uses_credentials_of: the gateway calls it AS the person
    whose request brought `act`, with their rules) → (discovery/locate client rows, None) or (None, why not)."""
    u = (CONF.uses or {}).get("unifi") or {}
    if not u.get("ready"):
        return None, "the unifi module is off or not set up"
    if not act:
        return None, "no act token with this request"
    call = call or (lambda: labconn.call(ID, KEY, act, "unifi", "GET", "/api/overview", timeout=25))
    try:
        code, _h, body = call()
        data = json.loads(body or b"{}") if code == 200 else None
    except (OSError, ValueError) as e:
        return None, f"unifi: {e.__class__.__name__}"
    if not isinstance(data, dict):
        return None, f"unifi answered {code}"
    rows = []
    for c in data.get("clients") or []:
        if not isinstance(c, dict) or not c.get("mac"):
            continue
        r = {"mac": c["mac"], "ip": c.get("ip"), "hostname": c.get("hostname") or c.get("name"), "wired": bool(c.get("wired")),
             "vlan": c.get("vlan"), "last_seen": c.get("lastSeen")}
        if c.get("online") and c.get("uplink"):   # where it is now (an offline client only names its MAC/IP)
            if c.get("wired"):
                r.update(switch=c["uplink"], port=str(c["swPort"]) if c.get("swPort") is not None else None)
            else:
                r["ap"] = c["uplink"]
        rows.append(r)
    return rows, None


def topology_overlay(act=None, clients_call=None):
    """GET /api/topology/overlay: discovery.build_overlay over every device's neighbours and MAC table, compared with
    the map (topology.json from the gateway: manifest connector.topology), + UniFi clients when the unifi module can be
    asked. Only reports: nothing is ever written to the map."""
    clients, why = unifi_clients(act, clients_call)
    ov = discovery.build_overlay(overlay_devices(), topology=CONF.topology, clients=clients, hosts=_hints())
    reads = {d.id: {"neighbors": d.nbrs is not None, "macs": d.macs is not None, "at": d.seen,
                    **({"errors": dict(d.read_errors)} if d.read_errors else {})} for d in STATE["devices"].values()}
    return {**ov, "at": time.time(), "topology": CONF.topology is not None, "reads": reads,
            "clients": {"used": clients is not None, "count": len(clients or []), **({"why": why} if why else {})}}


def where_is(q, act=None, clients_call=None):
    """GET /api/locate?q=: a MAC, an IP or a host name → switch ports, from the current MAC tables, UniFi (IP/name →
    MAC, and its own wired/wireless uplink) and the in-memory MAC-table history."""
    q = str(q or "").strip()
    if not q or len(q) > 100:
        return 400, {"error": "q: a MAC, an IP address or a host name (at most 100 characters)"}
    clients, why = unifi_clients(act, clients_call)
    ov = discovery.build_overlay(overlay_devices(), hosts=_hints())
    uplinks = {}
    for p in ov["ports"]:
        if p["role"] == "uplink":
            uplinks.setdefault(p["device"], set()).add(p["port"])
    tables = {d.id: {"at": d.macs_at, "macs": d.macs} for d in STATE["devices"].values() if d.macs is not None}
    rows = locate(q, tables, clients=clients, history=HIST, uplinks={d.id: uplinks.get(d.id, set()) for d in STATE["devices"].values()})
    names = {d.id: d.rec["name"] for d in STATE["devices"].values()}
    labels = {d.id: label_map(d.rec["port_labels"]) for d in STATE["devices"].values()}
    for r in rows:
        r["deviceName"] = names.get(r["device"])
        r["portLabel"] = labels.get(r["device"], {}).get(str(r["port"]))
        r["moves"] = HIST.moves(r["mac"])[-10:] if r.get("mac") else []
    return 200, {"q": q, "kind": classify(q)[0], "results": rows[:50], "tables": len(tables), "samples": len(HIST),
                 "clients": {"used": clients is not None, **({"why": why} if why else {})}}


def ports_summary(dev_id):
    """GET /api/devices/<id>/ports: per port the LLDP neighbour(s) and how many MACs it has (from the last reads)."""
    dev = STATE["devices"].get(dev_id)
    if not dev:
        return 404, {"error": "no such device"}
    ports = {}
    for n in dev.nbrs or []:
        p = ports.setdefault(str(n.get("local_port")), {"neighbors": [], "macs": 0})
        p["neighbors"].append({k: n.get(k) for k in ("sys_name", "port_id", "port_desc", "chassis_id", "mgmt_addr", "caps", "proto")})
    for m in dev.macs or []:
        ports.setdefault(str(m.get("port")), {"neighbors": [], "macs": 0})["macs"] += 1
    return 200, {"device": dev_id, "at": dev.seen, "macsAt": dev.macs_at, "neighbors": dev.nbrs is not None,
                 "macTable": dev.macs is not None, "ports": ports, "errors": dict(dev.read_errors)}


# --- config backups (phase 3) -------------------------------------------------------------------------------------
BACKUP_DEFAULT_S = 6 * 3600
BUSY_RETRY_S = 600


def _settings():
    return CONF.current_settings() if CONF.key else CONF.settings


def backup_s():
    try:
        v = int(_settings().get("backup_s") or 0)
    except (TypeError, ValueError):
        v = 0
    return max(3600, v or BACKUP_DEFAULT_S)


def configure_store(values, make=configs.Store):
    """The module config's backup_url / backup_repo / backup_token → STATE["store"] (None + why when not set)."""
    url, repo, tok = (str(values.get(k) or "").strip() for k in ("backup_url", "backup_repo", "backup_token"))
    STATE["store"], STATE["kg"] = None, (0.0, {})
    if not (url and repo and tok):
        STATE["store_why"] = "config backups are off: set backup_url, backup_repo and backup_token (module config)"
        return
    if not re.match(r"^https?://[A-Za-z0-9.-]+(:\d+)?/?$", url):
        STATE["store_why"] = "backup_url: http(s)://host[:port] of the Forgejo server"
        return
    try:
        STATE["store"], STATE["store_why"] = make(url, repo, tok), None
    except configs.StoreError as e:
        STATE["store_why"] = str(e)


def _backup_state_path():
    sd = labconn.state_dir(ID)
    return os.path.join(sd, "backups.json") if os.path.isdir(sd) else None


def load_backup_state(devices):
    p = _backup_state_path()
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f) if p else {}
    except (OSError, ValueError, TypeError):
        data = {}
    for k, dev in devices.items():
        b = data.get(k)
        if isinstance(b, dict):
            dev.backup = b
            dev.bat = float(b.get("at") or 0)


def save_backup_state():
    p = _backup_state_path()
    if not p:
        return
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({k: d.backup for k, d in STATE["devices"].items() if d.backup}, f)
    os.replace(tmp, p)


def known_good(fresh=False):
    """{device: {commit, blob, at, by}} from the repository's known-good.json (cached 5 min)."""
    at, kg = STATE["kg"]
    if STATE["store"] and (fresh or time.time() - at > 300):
        try:
            kg = STATE["store"].known_good()[0]
            STATE["kg"] = (time.time(), kg)
        except configs.StoreError:
            pass
    return kg


def device_secrets(dev):
    v = dev.rec.get("values") or {}
    return [v.get(k) for k in ("password", "community") if isinstance(v.get(k), str)]


def read_firmware(dev):
    """The driver's firmware() (read-only) into dev.fw. Caller holds dev.lock."""
    try:
        dev.fw, dev.fw_error = dev.driver.firmware(), None
    except DriverError as e:
        if not getattr(e, "busy", False):
            dev.fw_error = str(e)[:300]
    except Exception as e:  # noqa: BLE001
        log.exception("device %s: firmware() failed", dev.id)
        dev.fw_error = f"firmware() failed ({e.__class__.__name__})"
    dev.fw_at = time.time()


def backup(dev, by="schedule", store=None):
    """Export one device's config (read-only), redact it, and commit it to the repository when it changed. Never
    raises; the outcome is dev.backup = {ok, at, lastOk, changed, changedAt, commit, blob, drift, error, busy}."""
    store = store or STATE["store"]
    now = time.time()
    b = dict(dev.backup or {})
    if not store:
        return {"ok": False, "error": STATE["store_why"]}
    with dev.lock:
        try:
            text = configs.redact(dev.driver.export_config(), device_secrets(dev))
            read_firmware(dev)
        except NotImplementedError as e:
            b.update(ok=False, at=now, error=str(e)[:300], supported=False, busy=False)
            dev.backup, dev.bat = b, now
            return b
        except DriverError as e:
            if getattr(e, "busy", False):   # a person is in the web UI: leave them alone, try again in 10 minutes
                b.update(busy=True, tried=now)
                dev.backup, dev.bat = b, now - backup_s() + BUSY_RETRY_S
                return b
            b.update(ok=False, at=now, error=_scrub(e, dev.rec.get("values") or {}), busy=False)
            dev.backup, dev.bat = b, now
            return b
        except Exception as e:  # noqa: BLE001
            log.exception("device %s: export_config() failed", dev.id)
            b.update(ok=False, at=now, error=f"export failed ({e.__class__.__name__})", busy=False)
            dev.backup, dev.bat = b, now
            return b
    path = configs.Store.path_of(dev.id)
    try:
        if STATE.get("checked") is not store:   # once per store: it must be private and writable
            r = store.check()
            if not r["private"] or not r["push"]:
                raise configs.StoreError(f"{store.repo} is {'public' if not r['private'] else 'not writable with this token'}"
                                         ": nothing stored")
            STATE["checked"] = store
        old, sha = store.get(path)
        changed = old != text
        if changed:
            what = "first backup" if old is None else "config changed"
            r = store.put(path, text, f"{dev.id} ({dev.rec['name']}): {what} ({by})", sha)
            b.update(commit=r.get("commit"), blob=r.get("blob") or configs.git_blob_sha(text), changedAt=now)
            if old is not None:
                b["lastDiff"] = list(configs.diff_stat(configs.diff(old, text)))
        else:
            b.setdefault("blob", sha)
            if not b.get("commit"):
                hist = store.history(path, limit=1)
                b["commit"] = hist[0]["commit"] if hist else None
                b.setdefault("changedAt", None)
        kg = known_good(fresh=changed).get(dev.id) or {}
        b.update(ok=True, at=now, lastOk=now, changed=changed, error=None, busy=False, supported=True, bytes=len(text),
                 drift=(None if not kg.get("blob") else kg["blob"] != b.get("blob")), knownGood=kg.get("commit"))
    except configs.StoreError as e:
        b.update(ok=False, at=now, error=f"repository: {e}"[:300], busy=False)
    dev.backup, dev.bat = b, now
    return b


def backup_job(dev):
    try:
        backup(dev)
        save_backup_state()
    except Exception:  # noqa: BLE001
        log.exception("device %s: backup job", dev.id)
    finally:
        dev.bpolling = False


def config_status():
    """GET /api/config: is the backup repository set up, and per device the last backup's outcome."""
    kg = known_good()
    rows = []
    for dev in STATE["devices"].values():
        b = dev.backup or {}
        k = kg.get(dev.id) or {}
        rows.append({"id": dev.id, "name": dev.rec["name"], "driver": dev.rec["driver"], "ok": b.get("ok"), "at": b.get("at"),
                     "lastOk": b.get("lastOk"), "changed": b.get("changed"), "changedAt": b.get("changedAt"),
                     "commit": b.get("commit"), "drift": b.get("drift"), "knownGood": k.get("commit"),
                     "knownGoodAt": k.get("at"), "knownGoodBy": k.get("by"), "error": b.get("error"), "busy": b.get("busy"),
                     "supported": b.get("supported"), "running": dev.bpolling, "lastDiff": b.get("lastDiff"),
                     "next": (dev.bat + backup_s()) if STATE["store"] else None})
    s = STATE["store"]
    return {"configured": s is not None, "why": STATE["store_why"], "repo": s.repo if s else None,
            "web": f"{s.url}/{s.repo}" if s else None, "intervalS": backup_s(), "devices": rows}


def _store_or_error():
    if not STATE["store"]:
        return None, (503, {"error": STATE["store_why"]})
    return STATE["store"], None


def config_history(dev_id):
    dev = STATE["devices"].get(dev_id)
    if not dev:
        return 404, {"error": "no such device"}
    store, err = _store_or_error()
    if err:
        return err
    try:
        hist = store.history(configs.Store.path_of(dev_id), limit=50)
    except configs.StoreError as e:
        return 502, {"error": str(e)}
    kg = known_good().get(dev_id) or {}
    return 200, {"device": dev_id, "commits": hist, "knownGood": kg.get("commit"), "backup": dev.backup or {}}


def config_text(dev_id, commit=None):
    if dev_id not in STATE["devices"]:
        return 404, {"error": "no such device"}
    store, err = _store_or_error()
    if err:
        return err
    path = configs.Store.path_of(dev_id)
    try:
        text = store.at(path, commit) if commit else store.get(path)[0]
    except configs.StoreError as e:
        return 400 if "bad commit" in str(e) else 502, {"error": str(e)}
    if text is None:
        return 404, {"error": "no backup at that commit" if commit else "no backup yet"}
    return 200, {"device": dev_id, "commit": commit, "text": text}


def config_diff(dev_id, frm=None, to=None):
    """Unified diff between two commits of a device's file. Defaults: to = the newest, from = the one before it;
    from=known-good diffs against the owner's known-good mark."""
    if dev_id not in STATE["devices"]:
        return 404, {"error": "no such device"}
    store, err = _store_or_error()
    if err:
        return err
    path = configs.Store.path_of(dev_id)
    try:
        hist = store.history(path, limit=50)
        if not hist:
            return 404, {"error": "no backup yet"}
        to = to or hist[0]["commit"]
        if frm == "known-good":
            frm = (known_good(fresh=True).get(dev_id) or {}).get("commit")
            if not frm:
                return 404, {"error": "no commit is marked known-good for this device"}
        if not frm:
            i = next((n for n, c in enumerate(hist) if c["commit"] == to), None)
            frm = hist[i + 1]["commit"] if i is not None and i + 1 < len(hist) else None
        a = store.at(path, frm) if frm else ""
        b = store.at(path, to)
    except configs.StoreError as e:
        return 400 if "bad commit" in str(e) else 502, {"error": str(e)}
    d = configs.diff(a or "", b or "", f"{dev_id}@{(frm or 'empty')[:10]}", f"{dev_id}@{to[:10]}")
    plus, minus = configs.diff_stat(d)
    return 200, {"device": dev_id, "from": frm, "to": to, "diff": d, "plus": plus, "minus": minus}


def mark_known_good(dev_id, body, claims):
    dev = STATE["devices"].get(dev_id)
    if not dev:
        return 404, {"error": "no such device"}
    store, err = _store_or_error()
    if err:
        return err
    commit = str((body or {}).get("commit") or "").strip()
    path = configs.Store.path_of(dev_id)
    try:
        if not commit:
            hist = store.history(path, limit=1)
            commit = hist[0]["commit"] if hist else ""
        text = store.at(path, commit) if commit else None
        if text is None:
            return 404, {"error": "no backup at that commit"}
        who = str((claims or {}).get("u") or "owner")
        store.mark_known_good(dev_id, commit, configs.git_blob_sha(text), who, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    except configs.StoreError as e:
        return 400 if "bad commit" in str(e) else 502, {"error": str(e)}
    kg = known_good(fresh=True).get(dev_id) or {}
    if dev.backup.get("blob"):
        dev.backup["drift"] = kg.get("blob") != dev.backup["blob"]
        dev.backup["knownGood"] = kg.get("commit")
        save_backup_state()
    return 200, {"device": dev_id, "knownGood": kg}


def backup_now(dev_id, claims):
    dev = STATE["devices"].get(dev_id)
    if not dev:
        return 404, {"error": "no such device"}
    if not dev.driver:
        return 502, {"error": f"device {dev_id} is not usable: {dev.error}"}
    if not STATE["store"]:
        return 503, {"error": STATE["store_why"]}
    if dev.bpolling:
        return 409, {"error": "a backup of this device is running"}
    dev.bpolling = True
    try:
        b = backup(dev, by=f"by {str((claims or {}).get('u') or 'owner')}")
        save_backup_state()
    finally:
        dev.bpolling = False
    return (200 if b.get("ok") or b.get("busy") else 502), {"device": dev_id, "backup": b}


def config_metrics():
    """The phase 3/5 families for /metrics (from the last runs; nothing is read here)."""
    x = prom.Exposition()
    x.family("netmgmt_config_backup_ok", "gauge", "Whether the last config backup of the device succeeded (1) or not (0).")
    x.family("netmgmt_config_backup_last_success_timestamp_seconds", "gauge", "When the last config backup succeeded.")
    x.family("netmgmt_config_last_change_timestamp_seconds", "gauge", "When the stored config last changed.")
    x.family("netmgmt_config_drift", "gauge", "The config differs from the commit marked known-good (1) or not (0).")
    x.family("netmgmt_firmware_outdated", "gauge", "A newer firmware is known (1) or the device runs the latest (0).")
    for dev in sorted(STATE["devices"].values(), key=lambda d: d.id):
        lab = {"device": dev.id}
        b = dev.backup or {}
        if STATE["store"] and b.get("supported") is not False and b.get("ok") is not None:
            x.sample("netmgmt_config_backup_ok", lab, bool(b.get("ok")))
        x.sample("netmgmt_config_backup_last_success_timestamp_seconds", lab, b.get("lastOk"))
        x.sample("netmgmt_config_last_change_timestamp_seconds", lab, b.get("changedAt"))
        if b.get("drift") is not None:
            x.sample("netmgmt_config_drift", lab, bool(b["drift"]))
        if dev.fw:
            o = fwlib.assess(dev.rec["driver"], dev.fw).get("outdated")
            if o is not None:
                x.sample("netmgmt_firmware_outdated", lab, bool(o))
    return x.text()


# --- firmware (phase 5, read-only) --------------------------------------------------------------------------------
def impact(dev):
    """What goes down while the device reboots: its critical ports (with labels), MACs behind it, an uplink."""
    labels = label_map(dev.rec["port_labels"])
    crit = [f"{p} ({labels[p]})" if labels.get(p) else p for p in dev.rec["critical_ports"]]
    return {"critical": crit, "macs": len(dev.macs or []), "uplink": any("uplink" in (labels.get(p) or "").lower()
                                                                          for p in dev.rec["critical_ports"])}


def firmware_status(fresh=False):
    """GET /api/firmware: per device the running firmware, the latest known, end of support and the manual upgrade
    steps. Reads firmware() only when it was never read (or ?fresh=1, at most every FRESH_MIN_S); never upgrades."""
    rows = []
    for dev in STATE["devices"].values():
        if dev.driver and (dev.fw is None or fresh) and time.time() - dev.fw_at >= FRESH_MIN_S:
            if dev.lock.acquire(timeout=FRESH_WAIT_S):
                try:
                    read_firmware(dev)
                finally:
                    dev.lock.release()
        a = fwlib.assess(dev.rec["driver"], dev.fw or {"current": (dev.inv or {}).get("firmware")}, impact(dev))
        rows.append({"id": dev.id, "name": dev.rec["name"], "driver": dev.rec["driver"],
                     "model": (dev.fw or {}).get("model") or (dev.inv or {}).get("model"), "readAt": dev.fw_at or None,
                     "error": dev.fw_error, **a})
    return {"at": time.time(), "devices": rows, "automatic": False,
            "note": "read-only: the lab never downloads or installs firmware; upgrade by hand with the steps shown"}


# --- port templates (phase 4; live apply OFF by default) ------------------------------------------------------------
def live_apply():
    return _settings().get("templates_live_apply") is True


def templates_list():
    try:
        t = tpls.parse(_settings().get("port_templates"))
        why = None
    except (tpls.TemplateError, ValueError) as e:
        t, why = tpls.parse(None), f"port_templates: {e}"
    return {"templates": list(t.values()), "liveApply": live_apply(), "error": why,
            "note": "preview only: applying templates to the switches is disabled (setting templates_live_apply)"
            if not live_apply() else "live apply is ON (owner setting templates_live_apply)"}


def templates_plan(body):
    """POST /api/templates/plan {template, targets: [{device, ports}]}: ONE change set, previewed per device with the
    engine's plan (reads the device; changes nothing). → {changeset, template, devices: [{device, plan|error,
    skipped}], liveApply}."""
    body = body if isinstance(body, dict) else {}
    try:
        all_t = tpls.parse(_settings().get("port_templates"))
        tpl = all_t.get(str(body.get("template") or ""))
        if not tpl:
            return 400, {"error": f"no template {body.get('template')!r} (known: {', '.join(all_t)})"}
        targets = tpls.targets_of(body)
    except (tpls.TemplateError, ValueError) as e:
        return 400, {"error": str(e)}
    out = []
    for t in targets:
        dev = STATE["devices"].get(t["device"])
        row = {"device": t["device"], "ports": t["ports"]}
        if not dev or not dev.engine:
            out.append({**row, "error": "no such device" if not dev else f"not usable: {dev.error}"})
            continue
        try:
            changes, skipped = tpls.expand(tpl, t["ports"], dev.driver.caps())
            row["skipped"] = [{"field": f, "why": w} for f, w in skipped]
            row["changes"] = changes
            row["plan"] = dev.engine.plan({"changes": changes}) if changes else None
        except Refused as e:
            row["error"] = e.message
        out.append(row)
    return 200, {"changeset": tpls.changeset_id(tpl["name"], targets), "template": tpl, "devices": out,
                 "liveApply": live_apply(), "dryRun": True}


def templates_apply(body, claims):
    """POST /api/templates/apply: refused (403) while templates_live_apply is off (the default: preview only). With it on: per device the engine's guarded apply
    (hash from the preview, the critical ack, the rollback timer), journal entries linked by the change-set id."""
    if not live_apply():
        return 403, {"error": "applying port templates to the switches is disabled: this build previews only (module "
                              "setting templates_live_apply is off)", "liveApply": False}
    body = body if isinstance(body, dict) else {}
    code, plan = templates_plan(body)
    if code != 200:
        return code, plan
    acks = body.get("acks") if isinstance(body.get("acks"), dict) else {}
    hashes = body.get("hashes") if isinstance(body.get("hashes"), dict) else {}
    results = []
    for row in plan["devices"]:
        if row.get("error") or not row.get("plan") or not row["plan"]["steps"]:
            results.append({"device": row["device"], "status": "skipped", "error": row.get("error")})
            continue
        eng = STATE["devices"][row["device"]].engine
        try:
            entry, _audit = eng.apply({"changes": row["changes"], "hash": hashes.get(row["device"]),
                                       "ack": acks.get(row["device"]), "changeset": plan["changeset"]}, claims)
            results.append({"device": row["device"], "status": entry["status"], "change": entry["id"]})
        except Refused as e:
            results.append({"device": row["device"], "status": "refused", "code": e.code, "error": e.message})
    return 200, {"changeset": plan["changeset"], "results": results}


# --- the per-device test and detect -------------------------------------------------------------------------------
def _scrub(text, values):
    """No credential in a message, even if a driver or library put one there."""
    text = str(text)
    for k, v in values.items():
        if k in ("password", "community", "ssh_key") and isinstance(v, str) and len(v) >= 3:
            text = text.replace(v, "•••")
    return text[:300]


def validate_device(values):
    """The candidate values of one device → {ok, detail} or {ok: false, error}. Builds the driver and runs probe()
    (or read()); never writes anything to the device. Key files live in a scratch directory removed afterwards."""
    drv_name = str(values.get("driver") or "")
    if drv_name not in registry.DRIVERS:
        return {"ok": False, "error": f"unknown driver {drv_name!r} (known: {', '.join(registry.names())})"}
    try:
        registry.check_address(values.get("address"))
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    scratch = tempfile.mkdtemp(prefix="netmgmt-test-", dir=_files_dir())
    try:
        try:
            drv = registry.build(drv_name, values, file_writer("test", scratch))
        except (ValueError, KeyError) as e:
            return {"ok": False, "error": _scrub(_msg(e), values)}
        busy = {"ok": True, "detail": "reachable, but another admin is logged in right now: the password was not "
                                     "tested (left them alone)"}
        try:
            # probe() (the contract: {ok, detail, error, busy, vendor, model, firmware}, never raises) when the driver
            # has its own, else read()
            raw = drv.probe() if own(drv, "probe") else drv.read()
        except DriverError as e:
            if getattr(e, "busy", False):
                return busy
            return {"ok": False, "error": _scrub(e, values)}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"the driver failed ({e.__class__.__name__})"}
        if isinstance(raw, dict) and "ok" in raw and "device" not in raw:     # a probe() answer
            if raw.get("ok") is False:
                return busy if raw.get("busy") else {"ok": False, "error": _scrub(raw.get("error") or "the device refused", values)}
            bits = [x for x in (raw.get("vendor") or registry.DRIVERS[drv_name]["vendor"], raw.get("model"),
                                raw.get("firmware") and f"firmware {raw['firmware']}") if x]
            detail = " · ".join(bits)
            if raw.get("detail"):
                detail = f"{detail}: {raw['detail']}" if detail else raw["detail"]
            return {"ok": True, "detail": _scrub(detail or "answered", values)}
        inv = summarize(raw)
        bits = [x for x in (inv.get("vendor") or registry.DRIVERS[drv_name]["vendor"], inv.get("model"),
                            inv.get("firmware") and f"firmware {inv['firmware']}") if x]
        if inv.get("portsTotal"):
            bits.append(f"{inv['portsTotal']} ports")
        if inv.get("name"):
            bits.append(f"\"{inv['name']}\"")
        return {"ok": True, "detail": _scrub(" · ".join(bits) or "answered", values)}
    finally:
        for root, dirs, fs in os.walk(scratch, topdown=False):
            for f in fs:
                try:
                    os.unlink(os.path.join(root, f))
                except OSError:
                    pass
            for d in dirs:
                try:
                    os.rmdir(os.path.join(root, d))
                except OSError:
                    pass
        try:
            os.rmdir(scratch)
        except OSError:
            pass


def detect(body, run=probes.detect):
    """POST /api/devices/_detect {address, community?} → {address, ip, suggestions, evidence, errors}."""
    body = body if isinstance(body, dict) else {}
    try:
        addr = registry.check_address(body.get("address"))
    except ValueError as e:
        return 400, {"error": str(e)}
    community = body.get("community") or ""
    if not isinstance(community, str) or len(community) > 64:
        return 400, {"error": "community: text, at most 64 characters"}
    try:
        ev = run(addr, community)
    except probes.ProbeError as e:
        return 400, {"error": str(e)}
    known = [d.id for d in STATE["devices"].values() if d.rec["address"] in (addr, ev.get("ip"))]
    pages = [{k: v for k, v in h.items() if k != "text"} for h in ev.get("http") or [] if isinstance(h, dict)]
    return 200, {"address": addr, "ip": ev.get("ip"), "suggestions": registry.match(ev),   # page text: for matching only
                 "evidence": {"snmp": ev.get("snmp"), "http": pages, "ssh": ev.get("ssh")}, "errors": ev.get("errors") or {},
                 "existing": known}


# --- HTTP ---------------------------------------------------------------------------------------------------------
def drivers_public():
    return {"drivers": registry.public(MANIFEST_FIELDS), "common": list(registry.COMMON_FIELDS)}


def _manifest_fields():
    for p in (os.path.join(os.path.dirname(__file__), "..", "..", "modules", ID, "manifest.json"),
              os.path.join(os.path.dirname(__file__), "..", "manifest.json")):   # bundled / installed from a catalog
        try:
            with open(p, encoding="utf-8") as f:
                m = json.load(f)
            return next(c["fields"] for c in m["config"]["collections"] if c["key"] == COLLECTION)
        except (OSError, ValueError, KeyError, StopIteration):
            continue
    return []


MANIFEST_FIELDS = _manifest_fields()


def dispatch(method, path, query, body, claims, act=None):
    """→ (status, obj, headers) for one signed request (after the config is loaded). `act`: the X-Lab-Act token the
    gateway sent with it (calls to the unifi module as this person)."""
    q = urllib.parse.parse_qs(query)
    if method == "GET" and path == "/api/drivers":
        return 200, drivers_public(), {}
    if method == "GET" and path == "/api/topology/overlay":
        return 200, topology_overlay(act), {}
    if method == "GET" and path == "/api/locate":
        code, obj = where_is((q.get("q") or [""])[0], act)
        return code, obj, {}
    m = re.match(r"^/api/devices/([A-Za-z0-9_.-]{1,64})/ports$", path)
    if method == "GET" and m:
        code, obj = ports_summary(m.group(1))
        return code, obj, {}
    if method == "GET" and path == "/api/inventory":
        return 200, inventory(fresh=q.get("fresh") == ["1"]), {}
    owner = bool(claims) and (claims.get("r") == "owner" or bool(claims.get("a")))
    # config backups (phase 3)
    if method == "GET" and path == "/api/config":
        return 200, config_status(), {}
    m = re.match(r"^/api/devices/([A-Za-z0-9_.-]{1,64})/config(/history|/diff|/backup|/known-good)?$", path)
    if m:
        dev_id, sub = m.group(1), m.group(2) or ""
        one = lambda k: (q.get(k) or [None])[0]  # noqa: E731
        if method == "GET" and sub == "":
            code, obj = config_text(dev_id, one("commit"))
        elif method == "GET" and sub == "/history":
            code, obj = config_history(dev_id)
        elif method == "GET" and sub == "/diff":
            code, obj = config_diff(dev_id, one("from"), one("to"))
        elif method == "POST" and sub in ("/backup", "/known-good"):
            if not owner:
                return 403, {"error": "owner only"}, {}
            try:
                data = json.loads(body or b"{}")
            except ValueError:
                return 400, {"error": "bad JSON"}, {}
            code, obj = backup_now(dev_id, claims) if sub == "/backup" else mark_known_good(dev_id, data, claims)
        else:
            return 404, {"error": "not found"}, {}
        return code, obj, {}
    # firmware (phase 5, read-only)
    if method == "GET" and path == "/api/firmware":
        return 200, firmware_status(fresh=q.get("fresh") == ["1"]), {}
    # port templates (phase 4; preview only unless templates_live_apply)
    if method == "GET" and path == "/api/templates":
        return 200, templates_list(), {}
    if method == "POST" and path in ("/api/templates/plan", "/api/templates/apply"):
        try:
            data = json.loads(body or b"{}")
        except ValueError:
            return 400, {"error": "bad JSON"}, {}
        if path.endswith("/plan"):
            code, obj = templates_plan(data)
        else:
            if not owner:
                return 403, {"error": "owner only"}, {}
            code, obj = templates_apply(data, claims)
        return code, obj, {}
    if method == "GET" and path in ("/api/sw/devices", "/api/sw/devices/"):
        return 200, devices_list(), {}
    if method == "POST" and path == "/api/devices/_detect":
        if not claims or not (claims.get("r") == "owner" or claims.get("a")):
            return 403, {"error": "detect is owner-only"}, {}
        try:
            data = json.loads(body or b"{}")
        except ValueError:
            return 400, {"error": "bad JSON"}, {}
        code, obj = detect(data)
        return code, obj, {}
    if path.startswith("/api/sw/"):
        try:
            data = json.loads(body or b"{}") if method == "POST" else None
        except ValueError:
            return 400, {"error": "bad JSON"}, {}
        m = re.match(r"^/api/sw/devices/([A-Za-z0-9_.-]{1,64})(?:/|$)", path)
        dev = STATE["devices"].get(m.group(1)) if m else None
        if dev and not dev.engine:
            return 502, {"error": f"device {dev.id} is not usable: {dev.error}"}, {}
        r = http_route(STATE["engines"], method, path, data, claims)
        if r is None:
            return 404, {"error": "not found"}, {}
        code, obj, hdr = r
        if code < 400 and dev and method == "POST" and ("/apply" in path or "/changes/" in path):
            dev.at = 0.0   # the inventory reads it again soon
        return code, obj, {k: json.dumps(v) for k, v in hdr.items()}   # ASCII-safe (the audit text has arrows)
    return 404, {"error": "not found"}, {}


def validate_store(values, make=configs.Store):
    """The module config test: the config-backup repository (optional). Reads only: the repository's metadata."""
    url, repo, tok = (str(values.get(k) or "").strip() for k in ("backup_url", "backup_repo", "backup_token"))
    if not (url or repo or tok):
        return {"ok": True, "detail": "config backups off (no repository set); test each device in its own form"}
    if not (url and repo and tok):
        return {"ok": False, "error": "config backups need all three: backup_url, backup_repo, backup_token"}
    if not re.match(r"^https?://[A-Za-z0-9.-]+(:\d+)?/?$", url):
        return {"ok": False, "error": "backup_url: http(s)://host[:port] of the Forgejo server"}
    try:
        r = make(url, repo, tok).check()
    except configs.StoreError as e:
        return {"ok": False, "error": _scrub(e, {"password": tok})}
    if not r["push"]:
        return {"ok": False, "error": f"{repo}: the token can read but not write it"}
    if not r["private"]:
        return {"ok": False, "error": f"{repo} is PUBLIC: config backups go only to a private repository"}
    return {"ok": True, "detail": f"{repo}: private, writable"}


def validate_body(claims, body):
    """POST /api/_validate: a device's test (the gateway sends {collection, item, values})."""
    it = labconn.candidate_item(claims, body)
    if it is None:
        vals = labconn.candidate(claims, body)   # owner only, like every test
        return validate_store(vals)
    coll, _item, values = it
    if coll != COLLECTION:
        return {"ok": False, "error": f"no collection {coll!r}"}
    return validate_device(values)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        log.debug(fmt, *args)

    def _send(self, code, obj, headers=None):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _text(self, code, text, ctype):
        data = text.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _claims(self):
        if self.client_address[0] != "127.0.0.1":
            return None
        return labauth.verify(self.headers.get(labauth.HEADER), KEY, ID)

    def _handle(self, method):
        u = urllib.parse.urlsplit(self.path)
        if u.path == "/healthz" and method == "GET":
            return self._send(200, {"ok": True, "config": CONF.ready, "devices": len(STATE["devices"])})
        claims = self._claims()
        if not claims:
            return self._send(401, {"error": "lab signature required"})
        if u.path == "/metrics" and method == "GET":
            # the gateway's scrape pass-through (GET /metrics/m/netmgmt, backend.metrics) signs as "_scrape"
            if not (claims.get("u") == SCRAPE_USER or labauth.at_least(claims, "admin")):
                return self._send(403, {"error": "metrics: the scrape identity or an admin"})
            if not CONF.ready:
                return self._send(503, {"error": CONF.why()})
            return self._text(200, metrics_text(), prom.CONTENT_TYPE)
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if method == "POST" and 0 < n <= 256 * 1024 else b""
        if u.path == "/api/_validate" and method == "POST":
            try:
                return self._send(200, validate_body(claims, json.loads(body or b"{}")))
            except PermissionError as e:
                return self._send(403, {"error": str(e)})
            except ValueError as e:
                return self._send(400, {"error": str(e)})
        if not CONF.ready:
            return self._send(503, {"error": CONF.why()})
        try:
            code, obj, hdr = dispatch(method, u.path, u.query, body, claims, self.headers.get(labconn.ACT_HEADER))
        except Refused as e:
            code, obj, hdr = e.code, {"error": e.message}, {}
        self._send(code, obj, hdr)

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")


class PooledHTTPServer(ThreadingHTTPServer):
    request_queue_size = 128   # Python's default is 5: a burst of requests waited seconds for TCP retries
    daemon_threads = True
    pool = ThreadPoolExecutor(max_workers=8)

    def process_request(self, request, client_address):
        self.pool.submit(self.process_request_thread, request, client_address)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    log.info("connector %s on 127.0.0.1:%s (key %s)", ID, PORT, "ok" if KEY else "MISSING")
    CONF.start()
    threading.Thread(target=scheduler, name="scheduler", daemon=True).start()
    PooledHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()

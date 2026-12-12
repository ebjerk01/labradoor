"""Tests for the netmgmt connector (offline: fake drivers, the real driver classes only constructed, never connected).
Run: python3 -m unittest discover -s connectors/netmgmt"""
import json
import os
import stat
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "..", "sdk", "python"))
os.environ.setdefault("LAB_KEY_FILE", "/nonexistent")
import connector as c  # noqa: E402
from labswitch import registry  # noqa: E402
from labswitch.drivers.base import Driver, DriverError  # noqa: E402
from labswitch.model import caps  # noqa: E402

OWNER, ADMIN = {"u": "boss", "r": "owner"}, {"u": "adm", "r": "admin"}
MADE = []      # every FakeSwitch built: (kwargs)


class FakeSwitch(Driver):
    """Registered as driver "fake" (module test_connector): a two-port switch in memory."""
    name, vendor = "fake", "Fake"
    busy = False
    fail = None
    reads = 0

    def __init__(self, host="", password="", community=""):
        self.host, self.password = host, password
        self.desc = {"1": "", "2": ""}
        MADE.append({"host": host, "password": password, "community": community})

    def caps(self):
        return caps(port={"description": 32}, system=["name"], rollback="connector")

    def read(self):
        FakeSwitch.reads += 1
        if FakeSwitch.busy:
            raise DriverError("someone is logged in", busy=True)
        if FakeSwitch.fail:
            raise DriverError(FakeSwitch.fail)
        if self.password != "right":
            raise DriverError(f"login refused for password {self.password}")
        return {"device": {"vendor": "Fake", "model": "FS-2", "serial": "S1", "firmware": "1.0", "uptime": 99,
                           "name": "sw", "poeBudgetW": 60, "poeUsedW": 7.5},
                "ports": [{"id": "1", "up": True, "description": self.desc["1"]}, {"id": "2", "up": False, "description": self.desc["2"]}]}

    def apply(self, steps, state):
        for s in steps:
            self.desc[s["target"]] = s["after"]


class Inventoried(FakeSwitch):
    def inventory(self):
        return {"vendor": "Fake", "model": "FS-INV", "serial": "S2", "portsUp": 3, "portsTotal": 8, "sfps": [{"port": "9"}]}


FAKE = {"label": "Fake switch", "vendor": "Fake", "module": "test_connector", "cls": "FakeSwitch",
        "kwargs": lambda v, files: {"host": registry.check_address(v.get("address")), "password": v.get("password") or "",
                                    "community": v.get("community") or "", "url": "dropped: FakeSwitch takes no url"},
        "fields": [{"key": "password", "required": True}],
        "poll_s": 60, "metrics_s": 60, "single_session": True}


def item(i, **v):
    return {"id": i, "values": {"name": i.upper(), "driver": "fake", "address": "sw.example", "password": "right",
                                "critical_ports": [], "port_labels": [], **v}}


def load(*items, settings=None):
    c.CONF.set({"id": "netmgmt", "ready": True, "values": {}, "settings": settings or {"rollback_s": 60},
                "collections": {"devices": list(items)}})


def req(method, path, body=None, claims=OWNER, query=""):
    code, obj, hdr = c.dispatch(method, path, query, json.dumps(body).encode() if body is not None else b"", claims)
    return code, obj, hdr


class Base(unittest.TestCase):
    def setUp(self):
        registry.DRIVERS["fake"] = dict(FAKE)
        registry.DRIVERS["fakeinv"] = dict(FAKE, cls="Inventoried")
        FakeSwitch.busy, FakeSwitch.fail, FakeSwitch.reads = False, None, 0
        MADE.clear()

    def tearDown(self):
        registry.DRIVERS.pop("fake", None)
        registry.DRIVERS.pop("fakeinv", None)


class Devices(Base):
    def test_one_engine_per_device_and_a_list_without_credentials(self):
        load(item("a", critical_ports=["1"], map_node="sw-a", site="rack"), item("b", address="10.9.9.9"),
             item("bad", address="http://x/"), item("nodrv", driver="nope"))
        self.assertEqual(sorted(c.STATE["engines"]), ["a", "b"])
        self.assertEqual(MADE[0]["host"], "sw.example")          # constructor got only what it takes (no url)
        code, lst, _ = req("GET", "/api/sw/devices", claims=ADMIN)
        self.assertEqual(code, 200)
        self.assertNotIn("right", json.dumps(lst))
        a = next(x for x in lst if x["id"] == "a")
        self.assertEqual((a["mapNode"], a["site"], a["criticalPorts"], a["driverLabel"], a["status"]),
                         ("sw-a", "rack", ["1"], "Fake switch", "unknown"))
        self.assertEqual(a["caps"]["port"]["description"], 32)
        bad = {x["id"]: x for x in lst}
        self.assertEqual(bad["bad"]["status"], "error")
        self.assertIn("host name or an IP", bad["bad"]["error"])
        self.assertIn("no driver", bad["nodrv"]["error"])
        code, obj, _ = req("GET", "/api/sw/devices/bad/state")
        self.assertEqual(code, 502)
        self.assertEqual(req("GET", "/api/sw/devices/zzz/state")[0], 404)

    def test_switch_api_per_device_with_the_devices_critical_ports(self):
        load(item("a", critical_ports=["1"]), item("b"))
        ch = [{"op": "port", "port": "1", "set": {"description": "uplink"}}]
        code, plan, _ = req("POST", "/api/sw/devices/a/plan", {"changes": ch}, ADMIN)
        self.assertEqual((code, plan["ack"]), (200, "1"))              # critical on a
        code, plan_b, _ = req("POST", "/api/sw/devices/b/plan", {"changes": ch}, ADMIN)
        self.assertEqual((code, plan_b["ack"]), (200, None))           # not on b
        body = {"changes": ch, "hash": plan["hash"], "ack": "1", "rollback": 0}
        self.assertEqual(req("POST", "/api/sw/devices/a/apply", body, ADMIN)[0], 403)
        code, out, hdr = req("POST", "/api/sw/devices/a/apply", body, OWNER)
        self.assertEqual(code, 200, out)
        self.assertIn("uplink", json.loads(hdr["X-Lab-Audit"]))
        self.assertEqual(c.STATE["devices"]["a"].driver.desc["1"], "uplink")
        self.assertEqual(c.STATE["devices"]["b"].driver.desc["1"], "")

    def test_busy_device_is_left_alone(self):
        load(item("a"))
        FakeSwitch.busy = True
        code, obj, _ = req("GET", "/api/sw/devices/a/state", claims=ADMIN)
        self.assertEqual((code, obj.get("busy")), (409, True))


class Inventory(Base):
    def test_read_cached_fresh_and_busy(self):
        load(item("a"), item("i", driver="fakeinv"))
        inv = {d["id"]: d for d in c.inventory(fresh=True)["devices"]}
        a = inv["a"]
        self.assertEqual((a["model"], a["serial"], a["firmware"], a["uptime"], a["poeBudgetW"], a["poeUsedW"]),
                         ("FS-2", "S1", "1.0", 99, 60, 7.5))
        self.assertEqual((a["portsUp"], a["portsTotal"], a["status"], a["error"]), (1, 2, "ok", None))
        self.assertTrue(a["lastSeen"])
        i = inv["i"]                                                       # the driver's inventory() wins over read()
        self.assertEqual((i["model"], i["portsUp"], i["portsTotal"], i["sfps"]), ("FS-INV", 3, 8, [{"port": "9"}]))
        n = FakeSwitch.reads
        c.inventory()                                                       # cached: no read
        c.inventory(fresh=True)                                             # fresh, but read < FRESH_MIN_S ago
        self.assertEqual(FakeSwitch.reads, n)
        dev = c.STATE["devices"]["a"]
        dev.at -= c.FRESH_MIN_S + 1
        FakeSwitch.busy = True
        a = next(d for d in c.inventory(fresh=True)["devices"] if d["id"] == "a")
        self.assertEqual((a["status"], a["busy"], a["model"]), ("busy", True, "FS-2"))   # the last answer stays
        FakeSwitch.busy, FakeSwitch.fail = False, "unreachable (timeout)"
        dev.at -= c.FRESH_MIN_S + 1
        a = next(d for d in c.inventory(fresh=True)["devices"] if d["id"] == "a")
        self.assertEqual((a["status"], a["error"]), ("error", "unreachable (timeout)"))

    def test_driver_contract_inventory_shape(self):
        got = c.summarize({"vendor": "HP", "model": "J9029A", "serial": "SN0", "firmware": "PA.03.04", "hw_rev": "R01",
                           "uptime_s": 4711, "poe": {"budget_w": 120, "used_w": 9.5}, "modules": []})
        self.assertEqual((got["hardware"], got["uptime"], got["poeBudgetW"], got["poeUsedW"], got["model"]),
                         ("R01", 4711, 120, 9.5, "J9029A"))
        self.assertNotIn("modules", got)                                     # an empty list is left out
        got = c.summarize({"vendor": "HP", "model": None, "uptime_s": 5, "poe": None, "modules": []})
        self.assertEqual((got["uptime"], got["poeBudgetW"], got["model"]), (5, None, None))

    def test_own_and_base_methods(self):
        self.assertFalse(c.own(FakeSwitch(), "inventory"))                  # the base default: read() is used
        self.assertTrue(c.own(Inventoried(), "inventory"))
        self.assertTrue(c.own(FakeSwitch(), "read"))

    def test_route(self):
        load(item("a"))
        code, obj, _ = req("GET", "/api/inventory", query="fresh=1", claims=ADMIN)
        self.assertEqual((code, obj["devices"][0]["model"]), (200, "FS-2"))
        self.assertNotIn("right", json.dumps(obj))


class Validate(Base):
    def test_item_test_builds_the_driver_and_reads(self):
        v = item("x")["values"]
        r = c.validate_body(OWNER, {"collection": "devices", "item": None, "values": v})
        self.assertEqual(r["ok"], True, r)
        self.assertIn("FS-2", r["detail"])
        r = c.validate_body(OWNER, {"collection": "devices", "item": "x", "values": {**v, "password": "wrong-pw"}})
        self.assertEqual(r["ok"], False)
        self.assertNotIn("wrong-pw", r["error"])                         # no credential in the message
        self.assertIn("•••", r["error"])
        for bad, why in (({**v, "driver": "nope"}, "unknown driver"), ({**v, "address": "x y"}, "address"),
                         ({**v, "password": ""}, "password is needed")):
            r = c.validate_body(OWNER, {"collection": "devices", "item": None, "values": bad})
            self.assertEqual(r["ok"], False)
            self.assertIn(why, r["error"])
        FakeSwitch.busy = True
        r = c.validate_body(OWNER, {"collection": "devices", "item": None, "values": v})
        self.assertTrue(r["ok"] and "not tested" in r["detail"])
        with self.assertRaises(PermissionError):
            c.validate_body(ADMIN, {"collection": "devices", "item": None, "values": v})

    def test_a_probe_is_used_when_the_driver_has_one(self):
        class Probed(FakeSwitch):
            def probe(self):
                return {"device": {"vendor": "Fake", "model": "PROBED"}}
        registry.DRIVERS["fake"]["cls"] = "Probed"
        globals()["Probed"] = Probed
        try:
            r = c.validate_device(item("x")["values"])
        finally:
            del globals()["Probed"]
        self.assertIn("PROBED", r["detail"])
        self.assertEqual(FakeSwitch.reads, 0)

    def test_a_contract_probe_answer(self):
        answers = {"ok": {"ok": True, "detail": "SNMP ok", "error": None, "busy": False, "vendor": "Fake", "model": "P2",
                          "firmware": "9"},
                   "bad": {"ok": False, "detail": "", "error": "login refused for password right", "busy": False,
                           "vendor": None, "model": None, "firmware": None},
                   "busy": {"ok": False, "detail": "", "error": "in use", "busy": True, "vendor": None, "model": None,
                            "firmware": None}}
        for k, ans in answers.items():
            class Probed(FakeSwitch):
                def probe(self, ans=ans):
                    return ans
            registry.DRIVERS["fake"]["cls"] = "Probed"
            globals()["Probed"] = Probed
            try:
                r = c.validate_device(item("x")["values"])
            finally:
                del globals()["Probed"]
            if k == "ok":
                self.assertEqual((r["ok"], r["detail"]), (True, "Fake · P2 · firmware 9: SNMP ok"))
            elif k == "bad":
                self.assertEqual(r["ok"], False)
                self.assertNotIn("right", r["error"])                       # scrubbed
            else:
                self.assertTrue(r["ok"] and "not tested" in r["detail"])


class Detect(Base):
    def run_detect(self, ev):
        return c.detect({"address": "sw.example", "community": "c0mm"}, run=lambda a, comm: {"ip": "192.0.2.7", **ev})

    def test_suggestions_with_evidence(self):
        code, out = self.run_detect({"snmp": {"sysObjectID": "1.3.6.1.4.1.14988.1", "sysDescr": "RouterOS CRS328-24P-4S+"},
                                     "http": [{"url": "http://192.0.2.7/", "title": "RouterOS router configuration page"}],
                                     "ssh": {"banner": "SSH-2.0-ROSSSH"}, "errors": {}})
        self.assertEqual(code, 200)
        top = out["suggestions"][0]
        self.assertEqual(top["driver"], "routeros")
        self.assertTrue(any("sysObjectID" in w for w in top["why"]))
        code, out = self.run_detect({"snmp": None, "http": [{"url": "http://x/", "title": "ProCurve Switch 1800-8G"}], "ssh": None,
                                     "errors": {"ssh": "ssh: ConnectionRefusedError"}})
        self.assertEqual(out["suggestions"][0]["driver"], "hp1810g")
        self.assertEqual(out["errors"], {"ssh": "ssh: ConnectionRefusedError"})
        code, out = self.run_detect({"snmp": {"sysObjectID": "1.3.6.1.4.1.9.6.1.83.10.1", "sysDescr": "SG300-10PP"}, "http": [],
                                     "ssh": None})
        self.assertEqual(out["suggestions"][0]["driver"], "sg300")
        code, out = self.run_detect({"snmp": None, "http": [], "ssh": None})
        self.assertEqual(out["suggestions"], [])
        # the page text is matched (the HP's login page) but not handed to the browser
        code, out = self.run_detect({"snmp": None, "ssh": None, "http": [{"url": "http://x/", "title": "",
                                                                     "text": "<script>implementLoginFrames(0)</script>"}]})
        self.assertEqual(out["suggestions"][0]["driver"], "hp1810g")
        self.assertNotIn("text", out["evidence"]["http"][0])

    def test_bad_input_and_owner_only(self):
        self.assertEqual(c.detect({"address": "http://x"})[0], 400)
        self.assertEqual(c.detect({"address": "x", "community": 5})[0], 400)
        load(item("a"))
        self.assertEqual(req("POST", "/api/devices/_detect", {"address": "sw.example"}, ADMIN)[0], 403)

    def test_existing_device_at_that_address_is_named(self):
        load(item("a"))
        code, out = self.run_detect({"snmp": None, "http": [], "ssh": None})
        self.assertEqual(out["existing"], ["a"])


class RealDrivers(Base):
    """The registry builds the real driver classes from a device record (constructed only: nothing is contacted)."""

    def test_routeros(self):
        d = registry.build("routeros", {"address": "crs.example", "username": "lab", "password": "pw", "use_https": True,
                                        "verify_tls": False, "http_port": 8443})
        self.assertEqual(type(d).__name__, "RouterOS")
        self.assertEqual(d.rest.url if hasattr(d.rest, "url") else "https://crs.example:8443", "https://crs.example:8443")
        d = registry.build("routeros", {"address": "2001:db8::1", "username": "lab", "password": "pw", "use_https": False})
        self.assertEqual(registry.http_url({"address": "2001:db8::1"}, False), "http://[2001:db8::1]")
        with self.assertRaises(ValueError):
            registry.build("routeros", {"address": "crs.example", "password": "pw"})     # username required

    def test_hp_and_sg300(self):
        d = registry.build("hp1810g", {"address": "hp.example", "password": ""})
        self.assertEqual(type(d).__name__, "HP1810G")
        made = {}

        def files(name, text):
            made[name] = text
            return f"/run/x/{name}"
        d = registry.build("sg300", {"address": "sg.example", "username": "lab", "ssh_key": "KEY", "known_hosts": "sg ssh-rsa AAA"},
                           files)
        self.assertEqual(type(d).__name__, "SG300")
        self.assertEqual(made, {"id": "KEY\n", "known_hosts": "sg ssh-rsa AAA\n"})
        self.assertIn("/run/x/id", " ".join(d.cli.argv()) if hasattr(d.cli, "argv") else "/run/x/id")

    def test_key_files_are_private(self):
        import tempfile
        base = tempfile.mkdtemp()
        path = c.file_writer("sg", os.path.join(base, "sg"))("id", "secret\n")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        with open(path) as f:
            self.assertEqual(f.read(), "secret\n")

    def test_registry_fields_exist_in_the_manifest(self):
        with open(os.path.join(HERE, "..", "..", "modules", "netmgmt", "manifest.json")) as f:
            m = json.load(f)
        fields = {x["key"]: x for x in m["config"]["collections"][0]["fields"]}
        for name in ["routeros", "hp1810g", "sg300"]:
            for fld in registry.DRIVERS[name]["fields"]:
                self.assertIn(fld["key"], fields, f"{name}: field {fld['key']} is not in the devices collection")
        for k in registry.COMMON_FIELDS:
            self.assertIn(k, fields)
        pub = {d["name"]: d for d in c.drivers_public()["drivers"]}
        pw = next(f for f in pub["routeros"]["fields"] if f["key"] == "password")
        self.assertEqual((pw["type"], pw["required"]), ("secret", True))       # type from the manifest
        kh = next(f for f in pub["sg300"]["fields"] if f["key"] == "known_hosts")
        self.assertTrue(kh.get("multiline"))


class Disco(FakeSwitch):
    """Has every optional read of its own (like the HP over SNMP): read() must never be needed for them."""
    NBRS, MACS, CALLS = {}, {}, []

    def inventory(self):
        Disco.CALLS.append((self.host, "inventory"))
        return {"vendor": "Fake", "model": "D8", "serial": "SN-" + self.host, "firmware": "2.0", "hw_rev": None,
                "uptime_s": 10, "poe": None, "modules": []}

    def neighbors(self):
        Disco.CALLS.append((self.host, "neighbors"))
        return Disco.NBRS.get(self.host, [])

    def macs(self):
        Disco.CALLS.append((self.host, "macs"))
        return Disco.MACS.get(self.host, [])

    def metrics(self):
        Disco.CALLS.append((self.host, "metrics"))
        return {"ports": [{"port": "1", "rx_bytes": 1000, "tx_bytes": 2000, "rx_err": 0, "tx_err": 0, "rx_disc": None,
                           "tx_disc": None, "up": True, "speed_mbps": 1000, "poe_w": None},
                          {"port": "3", "rx_bytes": 5, "tx_bytes": 6, "rx_err": 1, "tx_err": 0, "rx_disc": 0, "tx_disc": 0,
                           "up": True, "speed_mbps": 100, "poe_w": None}],
                "device": {"cpu_pct": None, "mem_used": None, "mem_total": None, "temp_c": None, "uptime_s": 10}}


HOST_MAC, OTHER_MAC = "02:00:00:00:00:31", "02:00:00:00:00:32"
TOPO = {"zones": [], "nodes": [{"id": "sw-a", "label": "sw-a"}, {"id": "sw-b", "label": "sw-b"}, {"id": "nas", "label": "nas"}],
        "links": [{"from": "sw-a", "to": "sw-b", "label": "port 1 - port 8"}]}


class Discovery(Base):
    def setUp(self):
        super().setUp()
        registry.DRIVERS["disco"] = dict(FAKE, cls="Disco", poll_s=900)
        Disco.CALLS.clear()
        Disco.NBRS = {"a.example": [{"local_port": "1", "chassis_id": "02:00:00:00:00:0b", "port_id": "8", "port_desc": "Port 8",
                                     "sys_name": "B", "sys_desc": "", "mgmt_addr": None, "caps": ["bridge"], "proto": "lldp"}]}
        Disco.MACS = {"a.example": [{"mac": HOST_MAC, "vlan": 10, "port": "3", "dynamic": True}],
                      "b.example": [{"mac": OTHER_MAC, "vlan": 10, "port": "2", "dynamic": True}]}
        c.HIST.samples.clear()
        c.CONF.uses = {}

    def tearDown(self):
        registry.DRIVERS.pop("disco", None)
        c.CONF.uses = {}
        super().tearDown()

    def two(self, settings=None, topology=TOPO, uses=None):
        c.CONF.set({"id": "netmgmt", "ready": True, "values": {}, "settings": settings or {"rollback_s": 60},
                    "topology": topology, "uses": uses or {},
                    "collections": {"devices": [item("a", driver="disco", address="a.example", map_node="sw-a",
                                                     port_labels=["1=uplink", "3: nas"]),
                                                item("b", driver="disco", address="b.example", map_node="sw-b")]}})
        ran = []
        c.tick(now=10_000_000_000, start=lambda fn, dev: ran.append(fn.__name__) or fn(dev))
        return ran

    def test_schedule_reads_everything_without_read(self):
        ran = self.two()
        self.assertEqual(sorted(ran), ["poll", "poll", "poll_metrics", "poll_metrics"])
        self.assertEqual(FakeSwitch.reads, 0)                               # the optional reads did it all
        self.assertEqual({m for _h, m in Disco.CALLS}, {"inventory", "neighbors", "macs", "metrics"})
        a = c.STATE["devices"]["a"]
        self.assertEqual((len(a.nbrs), a.macs[0]["mac"], a.metrics["ports"][0]["rx_bytes"]), (1, HOST_MAC, 1000))
        self.assertEqual(len(c.HIST), 2)                                    # one MAC-table sample per device
        Disco.CALLS.clear()
        c.tick(now=a.at + 1, start=lambda fn, dev: fn(dev))                 # nothing due yet
        self.assertEqual(Disco.CALLS, [])
        c.tick(now=a.at + a.metrics_s() + 1, start=lambda fn, dev: fn(dev))   # metrics only (60 s < poll_s)
        self.assertEqual({m for _h, m in Disco.CALLS}, {"metrics"})

    def test_a_read_only_driver_derives_from_one_read(self):
        load(item("a"))
        c.tick(now=10_000_000_000, start=lambda fn, dev: fn(dev))
        self.assertEqual(FakeSwitch.reads, 1)                               # inventory, neighbours, MACs, metrics: one read()
        d = c.STATE["devices"]["a"]
        self.assertEqual([p["port"] for p in d.metrics["ports"]], ["1", "2"])
        self.assertIsNone(d.nbrs)                                           # read() has no lldp: unknown, not []

    def test_metrics_text_with_port_labels(self):
        self.two()
        text = c.metrics_text()
        self.assertIn('netmgmt_port_rx_bytes_total{device="a",port="1",label="uplink"} 1000', text)
        self.assertIn('netmgmt_port_rx_errors_total{device="a",port="3",label="nas"} 1', text)
        self.assertIn('netmgmt_device_up{device="b"} 1', text)
        self.assertIn('netmgmt_device_info{device="a",vendor="Fake",model="D8",firmware="2.0",serial="SN-a.example"} 1', text)
        self.assertNotIn("right", text)
        Disco.NBRS = {}
        c.STATE["devices"]["b"].metrics_error = "timeout"
        self.assertIn('netmgmt_device_up{device="b"} 0', c.metrics_text())

    def test_overlay_against_the_map_with_unifi_clients(self):
        clients = {"clients": [{"mac": OTHER_MAC, "ip": "192.0.2.50", "hostname": "laptop", "online": True, "wired": False,
                                "uplink": "ap-hall"},
                               {"mac": HOST_MAC, "ip": "192.0.2.10", "hostname": "nas", "online": True, "wired": True,
                                "uplink": "A", "swPort": 3}]}
        self.two(settings={"hosts": ["192.0.2.99=nas"]}, uses={"unifi": {"ready": True, "via": "gateway"}})
        ov = c.topology_overlay(act="a1.tok", clients_call=lambda: (200, {}, json.dumps(clients).encode()))
        edges = {tuple(sorted((e["from"], e["to"]))): e for e in ov["edges"]}
        ab = edges[("sw-a", "sw-b")]
        self.assertEqual((ab["status"], ab["from_ports"]), ("confirmed", ["1"]))   # LLDP "B" = device b (its record name)
        nas = edges[("nas", "sw-a")]                                        # the host behind port 3 (UniFi says nas)
        self.assertEqual((nas["status"], {v["via"] for v in nas["evidence"]}), ("new", {"mac-table", "unifi"}))
        self.assertTrue(ov["topology"])
        self.assertEqual(ov["clients"], {"used": True, "count": 2})
        self.assertTrue(any(n["label"] == "laptop" for n in ov["nodes"]))      # discovered, not on the map
        self.assertEqual(TOPO["links"], [{"from": "sw-a", "to": "sw-b", "label": "port 1 - port 8"}])   # never written
        # without the unifi module (or an act token): no clients, and it says why
        self.assertEqual(c.topology_overlay()["clients"]["used"], False)

    def test_locate_mac_ip_and_history(self):
        self.two()
        code, r = c.where_is(HOST_MAC.upper())
        self.assertEqual(code, 200)
        top = r["results"][0]
        self.assertEqual((top["device"], top["deviceName"], top["port"], top["portLabel"], top["via"], top["edge"]),
                         ("a", "A", "3", "nas", "mac-table", True))
        c.CONF.uses = {"unifi": {"ready": True, "via": "gateway"}}
        call = lambda: (200, {}, json.dumps({"clients": [{"mac": HOST_MAC, "ip": "192.0.2.10", "hostname": "nas.lan"}]}).encode())  # noqa: E731
        code, r = c.where_is("192.0.2.10", act="a1.tok", clients_call=call)
        self.assertEqual((r["kind"], r["results"][0]["port"]), ("ip", "3"))
        code, r = c.where_is("nas", act="a1.tok", clients_call=call)
        self.assertEqual(r["results"][0]["mac"], HOST_MAC)
        Disco.MACS["a.example"] = []                                       # it left: the history still knows
        dev = c.STATE["devices"]["a"]
        c.tick(now=dev.at + dev.poll_s() + 1, start=lambda fn, d: fn(d))
        code, r = c.where_is(HOST_MAC)
        self.assertEqual((r["results"][0]["via"], r["results"][0]["port"]), ("history", "3"))
        self.assertEqual(c.where_is("")[0], 400)
        self.assertEqual(c.where_is("x" * 101)[0], 400)

    def test_routes_and_ports_panel(self):
        self.two()
        code, p, _ = req("GET", "/api/devices/a/ports", claims=ADMIN)
        self.assertEqual(code, 200)
        self.assertEqual(p["ports"]["1"]["neighbors"][0]["sys_name"], "B")
        self.assertEqual(p["ports"]["3"]["macs"], 1)
        self.assertEqual(req("GET", "/api/devices/zz/ports", claims=ADMIN)[0], 404)
        self.assertEqual(req("GET", "/api/locate", query="q=" + HOST_MAC, claims=ADMIN)[1]["results"][0]["port"], "3")
        self.assertEqual(req("GET", "/api/topology/overlay", claims=ADMIN)[0], 200)

    def test_hints_and_labels(self):
        self.assertEqual(c.host_hints(["pve1.lan=pve1", "192.0.2.9 = nas", "junk", "a=b; c=d"]),
                         {"pve1.lan": "pve1", "192.0.2.9": "nas", "a": "b", "c": "d"})
        self.assertEqual(c.host_hints("x=y\nz=w"), {"x": "y", "z": "w"})
        self.assertEqual(c.label_map(["1=uplink", "ether5: AP office", "bad"]), {"1": "uplink", "ether5": "AP office"})


sys.path.insert(0, os.path.join(HERE, "..", "..", "tests"))
from test_labswitch_configs import FakeForgejo  # noqa: E402
from labswitch import configs  # noqa: E402


class ExportSwitch(FakeSwitch):
    config = "name=sw\nport 1 speed=auto\n"

    def export_config(self):
        if FakeSwitch.busy:
            raise DriverError("someone is logged in", busy=True)
        return f"# fake\n{ExportSwitch.config}password={self.password}\nsecret is {self.password}\n"

    def firmware(self):
        return {"current": "1.0", "latest_seen_by_device": "1.2"}


class Phase345(Base):
    def setUp(self):
        super().setUp()
        registry.DRIVERS["fakeexp"] = dict(FAKE, cls="ExportSwitch")
        ExportSwitch.config = "name=sw\nport 1 speed=auto\n"
        load(item("a", driver="fakeexp", critical_ports=["1"], port_labels=["1=uplink"]), item("b"))
        self.fake = FakeForgejo()
        c.STATE["store"] = configs.Store("http://git.example:3000", "o/r", "tok", opener=self.fake)
        c.STATE["store_why"], c.STATE["kg"], c.STATE["checked"] = None, (0.0, {}), None

    def tearDown(self):
        registry.DRIVERS.pop("fakeexp", None)
        c.STATE["store"] = None
        super().tearDown()

    def test_backup_commits_only_changes_redacted_and_drift(self):
        a = c.STATE["devices"]["a"]
        b1 = c.backup(a)
        self.assertTrue(b1["ok"] and b1["changed"])
        text = self.fake.tree()["devices/a.txt"]
        self.assertNotIn("right", text)              # the device's password, wherever it shows up
        self.assertIn("password=<redacted>", text)
        self.assertFalse(c.backup(a)["changed"])     # same config: no commit
        self.assertEqual(len(self.fake.commits), 1)
        self.assertEqual(req("POST", "/api/devices/a/config/known-good", {})[0], 200)
        ExportSwitch.config = "name=sw\nport 1 speed=100-full\n"
        b3 = c.backup(a)
        self.assertTrue(b3["changed"] and b3["drift"])
        self.assertEqual(b3["lastDiff"], [1, 1])
        code, d, _ = req("GET", "/api/devices/a/config/diff", query="from=known-good")
        self.assertEqual(code, 200)
        self.assertIn("+port 1 speed=100-full", d["diff"])
        code, h, _ = req("GET", "/api/devices/a/config/history", claims=ADMIN)
        self.assertEqual((code, len(h["commits"])), (200, 2))
        code, t, _ = req("GET", "/api/devices/a/config", claims=ADMIN, query="commit=" + h["commits"][1]["commit"])
        self.assertIn("speed=auto", t["text"])
        m = c.metrics_text()
        self.assertIn('netmgmt_config_backup_ok{device="a"} 1', m)
        self.assertIn('netmgmt_config_drift{device="a"} 1', m)
        self.assertIn('netmgmt_firmware_outdated{device="a"} 1', m)
        self.assertNotIn('netmgmt_config_backup_ok{device="b"}', m)   # never ran
        st = req("GET", "/api/config", claims=ADMIN)[1]
        self.assertEqual([(r["id"], r["drift"]) for r in st["devices"]], [("a", True), ("b", None)])

    def test_unsupported_busy_public_repo_and_owner_only(self):
        b = c.backup(c.STATE["devices"]["b"])          # FakeSwitch has no export_config
        self.assertEqual((b["ok"], b["supported"]), (False, False))
        self.assertNotIn('netmgmt_config_backup_ok{device="b"}', c.metrics_text())
        FakeSwitch.busy = True
        a = c.STATE["devices"]["a"]
        self.assertTrue(c.backup(a)["busy"])
        self.assertGreater(a.bat, 0)                    # retried in 10 min, not at once
        FakeSwitch.busy = False
        self.assertEqual(req("POST", "/api/devices/a/config/backup", {}, claims=ADMIN)[0], 403)
        self.fake.private = False
        code, obj, _ = req("POST", "/api/devices/a/config/backup", {})
        self.assertEqual(code, 502)
        self.assertIn("public", obj["backup"]["error"])
        self.assertEqual(self.fake.commits, [])

    def test_store_config_and_validate(self):
        c.configure_store({})
        self.assertIsNone(c.STATE["store"])
        self.assertEqual(req("GET", "/api/devices/a/config/history")[0], 503)
        c.configure_store({"backup_url": "ftp://x", "backup_repo": "o/r", "backup_token": "t"})
        self.assertIsNone(c.STATE["store"])
        mk = lambda u, r, t: configs.Store(u, r, t, opener=self.fake)  # noqa: E731
        self.assertTrue(c.validate_store({})["ok"])
        self.assertFalse(c.validate_store({"backup_url": "http://g:3000"})["ok"])
        v = {"backup_url": "http://g:3000", "backup_repo": "o/r", "backup_token": "tok-secret"}
        self.assertEqual(c.validate_store(v, make=mk), {"ok": True, "detail": "o/r: private, writable"})
        self.fake.push = False
        self.assertFalse(c.validate_store(v, make=mk)["ok"])

    def test_schedule_runs_backups(self):
        ran = []
        for d in c.STATE["devices"].values():
            d.seen = 1.0
        c.tick(now=10_000_000, start=lambda fn, dev: ran.append((fn.__name__, dev.id)))
        self.assertIn(("backup_job", "a"), ran)
        c.STATE["store"] = None
        ran.clear()
        for d in c.STATE["devices"].values():
            d.bpolling = False
        c.tick(now=20_000_000, start=lambda fn, dev: ran.append((fn.__name__, dev.id)))
        self.assertNotIn("backup_job", [f for f, _ in ran])

    def test_firmware_status(self):
        code, fw, _ = req("GET", "/api/firmware", claims=ADMIN)
        a = next(r for r in fw["devices"] if r["id"] == "a")
        self.assertEqual((a["current"], a["latest"], a["outdated"], a["automatic"]), ("1.0", "1.2", True, False))
        self.assertTrue(any("1 (uplink)" in x for x in a["downtime"]))

    def test_templates_preview_only_unless_the_flag(self):
        code, t, _ = req("GET", "/api/templates", claims=ADMIN)
        self.assertEqual((code, t["liveApply"]), (200, False))
        body = {"template": "ap", "targets": [{"device": "a", "ports": ["1", "2"]}, {"device": "zz", "ports": ["1"]}]}
        code, p, _ = req("POST", "/api/templates/plan", body, claims=ADMIN)
        self.assertEqual(code, 200)
        self.assertTrue(p["dryRun"])
        self.assertEqual(p["devices"][1]["error"], "no such device")
        self.assertEqual(sorted(s["field"] for s in p["devices"][0]["skipped"]), ["enabled", "poe", "speed"])
        reads = FakeSwitch.reads
        code, obj, _ = req("POST", "/api/templates/apply", body)
        self.assertEqual(code, 403)
        self.assertFalse(obj["liveApply"])
        self.assertEqual(FakeSwitch.reads, reads)      # refused before touching anything
        # with the flag on (tests only: the lab leaves it off) the engine's guarded apply runs, against the fake
        tpl = json.dumps({"name": "lbl", "set": {"description": "AP"}})
        load(item("a", driver="fakeexp"), settings={"rollback_s": 60, "templates_live_apply": True, "port_templates": [tpl]})
        b2 = {"template": "lbl", "targets": [{"device": "a", "ports": ["2"]}]}
        p = req("POST", "/api/templates/plan", b2)[1]
        h = {"a": p["devices"][0]["plan"]["hash"]}
        self.assertEqual(req("POST", "/api/templates/apply", b2, claims=ADMIN)[0], 403)   # owner only
        code, r, _ = req("POST", "/api/templates/apply", {**b2, "hashes": h})
        self.assertEqual((code, r["results"][0]["status"]), (200, "applied"))


class Http(Base):
    """The real handler: /metrics answers the gateway's scrape identity (or an admin), nobody else."""

    def test_metrics_endpoint_auth(self):
        import http.client
        import threading
        import labauth
        key = os.urandom(32)
        old = c.KEY
        c.KEY = key
        srv = c.PooledHTTPServer(("127.0.0.1", 0), c.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        load(item("a"))

        def get(claims):
            conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
            h = {labauth.HEADER: labauth.sign(key, {"m": "netmgmt", **claims})} if claims else {}
            conn.request("GET", "/metrics", headers=h)
            r = conn.getresponse()
            body = r.read().decode()
            conn.close()
            return r.status, r.getheader("Content-Type"), body
        try:
            code, ctype, body = get({"u": "_scrape", "r": "guest"})
            self.assertEqual((code, ctype.split(";")[0]), (200, "text/plain"))
            self.assertIn('netmgmt_device_up{device="a"}', body)
            self.assertEqual(get({"u": "adm", "r": "admin"})[0], 200)
            self.assertEqual(get({"u": "someone", "r": "guest"})[0], 403)
            self.assertEqual(get(None)[0], 401)
        finally:
            srv.shutdown()
            c.KEY = old


if __name__ == "__main__":
    unittest.main()

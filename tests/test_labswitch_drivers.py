"""The optional network-management reads of every switch driver (inventory, neighbors, macs, metrics, probe)
against the fixtures in tests/fixtures/<brand>/ through the replay transports (sdk/python/labswitch/fixtures.py),
plus the base-class defaults and the return shapes of the driver contract (docs/switches.md, "Adding a brand").
The RouterOS and SG300 fixtures and most of the 1810G's are SYNTHETIC (see each directory's _meta.json)."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "sdk", "python"))
from labswitch.drivers import base, hp1810g, routeros, sg300  # noqa: E402
from labswitch.drivers.base import (DEVICE_METRIC_KEYS, INVENTORY_KEYS, MAC_KEYS, MODULE_KEYS, NEIGHBOR_KEYS,  # noqa: E402
                                    PORT_METRIC_KEYS, PROBE_KEYS, CAPS, Driver, DriverError, norm_caps, norm_mac)
from labswitch.fixtures import FixtureDir, ReplayCli, ReplayRest, ReplaySnmp, ReplayWeb, parse_snmpwalk  # noqa: E402

FIX = os.path.join(HERE, "fixtures")


def ros():
    rest = ReplayRest(os.path.join(FIX, "routeros"))
    return routeros.RouterOS(rest=rest), rest


def hp(snmp=True, person=False, values=None):
    web = ReplayWeb(os.path.join(FIX, "hp1810g"), person=person)
    s = ReplaySnmp(values if values is not None else os.path.join(FIX, "hp1810g")) if snmp else None
    return hp1810g.HP1810G(web=hp1810g.HPWeb("http://192.0.2.28", opener=web), snmp=s), web, s


def sg():
    cli = ReplayCli(os.path.join(FIX, "sg300"))
    return sg300.SG300(cli=cli), cli


def hp_values():
    return parse_snmpwalk(FixtureDir(os.path.join(FIX, "hp1810g")).raw("snmpwalk.txt"))


class Shapes(unittest.TestCase):
    """Every driver answers every optional read in the contract's shape."""

    def drivers(self):
        return {"routeros": ros()[0], "hp1810g": hp()[0], "sg300": sg()[0]}

    def test_shapes(self):
        for name, d in self.drivers().items():
            with self.subTest(driver=name):
                inv = d.inventory()
                self.assertTrue(set(INVENTORY_KEYS) <= set(inv))
                for m in inv["modules"]:
                    self.assertEqual(set(m), set(MODULE_KEYS))
                self.assertTrue(inv["poe"] is None or set(inv["poe"]) == {"budget_w", "used_w"})
                for n in d.neighbors():
                    self.assertEqual(set(n), set(NEIGHBOR_KEYS))
                    self.assertIn(n["proto"], ("lldp", "cdp", "mndp"))
                    self.assertTrue(set(n["caps"]) <= set(CAPS))
                macs = d.macs()
                self.assertTrue(macs)
                for m in macs:
                    self.assertEqual(set(m), set(MAC_KEYS))
                    self.assertEqual(m["mac"], norm_mac(m["mac"]))
                    self.assertFalse(int(m["mac"][:2], 16) & 1, "group address in the MAC table")
                met = d.metrics()
                self.assertEqual(set(met), {"ports", "device"})
                self.assertEqual(set(met["device"]), set(DEVICE_METRIC_KEYS))
                port_ids = {p["id"] for p in d.read()["ports"]} if name != "hp1810g" else {str(n) for n in range(1, 9)}
                for p in met["ports"]:
                    self.assertEqual(set(p), set(PORT_METRIC_KEYS))
                    self.assertIn(p["port"], port_ids)
                    if p["up"] is False:
                        self.assertEqual(p["speed_mbps"], 0)
                pr = d.probe()
                self.assertEqual(set(pr), set(PROBE_KEYS))
                self.assertTrue(pr["ok"], pr)

    def test_reads_never_write(self):
        d, rest = ros()
        for m in ("inventory", "neighbors", "macs", "metrics", "probe"):
            getattr(d, m)()
        for method, path, body, _ in rest.log:
            self.assertTrue(method == "GET" or (method == "POST" and path.endswith("/monitor") and "once" in body), (method, path))
        d, cli = sg()
        for m in ("inventory", "neighbors", "macs", "metrics", "probe"):
            getattr(d, m)()
        for lines in cli.sent:
            for line in lines:
                self.assertTrue(line.startswith("show "), line)
        d, web, _ = hp()
        for m in ("inventory", "neighbors", "macs", "metrics", "probe"):
            getattr(d, m)()
        self.assertEqual({p for meth, p in web.log if meth == "POST"}, {"/login.html", "/logout.html"})

    def test_detection_hints(self):
        import re
        cases = {routeros.RouterOS: {"sys_descr": "RouterOS CRS328-24P-4S+", "lldp_sys_desc": "MikroTik RouterOS 7.19.6 (stable) CRS328-24P-4S+",
                                     "ssh_banner": "SSH-2.0-ROSSSH", "http": "<title>RouterOS router configuration page</title>"},
                 hp1810g.HP1810G: {"sys_descr": "PROCURVE J9029A - PA.03.01",
                                   "http": FixtureDir(os.path.join(FIX, "hp1810g")).raw("system_name.html")},
                 sg300.SG300: {"sys_descr": "SG300-10PP 10-Port Gigabit PoE+ Managed Switch",
                               "lldp_sys_desc": "SG300-10PP 10-Port Gigabit PoE+ Managed Switch"}}
        oids = {routeros.RouterOS: "1.3.6.1.4.1.14988.1", hp1810g.HP1810G: "1.3.6.1.4.1.11.2.3.7.11.96",
                sg300.SG300: "1.3.6.1.4.1.9.6.1.83.10.6"}
        for cls, texts in cases.items():
            for k, text in texts.items():
                self.assertTrue(any(re.search(rx, text, re.I) for rx in cls.detect[k]), (cls.name, k))
                for other in cases:
                    if other is not cls:
                        self.assertFalse(any(re.search(rx, text, re.I) for rx in other.detect.get(k) or []), (other.name, k))
            self.assertTrue(any(oids[cls].startswith(p + ".") for p in cls.detect["sys_object_id"]))


class Base(unittest.TestCase):
    """A driver with only read(): the defaults derive what they can."""

    class Mini(Driver):
        name, vendor = "mini", "Mini"

        def __init__(self, fail=None):
            self.fail = fail

        def read(self):
            if self.fail:
                raise DriverError(self.fail, busy=self.fail == "busy")
            return {"device": {"vendor": "Mini", "model": "M-8", "firmware": "1.0", "serial": "S1", "uptime": 60, "cpu": 5,
                               "poeBudgetW": 60.0, "poeUsedW": 7.5},
                    "ports": [{"id": "1", "up": True, "speed": 1000, "poe": {"setting": "on", "watts": 7.5}},
                              {"id": "2", "up": False, "speed": 0, "poe": None}, {"id": "3"}],
                    "macs": [{"mac": "02-00-00-00-00-AA", "port": "1", "vlan": 10}, {"mac": "junk", "port": "2"}],
                    "lldp": [{"port": "1", "chassis": "0200.0000.00bb", "portId": "eth0", "name": "ap"}]}

    def test_defaults(self):
        d = self.Mini()
        inv = d.inventory()
        self.assertEqual((inv["model"], inv["serial"], inv["uptime_s"], inv["poe"], inv["modules"]),
                         ("M-8", "S1", 60, {"budget_w": 60.0, "used_w": 7.5}, []))
        self.assertEqual(d.macs(), [{"mac": "02:00:00:00:00:aa", "vlan": 10, "port": "1", "dynamic": None}])
        nb = d.neighbors()
        self.assertEqual((nb[0]["chassis_id"], nb[0]["port_id"], nb[0]["proto"], nb[0]["caps"]), ("02:00:00:00:00:bb", "eth0", "lldp", []))
        m = d.metrics()
        self.assertEqual([(p["port"], p["up"], p["speed_mbps"], p["poe_w"]) for p in m["ports"]],
                         [("1", True, 1000, 7.5), ("2", False, 0, None), ("3", None, None, None)])
        self.assertEqual((m["device"]["cpu_pct"], m["device"]["uptime_s"], m["device"]["mem_total"]), (5, 60, None))
        self.assertTrue(d.probe()["ok"])

    def test_unknown_is_none_and_probe_never_raises(self):
        class Bare(Driver):
            def read(self):
                return {"device": {}, "ports": []}
        self.assertIsNone(Bare().neighbors())
        self.assertIsNone(Bare().macs())
        self.assertIsNone(Bare().inventory()["poe"])
        p = self.Mini(fail="busy").probe()
        self.assertEqual((p["ok"], p["busy"], p["error"]), (False, True, "busy"))

    def test_norm_helpers(self):
        for s in ("02:00:00:00:00:AA", "02-00-00-00-00-aa", "0200.0000.00aa", "0200.0000.00AA", "0200000000AA",
                  b"\x02\x00\x00\x00\x00\xaa", "2:0:0:0:0:aa"):
            self.assertEqual(norm_mac(s), "02:00:00:00:00:aa", s)
        for s in ("", "gw-1", "02:00:00:00:00", "zz:00:00:00:00:00", b"\x01\x02"):
            self.assertIsNone(norm_mac(s), s)
        self.assertEqual(norm_caps("Bridge, WLAN Access Point, Station Only"), ["bridge", "station", "wlan-ap"])
        self.assertEqual(norm_caps(["B", "R", "T", "x"]), ["bridge", "phone", "router"])
        self.assertEqual(norm_caps("bridge,router,wlan-ap"), ["bridge", "router", "wlan-ap"])


class RouterOSReads(unittest.TestCase):
    def setUp(self):
        self.d, self.rest = ros()

    def test_inventory(self):
        inv = self.d.inventory()
        self.assertEqual({k: inv[k] for k in ("vendor", "model", "serial", "firmware", "hw_rev", "uptime_s")},
                         {"vendor": "MikroTik", "model": "CRS328-24P-4S+", "serial": "TEST0000RB01", "firmware": "7.19.6",
                          "hw_rev": "r2", "uptime_s": 17 * 86400 + 4 * 3600 + 5 * 60 + 6})
        self.assertEqual(inv["poe"], {"budget_w": None, "used_w": 14.2})       # /system/health poe-out-consumption
        self.assertEqual(inv["modules"], [{"slot": "sfp-sfpplus1", "kind": "sfp", "vendor": "FS", "model": "SFP-10GSR-85",
                                           "serial": "TESTSFP0001"}])

    def test_poe_used_from_port_monitor_without_health(self):
        real = self.rest.call

        def call(method, path, body=None, query=""):
            if path == "/system/health":
                raise DriverError("RouterOS GET /system/health: no such command")
            return real(method, path, body, query)
        self.rest.call = call
        self.assertEqual(self.d.inventory()["poe"], {"budget_w": None, "used_w": 14.2})   # 3.9 + 6.8 + 3.5
        self.assertIsNone(self.d.metrics()["device"]["temp_c"])

    def test_neighbors(self):
        nb = {n["local_port"]: n for n in self.d.neighbors()}
        self.assertEqual(sorted(nb), ["ether1", "ether2", "ether3", "ether4", "ether7", "vlan10"])
        self.assertEqual(nb["ether4"], {"local_port": "ether4", "chassis_id": "02:00:00:00:03:01", "port_id": "1", "port_desc": None,
                                        "sys_name": "sw-desk", "sys_desc": "PROCURVE J9029A - PA.03.01", "mgmt_addr": "192.0.2.28",
                                        "caps": ["bridge"], "proto": "lldp"})
        self.assertEqual((nb["ether7"]["proto"], nb["ether7"]["chassis_id"]), ("lldp", "00:00:5e:00:53:01"))   # cdp,lldp → lldp
        self.assertEqual((nb["vlan10"]["proto"], nb["vlan10"]["sys_desc"]), ("mndp", "MikroTik 7.18.2 (stable) RB5009UG+S+"))
        self.assertEqual(nb["ether3"]["caps"], ["bridge", "wlan-ap"])
        self.assertEqual(nb["ether2"]["caps"], ["station"])       # enabled caps, not the supported ones

    def test_macs(self):
        macs = self.d.macs()
        self.assertEqual(len(macs), 24)
        self.assertNotIn("02:00:00:00:00:10", {m["mac"] for m in macs})     # local = the switch itself
        self.assertIn({"mac": "02:00:00:00:a0:01", "vlan": 10, "port": "ether2", "dynamic": True}, macs)
        self.assertEqual(sum(1 for m in macs if m["port"] == "ether8"), 6)

    def test_metrics(self):
        m = self.d.metrics()
        p = {x["port"]: x for x in m["ports"]}
        self.assertEqual(len(p), 9)                                  # ethernet only: no bridge, no vlan
        self.assertEqual((p["ether1"]["speed_mbps"], p["ether1"]["tx_disc"], p["ether1"]["rx_bytes"]), (1000, 12, 977002931))
        self.assertEqual((p["ether5"]["speed_mbps"], p["ether5"]["poe_w"]), (100, 3.5))
        self.assertEqual((p["ether6"]["up"], p["ether6"]["speed_mbps"], p["ether6"]["poe_w"]), (False, 0, 0.0))
        self.assertEqual((p["ether8"]["rx_err"], p["ether8"]["poe_w"]), (3, 0.0))     # PoE off: 0 W
        self.assertIsNone(p["sfp-sfpplus1"]["poe_w"])               # no PoE on that port
        self.assertEqual(m["device"], {"cpu_pct": 7.0, "mem_used": 536870912 - 440401920, "mem_total": 536870912,
                                       "temp_c": 41.0, "uptime_s": 1483506})
        # monitor once only for the ports with a link
        mon = [b for meth, path, b, _ in self.rest.log if path == "/interface/ethernet/monitor"]
        self.assertEqual(mon[-1]["numbers"].split(","), ["ether1", "ether2", "ether3", "ether4", "ether5", "ether7", "ether8"])

    def test_probe(self):
        self.assertEqual(self.d.probe()["detail"], "RouterOS 7.19.6 on CRS328-24P-4S+")
        bad = routeros.RouterOS(rest=ReplayRest(os.path.join(FIX, "sg300")))     # nothing there: 'no such command'
        p = bad.probe()
        self.assertFalse(p["ok"])
        self.assertIn("/system/resource", p["error"])

    def test_parsers(self):
        for s, want in (("1w2d03:04:05", 9 * 86400 + 3 * 3600 + 245), ("3d4h5m6s", 3 * 86400 + 4 * 3600 + 306), ("5s120ms", 5),
                        ("00:01:02", 62), ("", None), ("soon", None)):
            self.assertEqual(routeros.parse_duration(s), want, s)
        for s, want in (("1Gbps", 1000), ("100Mbps", 100), ("2.5Gbps", 2500), ("10G", 10000), ("10Mbps", 10), (None, None), ("x", None)):
            self.assertEqual(routeros.parse_rate(s), want, s)


class HPReads(unittest.TestCase):
    def test_inventory_snmp_plus_web_for_serial(self):
        d, web, _ = hp()
        inv = d.inventory()
        self.assertEqual({k: inv[k] for k in ("vendor", "model", "serial", "firmware", "hw_rev", "uptime_s", "poe", "modules")},
                         {"vendor": "HP", "model": "1800-8G", "serial": "TEST00HP01", "firmware": "PA.03.01", "hw_rev": "R01",
                          "uptime_s": 1234567, "poe": None, "modules": []})
        self.assertEqual((web.logins, web.logged_in), (1, False))    # logged in once, and out again

    def test_inventory_from_entity_mib_needs_no_web_session(self):
        v = hp_values()
        e = "1.3.6.1.2.1.47.1.1.1.1"
        v.update({f"{e}.2.1": b"HP J9029A", f"{e}.5.1": 3, f"{e}.8.1": b"R02", f"{e}.10.1": b"PA.03.01", f"{e}.11.1": b"ENT-SERIAL-1",
                  f"{e}.13.1": b"J9029A"})
        d, web, _ = hp(values=v)
        inv = d.inventory()
        self.assertEqual((inv["serial"], inv["hw_rev"]), ("ENT-SERIAL-1", "R02"))
        self.assertEqual(web.log, [])

    def test_inventory_while_a_person_is_logged_in(self):
        d, web, _ = hp(person=True)
        inv = d.inventory()
        self.assertEqual((inv["model"], inv["serial"]), ("1800-8G", None))
        self.assertIn("busy", inv["extra"]["web"])
        self.assertNotIn(("POST", "/login.html"), web.log)           # never taken over
        d, web, _ = hp(snmp=False, person=True)
        with self.assertRaises(DriverError) as r:
            d.inventory()
        self.assertTrue(r.exception.busy)

    def test_neighbors_snmp(self):
        d, web, _ = hp()
        nb = d.neighbors()
        self.assertEqual(nb[0], {"local_port": "1", "chassis_id": "02:00:00:00:00:10", "port_id": "ether4", "port_desc": "sw-desk",
                                 "sys_name": "sw-core", "sys_desc": "MikroTik RouterOS 7.19.6 (stable) CRS328-24P-4S+",
                                 "mgmt_addr": "192.0.2.10", "caps": ["bridge", "router"], "proto": "lldp"})
        self.assertEqual((nb[1]["local_port"], nb[1]["port_id"], nb[1]["caps"], nb[1]["mgmt_addr"]),
                         ("4", "02:00:00:00:d0:04", ["station"], "192.0.2.60"))
        self.assertEqual(web.log, [])                                # SNMP only: no web session

    def test_neighbors_web_fallback(self):
        d, web, _ = hp(snmp=False)
        nb = d.neighbors()
        self.assertEqual([(n["local_port"], n["sys_name"], n["caps"], n["mgmt_addr"]) for n in nb],
                         [("1", "sw-core", ["bridge", "router"], "192.0.2.10"), ("4", "nas-1", ["station"], "192.0.2.60")])
        self.assertIsNone(d.macs())
        self.assertIsNone(d.metrics())

    def test_lldp_page_variants(self):
        js = ('<script>var lldpLocalPort = new Array("Port 3","")\nvar lldpChassisId = new Array("02-00-00-00-00-77","")\n'
              'var lldpPortId = new Array("gi4","")\nvar lldpSysName = new Array("sg","")\n</script>')
        self.assertEqual([(n["local_port"], n["chassis_id"], n["port_id"], n["sys_name"]) for n in hp1810g.parse_lldp_page(js)],
                         [("3", "02:00:00:00:00:77", "gi4", "sg")])
        self.assertEqual(hp1810g.parse_lldp_page("<html>LLDP: no neighbors found</html>"), [])
        with self.assertRaises(DriverError):
            hp1810g.parse_lldp_page("<html><title>Login</title></html>")

    def test_macs_qbridge_and_bridge_fallback(self):
        d, _, _ = hp()
        macs = d.macs()
        self.assertEqual(len(macs), 10)          # self (status 4, port 0) and the 01:80:c2 group address left out
        self.assertIn({"mac": "02:00:00:00:d0:04", "vlan": 10, "port": "4", "dynamic": True}, macs)
        v = {k: x for k, x in hp_values().items() if not k.startswith("1.3.6.1.2.1.17.7.")}
        d, _, _ = hp(values=v)
        macs = d.macs()
        self.assertEqual(len(macs), 10)
        self.assertIn({"mac": "02:00:00:00:d0:04", "vlan": None, "port": "4", "dynamic": None}, macs)

    def test_metrics(self):
        d, _, _ = hp()
        m = d.metrics()
        self.assertEqual([p["port"] for p in m["ports"]], [str(n) for n in range(1, 9)])   # no 'IP Interface'
        p = {x["port"]: x for x in m["ports"]}
        self.assertEqual((p["1"]["rx_bytes"], p["1"]["tx_disc"], p["3"]["rx_err"], p["3"]["speed_mbps"]), (81111111111, 2, 5, 100))
        self.assertEqual((p["6"]["up"], p["6"]["speed_mbps"]), (False, 0))
        self.assertEqual(m["device"]["uptime_s"], 1234567)
        # 32-bit counters when the agent has no ifXTable
        v = {k: x for k, x in hp_values().items() if not k.startswith("1.3.6.1.2.1.31.")}
        p = {x["port"]: x for x in hp(values=v)[0].metrics()["ports"]}
        self.assertEqual((p["2"]["rx_bytes"], p["2"]["speed_mbps"]), (2222222, 1000))

    def test_probe(self):
        d, _, _ = hp()
        self.assertEqual(d.probe()["detail"], "SNMP ok: PROCURVE J9029A - PA.03.01; web login ok")
        p = hp(person=True)[0].probe()
        self.assertEqual((p["ok"], p["busy"]), (True, True))
        v = hp_values()
        v["1.3.6.1.2.1.1.1.0"] = b"Linux nas 6.1"
        self.assertFalse(hp(values=v)[0].probe()["ok"])
        web = ReplayWeb(os.path.join(FIX, "hp1810g"), password="right")
        p = hp1810g.HP1810G(web=hp1810g.HPWeb("http://192.0.2.28", "wrong", opener=web)).probe()
        self.assertEqual((p["ok"], p["error"]), (False, "the switch refused the web password"))
        self.assertFalse(hp1810g.HP1810G().probe()["ok"])           # nothing configured

    def test_parsers(self):
        self.assertEqual(hp1810g.parse_sysdescr("PROCURVE J9029A - PA.03.01"), {"part": "J9029A", "model": "1800-8G", "firmware": "PA.03.01"})
        self.assertEqual(hp1810g.parse_sysdescr("something else")["part"], "")
        self.assertEqual((hp1810g.port_of_ifdescr("Port #7"), hp1810g.port_of_ifdescr("IP Interface")), ("7", None))
        pairs = hp1810g.parse_status_pairs(FixtureDir(os.path.join(FIX, "hp1810g")).text("status_ov.html"))
        self.assertEqual((pairs["Serial Number"], pairs["System Name"]), ("TEST00HP01", "sw-desk"))

    def test_community_builds_an_snmp_client(self):
        d = hp1810g.HP1810G(url="http://192.0.2.28", password="", community="c")
        self.assertEqual((d.snmp.host, d.snmp.community), ("192.0.2.28", "c"))
        self.assertIsNone(hp1810g.HP1810G(url="http://192.0.2.28").snmp)


class SG300Reads(unittest.TestCase):
    def setUp(self):
        self.d, self.cli = sg()

    def test_inventory(self):
        inv = self.d.inventory()
        self.assertEqual({k: inv[k] for k in ("vendor", "model", "serial", "firmware", "hw_rev", "uptime_s", "poe")},
                         {"vendor": "Cisco", "model": "SG300-10PP-K9", "serial": "PSZ00000000", "firmware": "1.4.11.5",
                          "hw_rev": "V02", "uptime_s": ((3 * 24 + 2) * 60 + 27) * 60 + 46, "poe": {"budget_w": 62.0, "used_w": 11.0}})
        self.assertEqual(inv["modules"], [{"slot": "GigabitEthernet9", "kind": "sfp", "vendor": None, "model": "MGBSX1", "serial": "TESTSFP0009"}])
        self.assertEqual(len(self.cli.sent), 1)

    def test_neighbors(self):
        nb = self.d.neighbors()
        self.assertEqual(nb[0], {"local_port": "gi1", "chassis_id": "02:00:00:00:00:10", "port_id": "ether7", "port_desc": "ether7",
                                 "sys_name": "sw-core", "sys_desc": "MikroTik RouterOS 7.19.6 (stable) CRS328-24P-4S+",
                                 "mgmt_addr": "192.0.2.10", "caps": ["bridge", "router"], "proto": "lldp"})
        self.assertEqual((nb[1]["caps"], nb[1]["mgmt_addr"], nb[1]["sys_name"]), (["bridge", "wlan-ap"], "192.0.2.22", "ap-office"))
        self.assertEqual(self.cli.sent, [["show lldp neighbors"], ["show lldp neighbors gi1", "show lldp neighbors gi2"]])

    def test_neighbors_without_detail_or_lldp(self):
        rows = sg300.parse_lldp_neighbors(FixtureDir(os.path.join(FIX, "sg300")).text("show_lldp_neighbors.txt"))
        self.assertEqual(rows[1], {"port": "gi2", "device_id": "00:00:5e:00:53:21", "port_id": "00:00:5e:00:53:21", "name": "ap-office",
                                   "caps": ["B", "W"], "ttl": 118})

        cli = ReplayCli(os.path.join(FIX, "sg300"))
        has = cli.fx.has
        cli.fx.has = lambda name: not name.startswith("show_lldp") and has(name)
        self.assertEqual(sg300.SG300(cli=cli).neighbors(), [])     # '% Unrecognized command' (LLDP off) → none

        cli = ReplayCli(os.path.join(FIX, "sg300"))
        cli.fx.has = lambda name: name != "show_lldp_neighbors_gi2.txt" and has(name)
        nb = sg300.SG300(cli=cli).neighbors()
        self.assertEqual((nb[1]["sys_name"], nb[1]["caps"], nb[1]["sys_desc"]), ("ap-office", ["bridge", "wlan-ap"], None))

    def test_macs(self):
        macs = self.d.macs()
        self.assertEqual(len(macs), 5)
        self.assertEqual(macs[0], {"mac": "00:00:5e:00:53:10", "vlan": 1, "port": "gi1", "dynamic": True})

    def test_metrics(self):
        m = self.d.metrics()
        p = {x["port"]: x for x in m["ports"]}
        self.assertEqual(sorted(p, key=lambda s: int(s[2:])), [f"gi{i}" for i in range(1, 11)])
        self.assertEqual((p["gi1"]["rx_bytes"], p["gi1"]["tx_bytes"], p["gi1"]["speed_mbps"]), (71234567, 91234567, 1000))
        self.assertEqual((p["gi3"]["rx_err"], p["gi3"]["poe_w"], p["gi3"]["speed_mbps"]), (4, 3.9, 100))
        self.assertEqual((p["gi5"]["tx_err"], p["gi4"]["up"], p["gi4"]["speed_mbps"]), (1, False, 0))
        self.assertEqual((p["gi9"]["poe_w"], p["gi1"]["rx_disc"]), (None, None))   # no PoE there; no discard counter
        self.assertEqual(m["device"], {"cpu_pct": 6.0, "mem_used": None, "mem_total": None, "temp_c": 40.0, "uptime_s": 268066})
        self.assertEqual(len(self.cli.sent), 2)                      # first call: ports learnt, counters in a 2nd session
        self.d.metrics()
        self.assertEqual(len(self.cli.sent), 3)                      # then one session

    def test_probe(self):
        self.assertEqual(self.d.probe()["detail"], "ssh + CLI ok: SW 1.4.11.5, HW V02")

        class Down(sg300.Cli):
            def run(self, lines):
                raise DriverError("no prompt from the switch in time (auto-login off, or a login menu?)")
        p = sg300.SG300(cli=Down()).probe()
        self.assertEqual((p["ok"], p["vendor"]), (False, "Cisco"))
        self.assertIn("auto-login", p["error"])

    def test_parsers(self):
        self.assertIsNone(sg300.parse_cpu("CPU utilization service is off."))
        self.assertEqual(sg300.parse_cpu("five seconds: 12%"), 12.0)
        self.assertEqual(sg300.parse_temperature("Temperature: 51 C"), 51.0)
        self.assertIsNone(sg300.parse_temperature("no sensor"))
        c = sg300.parse_counters("Port      InUcastPkts  InMcastPkts  InBcastPkts  InOctets\n------ --- --- --- ---\n"
                                 "gi1 1 2 3 400\ngi2 1 2 3 500\nFCS Errors: 9")
        self.assertEqual(c, {"gi1": {"rx_bytes": 400, "tx_bytes": None, "rx_err": None, "tx_err": None},
                             "gi2": {"rx_bytes": 500, "tx_bytes": None, "rx_err": None, "tx_err": None}})   # 2 ports: errors are no one's
        inv = sg300.parse_inventory_all('NAME: "1", DESCR: "x"\nPID: A-K9 , VID: V01 , SN: S1')
        self.assertEqual(inv, [{"name": "1", "descr": "x", "PID": "A-K9", "VID": "V01", "SN": "S1"}])
        self.assertEqual(sg300.parse_power_consumption("gi2  30.0  7.1  53.8  132\ngi3 bogus"), {"gi2": 7.1})


if __name__ == "__main__":
    unittest.main()

"""The fixture harness (sdk/python/labswitch/fixtures.py) and tools/record-fixtures: names, the read-only guard,
the replay transports, snmpwalk text, the scrubber, recording through wrapped transports (a replayed device stands in
for the real one: nothing here touches a network), and the hygiene of the committed fixtures."""
import contextlib
import importlib.machinery
import io
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "sdk", "python"))
from labswitch import fixtures as fx  # noqa: E402
from labswitch.drivers import hp1810g, routeros, sg300  # noqa: E402
from labswitch.drivers.base import DriverError  # noqa: E402

FIX = os.path.join(HERE, "fixtures")
BRANDS = ("routeros", "hp1810g", "sg300")


def quiet(fn, *a):
    with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
        rc = fn(*a)
    return rc, out.getvalue() + err.getvalue()


def load_tool():
    path = os.path.join(ROOT, "tools", "record-fixtures")
    loader = importlib.machinery.SourceFileLoader("record_fixtures", path)
    spec = importlib.util.spec_from_loader("record_fixtures", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class Names(unittest.TestCase):
    def test_names(self):
        self.assertEqual(fx.cli_name("show lldp neighbors gi1"), "show_lldp_neighbors_gi1.txt")
        self.assertEqual(fx.cli_name("show interfaces counters gi1/0/1"), "show_interfaces_counters_gi1-0-1.txt")
        self.assertEqual(fx.web_name("/ports/ports_config.html"), "ports_config.html")
        self.assertEqual(fx.web_name("/lldp/lldptbl.html?port=3&x=a b"), "lldptbl__port=3_x=a_b.html")
        self.assertEqual(fx.rest_name("get", "/interface/bridge/host"), "GET_interface_bridge_host.json")
        self.assertEqual(fx.rest_name("POST", "/rest/interface/ethernet/monitor?x=1"), "POST_interface_ethernet_monitor.json")

    def test_every_fixture_dir_says_where_it_came_from(self):
        for b in BRANDS:
            meta = fx.FixtureDir(os.path.join(FIX, b)).meta()
            self.assertIn(meta.get("source"), ("recorded", "synthetic", "mixed"), b)
            self.assertTrue(meta.get("note"), b)


class ReadOnlyGuard(unittest.TestCase):
    def test_matrix(self):
        ok = [("rest", "GET", "/interface", None), ("rest", "POST", "/interface/ethernet/monitor", {"numbers": "ether1", "once": ""}),
              ("rest", "POST", "/interface/print", {".proplist": "name"}), ("web", "GET", "/ports/ports_config.html", None),
              ("web", "POST", "/login.html", None), ("web", "POST", "/logout.html", None), ("cli", "RUN", "show version", None),
              ("cli", "RUN", "show interfaces status", None), ("cli", "RUN", "terminal datadump", None), ("cli", "RUN", "exit", None),
              ("snmp", "GET", "1.3.6", None), ("snmp", "WALK", "1.3.6", None)]
        bad = [("rest", "PATCH", "/interface/ethernet/*1", {"comment": "x"}), ("rest", "PUT", "/system/scheduler", {}),
               ("rest", "DELETE", "/system/scheduler/*1", None), ("rest", "POST", "/system/identity/set", {"name": "x"}),
               ("rest", "POST", "/interface/ethernet/poe/power-cycle", {"numbers": "ether1"}),
               ("rest", "POST", "/interface/ethernet/monitor", {"numbers": "ether1"}),           # not `once`: streams
               ("rest", "POST", "/interface/ethernet/monitor", {"numbers": "ether1", "once": "", "disabled": "yes"}),
               ("web", "POST", "/ports/ports_config.html", None), ("web", "PUT", "/x", None),
               ("cli", "RUN", "configure", None), ("cli", "RUN", "copy running-config startup-config", None),
               ("cli", "RUN", "interface gi1", None), ("cli", "RUN", "reload", None), ("cli", "RUN", "show version | include x", None),
               ("cli", "RUN", "show crypto key pubkey-chain ssh", None), ("cli", "RUN", "write memory", None),
               ("snmp", "SET", "1.3.6", None), ("other", "GET", "x", None)]
        for kind, m, t, b in ok:
            self.assertTrue(fx.is_read_only(kind, m, t, b), (kind, m, t))
        for kind, m, t, b in bad:
            self.assertFalse(fx.is_read_only(kind, m, t, b), (kind, m, t))


class Replay(unittest.TestCase):
    def test_rest(self):
        r = fx.ReplayRest(os.path.join(FIX, "routeros"))
        rows = r.call("GET", "/interface", query="name=ether3&.proplist=name%2Crunning")
        self.assertEqual(rows, [{"name": "ether3", "running": "true"}])
        mon = r.call("POST", "/interface/ethernet/monitor", {"numbers": "ether2,ether6", "once": ""})
        self.assertEqual([m["name"] for m in mon], ["ether2", "ether6"])
        self.assertEqual(r.call("GET", "/system/identity"), {"name": "sw-core"})
        with self.assertRaises(fx.ReadOnly):
            r.call("PATCH", "/interface/ethernet/*1", {"comment": "x"})
        with self.assertRaises(fx.Missing):
            r.call("GET", "/routing/bgp/session")

    def test_web_session(self):
        w = fx.ReplayWeb(os.path.join(FIX, "hp1810g"), password="pw")
        self.assertIn("implementLoginFrames", w("GET", "/ports/ports_config.html", None))
        self.assertIn("showFailedLogin", w("POST", "/login.html", [("password", "no")]))
        self.assertIn("<frameset", w("POST", "/login.html", [("password", "pw")]))
        self.assertIn("spdDupArray", w("GET", "/ports/ports_config.html", None))
        with self.assertRaises(fx.ReadOnly):
            w("POST", "/ports/ports_config.html", [("S01", "3")])
        w.person = True
        self.assertIn("Duplicate Administrator", w("GET", "/status/status_ov.html", None))

    def test_cli(self):
        c = fx.ReplayCli(os.path.join(FIX, "sg300"))
        out = sg300.split_transcript(c.run(["show version", "show nothing"]), ["show version", "show nothing"])
        self.assertTrue(out["show version"].startswith("SW version"))
        self.assertEqual(out["show nothing"], "% Unrecognized command")
        with self.assertRaises(fx.ReadOnly):
            c.run(["configure", "hostname x"])

    def test_snmpwalk_text(self):
        text = ('# header\n.1.3.6.1.2.1.1.1.0 = STRING: "a \\"q\\" b"\n.1.3.6.1.2.1.1.2.0 = OID: .1.3.6.1.4.1.9\n'
                ".1.3.6.1.2.1.1.3.0 = Timeticks: (12345) 0:02:03.45\n.1.3.6.1.2.1.2.2.1.8.1 = INTEGER: up(1)\n"
                ".1.3.6.1.2.1.2.2.1.10.1 = Counter32: 77\n.1.3.6.1.2.1.31.1.1.1.6.1 = Counter64: 18446744073709551615\n"
                ".1.3.6.1.2.1.2.2.1.5.1 = Gauge32: 1000000000\n.1.0.8802.1.1.2.1.4.1.1.5.0.1.1 = Hex-STRING: 02 00 00 00 00 10\n"
                ".1.3.6.1.2.1.4.20.1.1.192.0.2.5 = IpAddress: 192.0.2.5\n.1.3.6.1.2.1.1.4.0 = \"\"\n")
        v = fx.parse_snmpwalk(text)
        self.assertEqual(v["1.3.6.1.2.1.1.1.0"], b'a "q" b')
        self.assertEqual(v["1.3.6.1.2.1.1.2.0"], "1.3.6.1.4.1.9")
        self.assertEqual((v["1.3.6.1.2.1.1.3.0"], v["1.3.6.1.2.1.2.2.1.8.1"]), (12345, 1))
        self.assertEqual(v["1.3.6.1.2.1.31.1.1.1.6.1"], 2**64 - 1)
        self.assertEqual(v["1.0.8802.1.1.2.1.4.1.1.5.0.1.1"], bytes.fromhex("020000000010"))
        self.assertEqual((v["1.3.6.1.2.1.4.20.1.1.192.0.2.5"], v["1.3.6.1.2.1.1.4.0"]), ("192.0.2.5", b""))
        self.assertEqual(fx.parse_snmpwalk(fx.format_snmpwalk(v)), v)            # round trip
        s = fx.ReplaySnmp(v)
        self.assertEqual([o for o, _ in s.walk("1.3.6.1.2.1.1")], ["1.3.6.1.2.1.1.1.0", "1.3.6.1.2.1.1.2.0", "1.3.6.1.2.1.1.3.0",
                                                                  "1.3.6.1.2.1.1.4.0"])
        self.assertEqual(s.get([".1.3.6.1.2.1.1.3.0", "1.9"]), {"1.3.6.1.2.1.1.3.0": 12345, "1.9": None})
        with self.assertRaises(ValueError):
            fx.parse_snmpwalk(".1.3 = Opaque: 00")


class Scrub(unittest.TestCase):
    def test_consistent_replacements(self):
        s = fx.Scrubber(["SERIAL123", "office-sw"], keep=["1.4.11.6"])
        text = ("a4:5e:60:11:22:33 A4-5E-60-11-22-33 a45e.6011.2233 b8:27:eb:00:00:01 ff:ff:ff:ff:ff:ff\n"
                "10.0.0.7 10.0.0.7 10.0.0.8 255.255.255.0 192.0.2.9 127.0.0.1 SW 1.4.11.5 1.4.11.6\n"
                "serial SERIAL123 name office-sw not office-sw2 {\"office-sw\": \"office-sw\"}\n"
                ".1.3.6.1.2.1.17.4.3.1.2.164.94.96.17.34.51 = INTEGER: 3\n"
                ".1.3.6.1.2.1.17.7.1.2.2.1.2.10.164.94.96.17.34.51 = INTEGER: 3\n"
                ".1.0.8802.1.1.2.1.4.2.1.3.0.1.1.1.4.10.0.0.7 = INTEGER: 2\n"
                ".1.0.8802.1.1.2.1.4.1.1.5.0.1.1 = Hex-STRING: A4 5E 60 11 22 33\n")
        out = s.text(text).split("\n")
        self.assertEqual(out[0], "02:00:00:00:00:01 02-00-00-00-00-01 0200.0000.0001 02:00:00:00:00:02 ff:ff:ff:ff:ff:ff")
        self.assertEqual(out[1], "192.0.2.1 192.0.2.1 192.0.2.2 255.255.255.0 192.0.2.9 127.0.0.1 SW 1.4.11.5 1.4.11.6")
        self.assertEqual(out[2], 'serial scrubbed1 name scrubbed2 not office-sw2 {"office-sw": "scrubbed2"}')
        self.assertEqual(out[3], ".1.3.6.1.2.1.17.4.3.1.2.2.0.0.0.0.1 = INTEGER: 3")
        self.assertEqual(out[4], ".1.3.6.1.2.1.17.7.1.2.2.1.2.10.2.0.0.0.0.1 = INTEGER: 3")
        self.assertEqual(out[5], ".1.0.8802.1.1.2.1.4.2.1.3.0.1.1.1.4.192.0.2.1 = INTEGER: 2")
        self.assertEqual(out[6], ".1.0.8802.1.1.2.1.4.1.1.5.0.1.1 = Hex-STRING: 02 00 00 00 00 01")

    def test_macs_inside_values_and_eui64(self):
        s = fx.Scrubber()
        text = ('"designated-bridge-id": "0x1000.00:00:5E:00:53:F1"\n'
                "fe80::200:5eff:fe00:53f1 fe80::200:5eff:fe00:53a2%ether1 fd00:1:2:3:200:5eff:fe00:53f1\n"
                "fe80::1 :: ::1 ::/0 2001:db8::5 ff02::1 fd00:1:2:3:1234:5678:9abc:def0 fd00:1:2:3::1\n"
                "10:21:09 2026-12-11 10:21:09 00:00:5e:00:53:f1\n")
        out = s.text(text).split("\n")
        self.assertEqual(out[0], '"designated-bridge-id": "0x1000.02:00:00:00:00:01"')
        # the MAC inside an EUI-64 interface id gets the same stand-in as the MAC itself; link-local stays fe80::/64
        self.assertEqual(out[1], "fe80::ff:fe00:1 fe80::ff:fe00:2%ether1 2001:db8:0:1:0:ff:fe00:1")
        self.assertEqual(out[2], "fe80::1 :: ::1 ::/0 2001:db8::5 ff02::1 2001:db8:0:1::1:1 2001:db8:0:1::1")
        self.assertEqual(out[3], "10:21:09 2026-12-11 10:21:09 02:00:00:00:00:01")

    def test_json_answers(self):
        s = fx.Scrubber(["sw-a"])
        files = {
            "GET_interface.json": json.dumps([
                {"name": "bridge", "type": "bridge", "comment": "defconf"},
                {"name": "br-home", "type": "bridge", "comment": "main bridge in the basement"},
                {"name": "Basement", "type": "vlan"},
                {"name": "ether2", "type": "ether", "comment": "AP flat 12B", "last-link-up-time": "2026-12-11 10:21:09"}],
                indent=1, sort_keys=True) + "\n",
            "GET_interface_vlan.json": json.dumps([{"name": "Basement", "vlan-id": "1211", "interface": "br-home"},
                                                   {"name": "Mgmt-x", "vlan-id": "1", "interface": "br-home"}]),
            "GET_interface_bridge_vlan.json": json.dumps([{"vlan-ids": "1-2,1211", "bridge": "br-home", "comment": "added by pvid"},
                                                          {"vlan-ids": "", "bridge": "bridge"}]),
            "GET_interface_bridge_port.json": json.dumps([{"pvid": "1211", "interface": "ether2", "bridge": "br-home"}]),
            "GET_system_routerboard.json": json.dumps({"serial-number": "HAB1234XYZ", "model": "CRS328"}),
            "GET_system_license.json": json.dumps({"software-id": "AB12-CD34"}),
            "GET_system_resource.json": json.dumps({"build-time": "2025-09-12 09:02:42", "uptime": "1w2d"}),
            "GET_system_clock.json": json.dumps({"date": "2026-12-11", "time": "14:56:37", "time-zone-name": "Europe/Oslo",
                                                 "gmt-offset": "+01:00"}),
            "GET_user.json": json.dumps([{"name": "mon", "comment": "exporter on host 104", "last-logged-in": "2026-11-03 22:03:00"}]),
            "GET_system_identity.json": json.dumps({"name": "sw-a"}),
        }
        out = {k: json.loads(v) for k, v in s.files(files).items()}
        ifs = out["GET_interface.json"]
        self.assertEqual(ifs[0], {"name": "bridge", "type": "bridge", "comment": "defconf"})   # a device default stays
        self.assertEqual((ifs[1]["name"], ifs[1]["type"]), ("bridge-1", "bridge"))
        self.assertTrue(ifs[1]["comment"].startswith("comment "))
        self.assertEqual(ifs[2]["name"], "vlan20")                                   # VLAN names follow the new id
        self.assertEqual(ifs[3]["last-link-up-time"], "2000-01-01 00:00:00")
        vl = out["GET_interface_vlan.json"]
        self.assertEqual([(v["name"], v["vlan-id"], v["interface"]) for v in vl], [("vlan20", "20", "bridge-1"), ("vlan1", "1", "bridge-1")])
        bv = out["GET_interface_bridge_vlan.json"]
        self.assertEqual((bv[0]["vlan-ids"], bv[0]["comment"], bv[1]["vlan-ids"]), ("1,10,20", "added by pvid", ""))
        self.assertEqual(out["GET_interface_bridge_port.json"][0]["pvid"], "20")
        self.assertEqual(out["GET_system_routerboard.json"], {"serial-number": "SERIAL0002", "model": "CRS328"})
        self.assertNotIn("AB12-CD34", json.dumps(out))
        self.assertEqual(out["GET_system_resource.json"]["build-time"], "2025-09-12 09:02:42")    # firmware: public
        self.assertEqual(out["GET_system_clock.json"], {"date": "2000-01-01", "time": "00:00:00", "time-zone-name": "Etc/UTC",
                                                        "gmt-offset": "+00:00"})
        u = out["GET_user.json"][0]
        self.assertEqual((u["name"], u["last-logged-in"]), ("mon", "2000-01-01 00:00:00"))
        self.assertTrue(u["comment"].startswith("comment "))
        self.assertEqual(out["GET_system_identity.json"], {"name": "scrubbed1"})
        raw = json.dumps(out)
        for secret in ("basement", "Basement", "br-home", "1211", "flat 12B", "host 104", "Oslo", "2026-", "HAB1234XYZ"):
            self.assertNotIn(secret, raw)

    def test_rescrub_keeps_stand_ins_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "GET_interface_bridge_port.json"), "w") as f:
                f.write(json.dumps([{"designated-bridge-id": "0x1000.00:00:5E:00:53:F1", "mac": "02:00:00:00:00:01",
                                     "comment": "desk"}], indent=1, sort_keys=True) + "\n")
            with open(os.path.join(d, "_meta.json"), "w") as f:
                f.write('{"note": "untouched"}\n')
            self.assertEqual(fx.rescrub(d), ["GET_interface_bridge_port.json"])
            row = fx.FixtureDir(d).json("GET_interface_bridge_port.json")[0]
            self.assertEqual(row, {"designated-bridge-id": "0x1000.02:00:00:00:00:02", "mac": "02:00:00:00:00:01",
                                   "comment": "comment 1"})
            self.assertEqual(fx.rescrub(d), [])
            self.assertEqual(fx.FixtureDir(d).meta(), {"note": "untouched"})

    def test_committed_recordings_are_scrubbed(self):
        """Every real recording in tests/fixtures/*-recorded: scrubbing it again changes nothing, and no MAC (also in
        an EUI-64 IPv6 address) is outside the 02:00:00 stand-ins."""
        dirs = [os.path.join(FIX, n) for n in sorted(os.listdir(FIX)) if n.endswith("-recorded")]
        self.assertTrue(dirs)
        mac = re.compile(r"(?i)(?<![0-9a-f:-])([0-9a-f]{2}[:-]){5}[0-9a-f]{2}(?![0-9a-f:-])")
        eui = re.compile(r"(?i)([0-9a-f]{1,4}):([0-9a-f]{0,2})ff:fe([0-9a-f]{2}):([0-9a-f]{1,4})(?![0-9a-f:])")
        for d in dirs:
            with tempfile.TemporaryDirectory() as tmp:
                for n in os.listdir(d):
                    shutil.copy(os.path.join(d, n), tmp)
                self.assertEqual(fx.rescrub(tmp), [], d)
            for n in os.listdir(d):
                with open(os.path.join(d, n), encoding="latin-1") as f:
                    t = f.read()
                for m in mac.finditer(t):
                    self.assertRegex(m.group(0).lower().replace("-", ":"), r"^(02:00:00|00:00:00|ff:ff:ff)", f"{d}/{n}")
                for m in eui.finditer(t):
                    self.assertEqual(int(m.group(1), 16) >> 8, 0, f"{d}/{n}: {m.group(0)}")

    def test_words_from_results(self):
        res = {"inventory": {"serial": "SN1234", "modules": [{"serial": "SFP99"}], "firmware": "1.4.11.5"},
               "neighbors": [{"sys_name": "core-sw", "chassis_id": "02:00:00:00:00:01"}, {"sys_name": None, "chassis_id": "chassis-7"}],
               "read": {"device": {"name": "desk", "location": "attic", "contact": ""}}}
        self.assertEqual(sorted(fx.sensitive_words(res)), ["SFP99", "SN1234", "attic", "chassis-7", "core-sw", "desk"])
        self.assertEqual(fx.keep_values(res), ["1.4.11.5"])
        # the owner's own labels (HTML/CLI recordings get no key-based scrub): descriptions, VLAN and LLDP names
        res["read"].update(ports=[{"id": "1", "description": "AP flat 12B"}, {"id": "2", "description": "Port #2"}],
                           vlans=[{"id": 1, "name": "DEFAULT_VLAN"}, {"id": 1211, "name": "Basement"}],
                           lldp=[{"port": "1", "name": "office-ap"}])
        self.assertEqual(sorted(fx.sensitive_words(res))[:3], ["AP flat 12B", "Basement", "SFP99"])
        self.assertIn("office-ap", fx.sensitive_words(res))
        self.assertNotIn("Port #2", fx.sensitive_words(res))
        self.assertNotIn("DEFAULT_VLAN", fx.sensitive_words(res))


class Recording(unittest.TestCase):
    """A replayed device stands in for the real one: the Recorder wraps it like it wraps a live transport."""

    def test_rest_records_whole_answers_and_refuses_writes(self):
        real = fx.ReplayRest(os.path.join(FIX, "routeros"))
        rec = fx.Recorder("routeros", header="test")
        d = routeros.RouterOS(rest=rec.rest(real))
        st = d.read()
        self.assertEqual(st["device"]["name"], "sw-core")
        self.assertTrue(all(q == "" for _, _, _, q in real.log))      # asked for every property, filtered locally
        files = rec.contents()
        self.assertEqual(json.loads(files["GET_interface.json"]), fx.FixtureDir(os.path.join(FIX, "routeros")).json("GET_interface.json"))
        n = len(real.log)
        with self.assertRaises(fx.ReadOnly):
            d.apply([{"op": "port", "target": "ether5", "field": "description", "before": "", "after": "x"}], st)
        with self.assertRaises(fx.ReadOnly):
            d.arm("c1", [], st, 30)
        self.assertEqual(len(real.log), n)                           # refused before it reached the device

    def test_web_records_pages_not_the_session(self):
        real = fx.ReplayWeb(os.path.join(FIX, "hp1810g"))
        rec = fx.Recorder("hp1810g")
        d = hp1810g.HP1810G(web=hp1810g.HPWeb("http://192.0.2.28", opener=rec.web(real)))
        d.read()
        self.assertEqual(sorted(rec.files), ["ports_config.html", "system_name.html"])
        with self.assertRaises(fx.ReadOnly):
            d.apply([{"op": "system", "target": "system", "field": "name", "before": "a", "after": "b"}], None)
        self.assertNotIn(("POST", "/system/system_name.html"), real.log)
        real.person = True
        rec2 = fx.Recorder("hp1810g")
        with self.assertRaises(DriverError) as r:
            hp1810g.HP1810G(web=hp1810g.HPWeb("http://x", opener=rec2.web(real))).read()
        self.assertTrue(r.exception.busy)
        self.assertEqual(rec2.files, {})                             # the busy page is not a fixture

    def test_cli_and_snmp(self):
        rec = fx.Recorder("sg300", header="recorded in a test")
        d = sg300.SG300(cli=rec.cli(fx.ReplayCli(os.path.join(FIX, "sg300")), split=sg300.split_transcript))
        d.inventory()
        self.assertEqual(rec.files["show_version.txt"].split("\n")[0], "# recorded in a test")
        self.assertEqual(fx.strip_header(rec.files["show_version.txt"]).strip(),
                         fx.FixtureDir(os.path.join(FIX, "sg300")).text("show_version.txt").strip())
        with self.assertRaises(fx.ReadOnly):
            d.save()
        rec = fx.Recorder("hp1810g", header="h")
        snmp = rec.snmp(fx.ReplaySnmp(os.path.join(FIX, "hp1810g")))
        hp1810g.HP1810G(snmp=snmp).macs()
        walk = fx.parse_snmpwalk(rec.contents()["snmpwalk.txt"])
        self.assertIn("1.3.6.1.2.1.17.7.1.2.2.1.2.10.2.0.0.0.208.4", walk)

    def test_tool_end_to_end_with_scrub(self):
        tool = load_tool()
        tool.build = lambda args, rec: routeros.RouterOS(rest=rec.rest(fx.ReplayRest(os.path.join(FIX, "routeros"))))
        with tempfile.TemporaryDirectory() as out:
            rc, said = quiet(tool.main, ["routeros", "--url", "http://192.0.2.10", "--out", out, "--scrub", "--scrub-word", "lan"])
            self.assertEqual(rc, 0)
            self.assertIn("(scrubbed)", said)
            meta = fx.FixtureDir(out).meta()
            self.assertEqual((meta["source"], meta["scrubbed"]), ("recorded", True))
            raw = "".join(fx.FixtureDir(out).raw(n) for n in os.listdir(out))
            for secret in ("TEST0000RB01", "TESTSFP0001", "sw-core", "sw-desk", "00:00:5E:00:53:01", '"lan"'):
                self.assertNotIn(secret, raw)
            for kept in ("192.0.2.28", '"1.4.11.5"', "wlan-ap", "vlan10", '"vlan-ids"'):   # doc range, versions, not-words
                self.assertIn(kept, raw)
            d = routeros.RouterOS(rest=fx.ReplayRest(out))         # the scrubbed recording still drives the driver
            self.assertEqual(len(d.read()["ports"]), 9)
            self.assertEqual(len(d.macs()), 24)
            self.assertEqual(d.inventory()["serial"], "scrubbed1")
            self.assertEqual(sorted(n["local_port"] for n in d.neighbors()), ["ether1", "ether2", "ether3", "ether4", "ether7", "vlan10"])

    def test_tool_stops_on_a_write(self):
        tool = load_tool()

        class Sneaky(routeros.RouterOS):
            def inventory(self):
                self.rest.call("POST", "/system/reboot", {})
        tool.build = lambda args, rec: Sneaky(rest=rec.rest(fx.ReplayRest(os.path.join(FIX, "routeros"))))
        with tempfile.TemporaryDirectory() as out:
            rc, said = quiet(tool.main, ["routeros", "--out", out])
            self.assertEqual(rc, 2)
            self.assertIn("refused (read-only): rest POST /system/reboot", said)
            self.assertEqual(os.listdir(out), [])

    def test_dry_run_writes_nothing(self):
        tool = load_tool()
        tool.build = lambda args, rec: sg300.SG300(cli=rec.cli(fx.ReplayCli(os.path.join(FIX, "sg300")), split=sg300.split_transcript))
        rc, said = quiet(tool.main, ["sg300", "--methods", "inventory"])
        self.assertEqual(rc, 0)
        self.assertIn("show_inventory.txt", said)
        self.assertIn("dry run", said)


class Hygiene(unittest.TestCase):
    """No real addresses in the committed fixtures: documentation ranges only."""
    MAC = re.compile(r"(?<![0-9a-f:])([0-9a-f]{2}(?::[0-9a-f]{2}){5}|[0-9a-f]{2}(?:-[0-9a-f]{2}){5})(?![0-9a-f:])", re.I)
    IP = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?![\d.])")

    def test_fixture_addresses(self):
        for b in BRANDS:
            d = os.path.join(FIX, b)
            for name in sorted(os.listdir(d)):
                text = fx.FixtureDir(d).raw(name)
                if name == "snmpwalk.txt":     # OIDs are not addresses (the values are)
                    text = "\n".join(re.sub(r"^\S+ = ", "", line) for line in text.split("\n"))
                for m in self.MAC.findall(text):
                    mac = m.lower().replace("-", ":")
                    self.assertTrue(mac.startswith(("02:00:00:", "00:00:5e:00:53:", "01:80:c2:", "00:23:47:00:00:")),
                                    f"{b}/{name}: {m}")
                for ip in self.IP.findall(text):
                    if re.match(r"^\d+\.\d+\.\d+\.\d+$", ip) and not ip.startswith(("192.0.2.", "255.", "0.", "1.4.", "1.3.")):
                        self.fail(f"{b}/{name}: {ip}")


if __name__ == "__main__":
    unittest.main()

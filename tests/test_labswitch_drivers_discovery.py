"""L2 discovery (sdk/python/labswitch/discovery.py): the overlay built from the three drivers' neighbors() + macs()
on their fixtures and a synthetic hand-made map (confirmed / new / conflict, uplink and crowded ports, UniFi
clients), and that the real deploy/topology.json is read but never changed."""
import copy
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "sdk", "python"))
from labswitch.discovery import build_overlay, device_input, label_ports, short  # noqa: E402
from labswitch.drivers import hp1810g, routeros, sg300  # noqa: E402
from labswitch.fixtures import ReplayCli, ReplayRest, ReplaySnmp, ReplayWeb  # noqa: E402

FIX = os.path.join(HERE, "fixtures")


def devices():
    core = routeros.RouterOS(rest=ReplayRest(os.path.join(FIX, "routeros")))
    desk = hp1810g.HP1810G(web=hp1810g.HPWeb("http://192.0.2.28", opener=ReplayWeb(os.path.join(FIX, "hp1810g"))),
                           snmp=ReplaySnmp(os.path.join(FIX, "hp1810g")))
    sg = sg300.SG300(cli=ReplayCli(os.path.join(FIX, "sg300")))
    return [device_input("core", core, name="sw-core", macs_self=["02:00:00:00:00:10"], ip="192.0.2.10"),
            device_input("desk", desk, name="sw-desk", macs_self=["02:00:00:00:03:01"], ip="192.0.2.28"),
            device_input("sg", sg, node="switch-a", name="switch-a", macs_self=["00:00:5e:00:53:01"], ip="192.0.2.30")]


TOPO = {"nodes": [{"id": n, "label": n} for n in ("gw", "core", "ap-1", "desk", "host-a", "host-b", "desk-pc", "nas-1", "tv")],
        "links": [{"from": "gw", "to": "core", "kind": "flow", "label": "port 3 · ether1"},
                  {"from": "core", "to": "ap-1", "kind": "flow", "label": "ether3"},
                  {"from": "core", "to": "desk", "kind": "flow", "label": "ether4 · port 1"},
                  {"from": "core", "to": "host-a", "kind": "flow", "label": "ether6"},
                  {"from": "desk", "to": "host-b", "kind": "flow", "label": "port 3"},
                  {"from": "desk", "to": "desk-pc", "kind": "flow", "label": "port 2"},
                  {"from": "desk", "to": "nas-1", "kind": "flow", "label": "port 4"},
                  {"from": "ap-1", "to": "tv", "kind": "dashed"}]}
CLIENTS = [{"mac": "02:00:00:00:d0:01", "hostname": "desk-pc.lan", "ip": "192.0.2.71", "wired": True},
           {"mac": "02:00:00:00:b0:01", "hostname": "host-b", "ip": "192.0.2.72", "wired": True},
           {"mac": "02:00:00:00:c1:01", "hostname": "phone", "ap": "02:00:00:00:02:01"},
           {"mac": "02:00:00:00:c1:02", "hostname": "tv", "ap": "ap-1"}]


class Overlay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.devs = devices()
        cls.topo = copy.deepcopy(TOPO)
        cls.o = build_overlay(cls.devs, cls.topo, clients=CLIENTS, hosts={"gw-1": "gw"})
        cls.e = {(e["from"], e["to"]): e for e in cls.o["edges"]}

    def edge(self, a, b):
        return self.e.get((a, b)) or self.e.get((b, a))

    def test_confirmed_switch_links_from_both_ends(self):
        e = self.edge("core", "desk")
        self.assertEqual((e["status"], e["from_ports"], e["to_ports"]), ("confirmed", ["ether4"], ["1"]))
        self.assertEqual(sorted((v["via"], v["device"]) for v in e["evidence"] if v["via"] == "lldp"),
                         [("lldp", "core"), ("lldp", "desk")])
        self.assertEqual(e["label"], "ether4 · 1")
        e = self.edge("gw", "core")                                 # LLDP name gw-1 → map node gw by the hint
        self.assertEqual((e["status"], e["from"], e["from_ports"]), ("confirmed", "core", ["ether1"]))
        self.assertEqual(self.edge("core", "ap-1")["status"], "confirmed")
        self.assertEqual(self.edge("desk", "nas-1")["status"], "confirmed")   # LLDP + MAC table agree
        self.assertEqual(self.edge("desk", "desk-pc")["status"], "confirmed")  # MAC table + UniFi name

    def test_new(self):
        e = self.edge("core", "switch-a")
        self.assertEqual((e["status"], e["from_ports"], e["to_ports"]), ("new", ["ether7"], ["gi1"]))
        e = self.edge("switch-a", "host:ap-office")
        self.assertEqual((e["status"], e["from_ports"]), ("new", ["gi2"]))
        nodes = {n["id"]: n for n in self.o["nodes"]}
        self.assertEqual((nodes["host:ap-office"]["kind"], nodes["host:ap-office"]["ip"]), ("ap", "192.0.2.22"))
        self.assertEqual(nodes["host:rtr-lab"]["kind"], "switch")    # MNDP: network gear
        self.assertNotIn("core", nodes)                               # map and managed nodes are not repeated

    def test_port_conflict(self):
        e = self.edge("core", "host-a")
        self.assertEqual(e["status"], "conflict")
        self.assertEqual(e["conflict"]["why"], "the map says core ether6; seen on ether2")

    def test_placement_conflict(self):
        e = self.edge("core", "host-b")                              # map: desk port 3; MAC table: core ether5 (2 MACs)
        self.assertEqual((e["status"], e["from_ports"]), ("conflict", ["ether5"]))
        self.assertIn("the map puts host-b on desk", e["conflict"]["why"])
        self.assertEqual(e["conflict"]["links"], [TOPO["links"][4]])

    def test_uplinks_and_crowded_ports(self):
        roles = {(p["device"], p["port"]): p["role"] for p in self.o["ports"]}
        for k in (("core", "ether1"), ("core", "ether3"), ("core", "ether4"), ("core", "ether7"), ("desk", "1"), ("sg", "gi1")):
            self.assertEqual(roles[k], "uplink", k)
        self.assertEqual(roles[("core", "ether8")], "crowded")
        self.assertNotIn(("core", "ether2"), roles)                  # host-a's LLDP says station: an edge port
        ends = {x for e in self.o["edges"] for x in (e["from"], e["to"])}
        self.assertFalse([n for n in ends if n.startswith("mac:02:00:00:00:e0:")])     # nothing behind the dumb switch
        # hosts behind desk are seen on core ether4 too: they go to desk's ports, never to the uplink
        for e in self.o["edges"]:
            for ev in e["evidence"]:
                if ev["via"] == "mac-table" and ev["device"] == "core":
                    self.assertIn(ev["port"], ("ether2", "ether5", "ether4", "ether7"), ev)
        self.assertEqual(self.edge("desk", "mac:02:00:00:00:d0:02")["from_ports"], ["3"])

    def test_unifi_clients(self):
        e = self.edge("ap-1", "host:phone")                         # AP by MAC (LLDP name ap-1 → map node)
        self.assertEqual((e["status"], e["kind"]), ("new", "wireless"))
        self.assertEqual(self.edge("ap-1", "tv")["status"], "confirmed")
        o = build_overlay(self.devs, TOPO, clients=CLIENTS, wireless=False)
        self.assertFalse([e for e in o["edges"] if e["kind"] == "wireless"])
        wired = [{"mac": "02:00:00:00:99:01", "hostname": "printer", "switch": "sw-desk", "port": "7"}]
        o = build_overlay(self.devs, TOPO, clients=wired)
        e = next(e for e in o["edges"] if e["to"] == "host:printer")
        self.assertEqual((e["from"], e["from_ports"], e["evidence"][0]["via"]), ("desk", ["7"], "unifi"))

    def test_summary_and_map_untouched(self):
        s = self.o["summary"]
        self.assertEqual(s["edges"], len(self.o["edges"]))
        self.assertEqual(s["confirmed"] + s["new"] + s["conflict"], s["edges"])
        self.assertEqual((s["confirmed"], s["conflict"]), (6, 2))   # core-desk, gw-core, core-ap-1, desk-nas-1, desk-desk-pc, ap-1-tv
        self.assertEqual(self.topo, TOPO)
        json.dumps(self.o)                                           # JSON-ready

    def test_switch_link_from_mac_tables_alone(self):
        a = {"id": "a", "macs_self": ["02:00:00:00:00:0a"], "neighbors": None,
             "macs": [{"mac": "02:00:00:00:00:0b", "port": "5", "vlan": 1}, {"mac": "02:00:00:00:00:99", "port": "5", "vlan": 1},
                      {"mac": "02:00:00:00:00:98", "port": "2", "vlan": 1}]}
        b = {"id": "b", "macs_self": ["02:00:00:00:00:0b"], "neighbors": None,
             "macs": [{"mac": "02:00:00:00:00:0a", "port": "24", "vlan": 1}, {"mac": "02:00:00:00:00:99", "port": "3", "vlan": 1}]}
        o = build_overlay([a, b], {"nodes": [], "links": []})
        e = {(x["from"], x["to"]): x for x in o["edges"]}
        ab = e.get(("a", "b")) or e.get(("b", "a"))
        self.assertEqual(sorted(ab["from_ports"] + ab["to_ports"]), ["24", "5"])
        self.assertIn(("b", "mac:02:00:00:00:00:99"), e)             # the host is on b's port 3, not a's uplink
        self.assertIn(("a", "mac:02:00:00:00:00:98"), e)
        self.assertEqual({(p["device"], p["port"]) for p in o["ports"] if p["role"] == "uplink"}, {("a", "5"), ("b", "24")})

    def test_most_specific_port_wins(self):
        a = {"id": "a", "neighbors": [], "macs": [{"mac": "02:00:00:00:00:01", "port": "1"}, {"mac": "02:00:00:00:00:02", "port": "1"},
                                                  {"mac": "02:00:00:00:00:03", "port": "1"}]}
        b = {"id": "b", "neighbors": [], "macs": [{"mac": "02:00:00:00:00:01", "port": "9"}]}
        o = build_overlay([a, b], None, max_edge_macs=3)
        host = [x for x in o["edges"] if x["to"] == "mac:02:00:00:00:00:01"]
        self.assertEqual([(x["from"], x["from_ports"]) for x in host], [("b", ["9"])])
        self.assertEqual(build_overlay([a], None, max_edge_macs=2)["ports"][0]["role"], "crowded")

    def test_real_map_reads(self):
        path = os.path.join(ROOT, "deploy", "topology.json")
        with open(path, encoding="utf-8") as f:
            topo = json.load(f)
        before = json.dumps(topo, sort_keys=True)
        o = build_overlay([], topo)
        self.assertEqual(o["summary"], {"confirmed": 0, "new": 0, "conflict": 0, "edges": 0, "nodes": 0})
        self.assertEqual(json.dumps(topo, sort_keys=True), before)
        some = topo["links"][0]
        dev = {"id": some["from"], "neighbors": [{"local_port": "p1", "sys_name": some["to"], "caps": ["router"], "proto": "lldp"}],
               "macs": []}
        self.assertEqual(build_overlay([dev], topo)["edges"][0]["status"], "confirmed")

    def test_helpers(self):
        self.assertEqual(short("PVE1.lan"), "pve1")
        self.assertEqual(short("192.0.2.5"), "192.0.2.5")
        self.assertEqual(label_ports("port 3 · ether24", ["ether1", "ether2"]), {"ether24"})
        self.assertEqual(label_ports("eth0 · port 1", ["2", "3"]), {"1"})
        self.assertEqual(label_ports("port 4", ["ether1"]), set())
        self.assertEqual(label_ports("gi7 uplink", ["gi1"]), {"gi7"})
        self.assertEqual(label_ports("wds", ["1"]), set())
        self.assertEqual(label_ports("sfp-sfpplus2", ["sfp-sfpplus1", "ether1"]), {"sfp-sfpplus2"})


if __name__ == "__main__":
    unittest.main()

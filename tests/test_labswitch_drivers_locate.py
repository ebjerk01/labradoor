""""Where is X" (sdk/python/labswitch/locate.py) over the drivers' MAC tables on their fixtures, UniFi clients, an ARP
list and the MAC-table history ring buffer."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "sdk", "python"))
from labswitch.drivers import hp1810g, routeros  # noqa: E402
from labswitch.fixtures import ReplayRest, ReplaySnmp  # noqa: E402
from labswitch.locate import MacHistory, classify, locate, macs_for  # noqa: E402

FIX = os.path.join(HERE, "fixtures")
CORE = routeros.RouterOS(rest=ReplayRest(os.path.join(FIX, "routeros"))).macs()
DESK = hp1810g.HP1810G(snmp=ReplaySnmp(os.path.join(FIX, "hp1810g"))).macs()
TABLES = {"core": {"at": 1000.0, "macs": CORE}, "desk": {"at": 1001.0, "macs": DESK}}
CLIENTS = [{"mac": "02:00:00:00:D0:04", "hostname": "nas-1.lan", "ip": "192.0.2.60", "switch": "sw-desk", "port": "4",
            "last_seen": 999.0},
           {"mac": "02:00:00:00:c1:01", "hostname": "phone", "ap": "ap-1", "last_seen": 998.0}]
ARP = [{"mac": "02:00:00:00:b0:01", "ip": "192.0.2.72"}, {"mac": "02:00:00:00:d0:01", "ip": "192.0.2.71", "hostname": "desk-pc"}]


class Locate(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(classify("02-00-00-00-D0-04"), ("mac", "02:00:00:00:d0:04"))
        self.assertEqual(classify("192.0.2.60"), ("ip", "192.0.2.60"))
        self.assertEqual(classify("2001:db8::1"), ("ip", "2001:db8::1"))
        self.assertEqual(classify("NAS-1"), ("name", "nas-1"))
        self.assertEqual(classify("  "), (None, None))

    def test_by_mac_edge_port_first(self):
        r = locate("0200.0000.d004", TABLES, now=2000.0)
        self.assertEqual([(x["device"], x["port"], x["edge"], x["via"]) for x in r],
                         [("desk", "4", True, "mac-table"), ("core", "ether4", False, "mac-table")])   # core ether4: 5 MACs
        self.assertEqual((r[0]["vlan"], r[0]["last_seen"], r[0]["macs_on_port"]), (10, 1001.0, 1))

    def test_uplinks_from_discovery(self):
        r = locate("02:00:00:00:b0:01", TABLES, uplinks={"desk": {"1"}, "core": {"ether1", "ether3", "ether4", "ether7"}})
        self.assertEqual([(x["device"], x["port"], x["edge"]) for x in r], [("core", "ether5", True), ("desk", "1", False)])

    def test_by_ip_and_name(self):
        r = locate("192.0.2.72", TABLES, arp=ARP)
        self.assertEqual((r[0]["device"], r[0]["port"], r[0]["ip"]), ("core", "ether5", "192.0.2.72"))
        r = locate("nas-1", TABLES, clients=CLIENTS)
        self.assertEqual([(x["device"], x["port"], x["via"]) for x in r],
                         [("desk", "4", "mac-table"), ("sw-desk", "4", "unifi"), ("core", "ether4", "mac-table")])
        self.assertEqual(r[0]["hostname"], "nas-1.lan")
        r = locate("desk-pc.lan", TABLES, arp=ARP)
        self.assertEqual((r[0]["device"], r[0]["port"]), ("desk", "2"))
        r = locate("phone", TABLES, clients=CLIENTS)
        self.assertEqual([(x["device"], x["via"]) for x in r][0], ("ap-1", "unifi"))
        self.assertEqual(locate("nobody", TABLES, clients=CLIENTS, arp=ARP), [])
        self.assertEqual(macs_for("192.0.2.71", arp=ARP), {"02:00:00:00:d0:01": {"ip": "192.0.2.71", "hostname": "desk-pc"}})

    def test_history(self):
        h = MacHistory(per_device=3)
        h.add("desk", [{"mac": "02:00:00:00:77:01", "port": "3", "vlan": 10}], at=10)
        h.add("desk", [{"mac": "02:00:00:00:77:01", "port": "3", "vlan": 10}], at=20)
        h.add("core", [{"mac": "02:00:00:00:77:01", "port": "ether5", "vlan": 10}], at=30)
        h.add("desk", [], at=40)
        self.assertEqual(h.where("02-00-00-00-77-01"), [
            {"device": "core", "port": "ether5", "vlan": 10, "first_seen": 30, "last_seen": 30},
            {"device": "desk", "port": "3", "vlan": 10, "first_seen": 10, "last_seen": 20}])
        self.assertEqual([(m["at"], m["device"], m["port"]) for m in h.moves("02:00:00:00:77:01")], [(10, "desk", "3"), (30, "core", "ether5")])
        h.add("desk", [], at=50)
        h.add("desk", [], at=60)                                     # the ring buffer drops desk's samples at 10 and 20
        self.assertEqual([w["device"] for w in h.where("02:00:00:00:77:01")], ["core"])
        self.assertEqual(len(h), 4)
        # gone from the live tables: the history answers
        r = locate("02:00:00:00:77:01", TABLES, history=h)
        self.assertEqual([(x["device"], x["port"], x["via"], x["last_seen"]) for x in r], [("core", "ether5", "history", 30)])
        # still in the live tables: no history rows
        h.add("desk", DESK, at=70)
        self.assertEqual({x["via"] for x in locate("02:00:00:00:d0:04", TABLES, history=h)}, {"mac-table"})

    def test_plain_lists(self):
        r = locate("02:00:00:00:a0:01", {"core": CORE}, now=5.0)
        self.assertEqual((r[0]["device"], r[0]["port"], r[0]["last_seen"]), ("core", "ether2", 5.0))


if __name__ == "__main__":
    unittest.main()

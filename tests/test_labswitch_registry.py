"""The driver registry and the read-only detect probes (sdk/python/labswitch/registry.py, probe.py). Offline: the
probes run against local fake servers; the drivers are only constructed."""
import os
import socket
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "sdk", "python"))
from labswitch import probe, registry  # noqa: E402


class Page(BaseHTTPRequestHandler):
    server_version, sys_version = "MikroTik-test", ""

    def log_message(self, *a):
        pass

    def do_GET(self):
        body = b"<html><head><title>\n RouterOS router configuration page </title></head></html>"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Registry(unittest.TestCase):
    def test_addresses(self):
        for good, out in (("sw1.lan", "sw1.lan"), ("SW1.Example.", "sw1.example"), ("192.0.2.4", "192.0.2.4"),
                          ("[2001:db8::1]", "2001:db8::1")):
            self.assertEqual(registry.check_address(good), out)
        for bad in ("http://sw", "sw:80", "sw/x", "a b", "", "1.2.3", "u@sw", "-sw", None):
            with self.assertRaises(ValueError, msg=bad):
                registry.check_address(bad)

    def test_every_entry_is_complete_and_lazy(self):
        keys = {"label", "vendor", "module", "cls", "kwargs", "fields", "poll_s", "metrics_s", "single_session"}
        for name, e in registry.DRIVERS.items():
            self.assertEqual(set(e), keys, name)
            self.assertTrue(e["module"].startswith("labswitch.drivers."), name)
            self.assertEqual(registry.driver_class(name).name, name)   # the class says the same name

    def test_hints_come_from_the_driver_class(self):
        for name in registry.names():
            cls = registry.driver_class(name)
            h = registry.hints(name)
            for k in registry.HINT_KEYS:
                self.assertEqual(h.get(k, []), list(cls.detect.get(k, [])), (name, k))   # one source of truth
            self.assertTrue(h["sys_object_id"], name)
        pub = {d["name"]: d for d in registry.public()}
        self.assertEqual(pub["routeros"]["detect"]["ssh_banner"], list(registry.driver_class("routeros").detect["ssh_banner"]))
        self.assertNotIn("rest", pub["routeros"]["detect"])                        # a note for people, not a hint

    def test_kwargs_match_the_real_constructors(self):
        import inspect
        recs = {"routeros": {"address": "crs.example", "username": "u", "password": "p", "community": "c"},
                "hp1810g": {"address": "hp.example", "password": "p", "community": "c0mm"},
                "sg300": {"address": "sg.example", "username": "u", "ssh_key": "K", "known_hosts": "kh", "community": "c"}}
        for name, v in recs.items():
            params = inspect.signature(registry.driver_class(name).__init__).parameters
            kw = registry.DRIVERS[name]["kwargs"](v, lambda n, t: f"/run/x/{n}")
            self.assertEqual(set(kw) - set(params), set(), name)       # nothing silently dropped
        hp = registry.build("hp1810g", recs["hp1810g"])
        self.assertIsNotNone(hp.snmp)                                   # the community reaches the driver: SNMP reads
        self.assertEqual((hp.snmp.host, hp.snmp.community), ("hp.example", "c0mm"))
        self.assertIsNone(registry.build("hp1810g", {"address": "hp.example"}).snmp)

    def test_match_scores(self):
        ev = {"snmp": {"sysObjectID": "1.3.6.1.4.1.11.2.3.7.11.75", "sysDescr": "ProCurve J9029A Switch 1800-8G, PA.03.04"}}
        top = registry.match(ev)[0]
        self.assertEqual((top["driver"], top["score"]), ("hp1810g", 8))
        self.assertEqual(registry.match({}), [])
        # an OID prefix matches only at a dot: .14988 is MikroTik, .149880 is not
        self.assertEqual(registry.match({"snmp": {"sysObjectID": "1.3.6.1.4.1.149880.1"}}), [])
        # the page text (the probe's), not only the title: the HP login page has no telling title
        ev = {"http": [{"url": "http://x/", "title": "", "text": "<script>implementLoginFrames(1)</script>"}]}
        self.assertEqual(registry.match(ev)[0]["driver"], "hp1810g")
        ev = {"lldp_sys_desc": "MikroTik RouterOS 7.19.6 (stable) CRS328-24P-4S+"}
        self.assertEqual(registry.match(ev)[0]["driver"], "routeros")
        # hints_of stands in for the driver classes
        got = registry.match({"ssh": {"banner": "SSH-2.0-Foo"}}, hints_of=lambda n: {"ssh_banner": [r"Foo"]} if n == "sg300" else {})
        self.assertEqual([(g["driver"], g["score"]) for g in got], [("sg300", 2)])


class Probes(unittest.TestCase):
    def test_snmp_request_and_response_round_trip(self):
        req = probe.snmp_request("public", 1234, [probe.SYS_DESCR, probe.SYS_OID])
        self.assertEqual(req[0], 0x30)
        # an answer as an agent would send it: the request with GetResponse and values filled in
        vb = (probe._tlv(0x30, probe._oid(probe.SYS_DESCR) + probe._tlv(0x04, b"RouterOS CRS328"))
              + probe._tlv(0x30, probe._oid(probe.SYS_OID) + probe._oid("1.3.6.1.4.1.14988.1")))
        pdu = probe._tlv(0xA2, probe._int(1234) + probe._int(0) + probe._int(0) + probe._tlv(0x30, vb))
        ans = probe._tlv(0x30, probe._int(1) + probe._tlv(0x04, b"public") + pdu)
        rid, vals = probe.snmp_response(ans)
        self.assertEqual((rid, vals[probe.SYS_DESCR], vals[probe.SYS_OID]), (1234, "RouterOS CRS328", "1.3.6.1.4.1.14988.1"))
        with self.assertRaises(probe.ProbeError):
            probe.snmp_response(ans[:-3])

    def test_http_title_and_ssh_banner(self):
        srv = HTTPServer(("127.0.0.1", 0), Page)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            got = probe.http_peek("127.0.0.1", False, port=srv.server_address[1])
        finally:
            srv.shutdown()
        self.assertEqual((got["title"], got["server"], got["status"]), ("RouterOS router configuration page", "MikroTik-test", 200))
        self.assertIn("<title>", got["text"])
        self.assertEqual(registry.match({"http": [got]})[0]["driver"], "routeros")   # the driver's own regex on the page
        ls = socket.socket()
        ls.bind(("127.0.0.1", 0))
        ls.listen(1)

        def serve():
            conn, _ = ls.accept()
            conn.sendall(b"SSH-2.0-ROSSSH\r\n")
            conn.close()
        threading.Thread(target=serve, daemon=True).start()
        self.assertEqual(probe.ssh_banner("127.0.0.1", ls.getsockname()[1])["banner"], "SSH-2.0-ROSSSH")
        ls.close()
        with self.assertRaises(probe.ProbeError):
            probe.ssh_banner("127.0.0.1", 1, timeout=0.5)   # nothing listens there

    def test_detect_never_probes_this_host(self):
        for a in ("127.0.0.1", "localhost", "169.254.1.1", "224.0.0.1", "0.0.0.0"):
            with self.assertRaises(probe.ProbeError, msg=a):
                probe.detect(a)

    def test_detect_runs_every_probe_and_keeps_errors(self):
        def boom(ip):
            raise probe.ProbeError("no answer")
        ev = probe.detect("192.0.2.9", "c", probes={"snmp": lambda ip: {probe.SYS_OID: "1.3.6.1.4.1.14988.1"},
                                                    "http": lambda ip: {"url": "http://x/", "title": "t"},
                                                    "https": boom, "ssh": boom})
        self.assertEqual(ev["snmp"]["sysObjectID"], "1.3.6.1.4.1.14988.1")
        self.assertEqual(len(ev["http"]), 1)
        self.assertEqual(ev["errors"], {"https": "no answer", "ssh": "no answer"})


if __name__ == "__main__":
    unittest.main()

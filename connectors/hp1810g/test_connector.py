"""Tests for the hp1810g connector against a fake SNMP agent (UDP) and a fake 1810G web UI.
Run: python3 -m unittest discover -s connectors/hp1810g"""
import gzip
import json
import os
import socket
import sys
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "sdk", "python"))
import labauth  # noqa: E402

COMMUNITY = "s3cret-community"
PASSWORD = "web-pass"
IF, IFX, SYS = "1.3.6.1.2.1.2.2.1", "1.3.6.1.2.1.31.1.1.1", "1.3.6.1.2.1.1"


def mib():
    """oid → (tag, raw value). 4 ports + the management interface, like an 1810G-8 cut short."""
    m = {f"{SYS}.1.0": (0x04, b"PROCURVE J9029A - PA.03.01"), f"{SYS}.3.0": (0x43, 360000), f"{SYS}.4.0": (0x04, b""),
         f"{SYS}.5.0": (0x04, b"sw-test"), f"{SYS}.6.0": (0x04, b"desk"), f"{IF}.2.1": (0x04, b"IP Interface")}
    for n in range(1, 5):
        i = 100 + n
        m.update({f"{IF}.2.{i}": (0x04, f"Port #{n}".encode()), f"{IF}.7.{i}": (0x02, 1), f"{IF}.8.{i}": (0x02, 1 if n in (1, 2) else 2),
                  f"{IF}.9.{i}": (0x43, 300000 if n == 2 else 0), f"{IF}.11.{i}": (0x41, 10 * n), f"{IF}.12.{i}": (0x41, n),
                  f"{IF}.13.{i}": (0x41, 0), f"{IF}.14.{i}": (0x41, 7 if n == 1 else 0), f"{IF}.17.{i}": (0x41, 20 * n),
                  f"{IF}.18.{i}": (0x41, 2 * n), f"{IF}.19.{i}": (0x41, 0), f"{IF}.20.{i}": (0x41, 0),
                  f"{IFX}.6.{i}": (0x46, 1000 * n), f"{IFX}.10.{i}": (0x46, 2000 * n), f"1.3.6.1.2.1.17.1.4.1.2.{n}": (0x02, i)})
    fdb = {"0.35.71.0.0.1": 0, "1.128.194.0.0.1": 1, "2.0.0.0.0.10": 1, "2.0.0.0.0.11": 1, "2.0.0.0.0.20": 2, "2.0.0.0.0.40": 4}
    for mac, port in fdb.items():
        m[f"1.3.6.1.2.1.17.4.3.1.2.{mac}"] = (0x02, port)
    return m


def _key(oid):
    return tuple(int(x) for x in oid.split("."))


class Agent:
    """A fake SNMP v2c agent: GET + GETBULK (at most 10 per answer, like the real one), drops a wrong community."""

    def __init__(self, c):
        self.c, self.mib, self.requests = c, mib(), 0
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self.run, daemon=True).start()

    def enc(self, tag, v):
        c = self.c
        if tag == 0x04:
            return c._tlv(0x04, v)
        if tag == 0x02:
            return c._int(v)
        return c._tlv(tag, v.to_bytes(max(1, (v.bit_length() + 7) // 8), "big"))

    def run(self):
        c = self.c
        while True:
            data, addr = self.sock.recvfrom(65535)
            self.requests += 1
            _, msg, _ = c._read(data, 0)
            _, _ver, i = c._read(msg, 0)
            _, comm, i = c._read(msg, i)
            tag, pdu, _ = c._read(msg, i)
            if bytes(comm).decode() != COMMUNITY:
                continue
            _, rid, j = c._read(pdu, 0)
            _, nrep, j = c._read(pdu, j)
            _, mrep, j = c._read(pdu, j)
            _, vbl, _ = c._read(pdu, j)
            oids, k = [], 0
            while k < len(vbl):
                _, vb, k = c._read(vbl, k)
                _, o, _ = c._read(vb, 0)
                oids.append(c._oid_str(o))
            out = []
            if tag == 0xA0:
                for o in oids:
                    out.append(c._tlv(0x30, c._oid(o) + (self.enc(*self.mib[o]) if o in self.mib else b"\x80\x00")))
            else:
                order = sorted(self.mib, key=_key)
                cur = oids[0]
                for _ in range(min(10, int.from_bytes(mrep, "big"))):
                    nxt = next((o for o in order if _key(o) > _key(cur)), None)
                    if nxt is None:
                        out.append(c._tlv(0x30, c._oid(cur) + b"\x82\x00"))
                        break
                    out.append(c._tlv(0x30, c._oid(nxt) + self.enc(*self.mib[nxt])))
                    cur = nxt
            body = c._tlv(0xA2, c._tlv(0x02, bytes(rid)) + c._int(0) + c._int(0) + c._tlv(0x30, b"".join(out)))
            self.sock.sendto(c._tlv(0x30, c._int(1) + c._tlv(0x04, comm) + body), addr)


STATUS_PAGE = """<html><head><title>System Information</title><script>
var vlanList = new Array("1","20")
var vlanPorts = new Array("1-4"              ,"3,4")
var linkStatus = new Array ("   Up    ","   Up    ","  Down   ","  Down   ")
var duplexStatus = new Array ("1000FDX","100HDX","Auto","Auto")
var fcStatus = new Array ("Disabled","Enabled","Disabled","Disabled")
var autoNeg = new Array (" Enabled"," Enabled"," Enabled"," Disabled")
var frameType = new Array ("All","All","All","Tagged")
var pvid = new Array ("1","1","20","1")
var trunkNames = new Array (""  )
var trunkMembers = new Array (""  )
var lacpViews = new Array ("no","no","no","no")
var lacpMembers = new Array ("1","2","3","4")
</script></head><body><table>
<tr><td class="mainhead" colspan="2">System Identity</td></tr>
<tr>
<td class="head">System Name</td>
<td class="data">sw-test</td>
</tr>
<tr>
<td class="head">Hardware Version</td>
<td class="data">R01</td>
</tr>
<tr>
<td class="head">Software Version</td>
<td class="data">PA.03.01</td>
</tr>
<tr><td class="head">Serial Number</td><td class="data">XX000TEST1</td></tr>
<tr><td class="head">IP Address</td><td class="data">192.0.2.28</td></tr>
<tr><td class="head">MAC Address</td><td class="data">00-23-47-00-00-01</td></tr>
</table></body></html>"""
LOGIN_FRAMES = '<html><head><script>checkFrame(); implementLoginFrames("login.html");</script></head></html>'
LOGIN_PAGE = '<html><head><title>Login</title><script>var showFailedLogin = "%s";</script></head><body>Incorrect Password Entered.</body></html>'
FRAMESET = '<html><frameset cols="180,*"><frame src="menu.html"></frameset></html>'
DUPLICATE = "<html><head><title>Duplicate Administrator</title></head><body>managed by another IP Address</body></html>"


class Switch:
    session = None        # "us" (the connector) or "other" (someone else) or None
    log = []


class FakeWeb(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, html):
        body = gzip.compress(html.encode("latin-1"))
        self.send_response(200)
        self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Type", "text/html; charset=iso-8859-1")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        Switch.log.append(("GET", self.path))
        if self.path == "/status/status_ov.html":
            return self._send(STATUS_PAGE if Switch.session == "us" else DUPLICATE if Switch.session == "other" else LOGIN_FRAMES)
        self._send(LOGIN_FRAMES)

    def do_POST(self):
        form = urllib.parse.parse_qs(self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode(), keep_blank_values=True)
        Switch.log.append(("POST", self.path))
        if self.path == "/login.html":
            if form.get("password") == [PASSWORD]:
                Switch.session = "us"  # like the real one: a login takes the session over
                return self._send(FRAMESET)
            return self._send(LOGIN_PAGE % "true")
        if self.path == "/logout.html":
            if Switch.session == "us":
                Switch.session = None
            return self._send(LOGIN_FRAMES)
        self._send(LOGIN_FRAMES)


class ConnectorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = os.urandom(32)
        keyfile = os.path.join(os.environ.get("TMPDIR", "/tmp"), f"hp1810g-test-{os.getpid()}.key")
        with open(keyfile, "w", encoding="ascii") as f:
            f.write(cls.key.hex())
        os.environ.update(LAB_KEY_FILE=keyfile, CONNECTOR_ID="hp1810g")
        sys.path.insert(0, HERE)
        import connector  # noqa: E402
        cls.c = connector
        os.unlink(keyfile)
        cls.agent = Agent(connector)
        cls.web = ThreadingHTTPServer(("127.0.0.1", 0), FakeWeb)
        threading.Thread(target=cls.web.serve_forever, daemon=True).start()
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), connector.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.values = {"url": f"http://127.0.0.1:{cls.web.server_port}", "password": PASSWORD, "community": COMMUNITY,
                      "web_ui": True, "web_interval": 300}

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.web.shutdown()

    def setUp(self):
        Switch.session, Switch.log = None, []
        self.c.SNMP.port = self.agent.port
        self.c.SNMP.timeout = 0.5
        self.c.CONF.set({"id": "hp1810g", "ready": True, "values": dict(self.values), "uses": {}})
        self.c.SNMP.port = self.agent.port  # configure() keeps the port; set again for clarity

    def req(self, method, path, body=None, role="owner"):
        h = {labauth.HEADER: labauth.sign(self.key, {"u": "tester", "r": role, "g": [], "m": "hp1810g"}), "Content-Type": "application/json"}
        data = json.dumps(body).encode() if body is not None else (b"" if method != "GET" else None)
        r = urllib.request.Request(f"http://127.0.0.1:{self.srv.server_port}{path}", data=data, headers=h, method=method)
        try:
            with urllib.request.urlopen(r) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    # --- SNMP ---
    def test_ber_round_trip(self):
        c = self.c
        for oid in ("1.3.6.1.2.1.1.3.0", "1.3.6.1.2.1.17.4.3.1.2.244.23.184.65.26.215", "1.3.6.1.4.1.11.2.3.7.11.66"):
            _, v, _ = c._read(c._oid(oid), 0)
            self.assertEqual(c._oid_str(v), oid)
        long = c._tlv(0x04, b"x" * 300)
        tag, v, end = c._read(long, 0)
        self.assertEqual((tag, len(v), end), (0x04, 300, len(long)))
        with self.assertRaises(c.SnmpError):
            c._read(long[:50], 0)

    def test_snmp_read_ports_counters_and_macs(self):
        d, slow = self.c.snmp_read(self.c.SNMP)
        s = d["system"]
        self.assertEqual((s["part"], s["model"], s["firmware"], s["name"], s["uptime"]), ("J9029A", "1800-8G", "PA.03.01", "sw-test", 3600))
        self.assertEqual([p["port"] for p in d["ports"]], [1, 2, 3, 4])
        p1, p2, p3 = d["ports"][:3]
        self.assertEqual((p1["up"], p1["rxBytes"], p1["txBytes"], p1["rxErr"], p1["rxPkts"], p1["txPkts"]), (True, 1000, 2000, 7, 11, 22))
        self.assertEqual(p2["changedAgo"], 600)
        self.assertFalse(p3["up"])
        # the switch's own MAC (port 0) and the group address are left out
        self.assertEqual(d["macs"], [{"mac": "02:00:00:00:00:0a", "port": 1}, {"mac": "02:00:00:00:00:0b", "port": 1},
                                     {"mac": "02:00:00:00:00:14", "port": 2}, {"mac": "02:00:00:00:00:28", "port": 4}])
        self.assertEqual([p["macs"] for p in d["ports"]], [2, 1, 0, 1])
        # a fast poll reads only the live columns and keeps the slow ones
        n = self.agent.requests
        self.agent.mib[f"{IFX}.6.101"] = (0x46, 5000)
        self.agent.mib[f"{IF}.11.101"] = (0x41, 999)
        d2, _ = self.c.snmp_read(self.c.SNMP, slow)
        self.assertEqual((d2["ports"][0]["rxBytes"], d2["ports"][0]["rxPkts"]), (5000, 11))
        self.assertLessEqual(self.agent.requests - n, 2)
        self.agent.mib = mib()

    def test_wrong_community_is_an_error(self):
        bad = self.c.Snmp("127.0.0.1", "nope", port=self.agent.port, timeout=0.2, retries=0)
        with self.assertRaises(self.c.SnmpError):
            bad.get([f"{SYS}.3.0"])

    # --- web UI ---
    def test_parse_status(self):
        w = self.c.parse_status(STATUS_PAGE)
        self.assertEqual(w["system"]["Serial Number"], "XX000TEST1")
        self.assertEqual(w["vlans"], [{"id": 1, "ports": [1, 2, 3, 4]}, {"id": 20, "ports": [3, 4]}])
        self.assertEqual(w["ports"][1], {"link": True, "speedDuplex": "1000FDX", "speed": 1000, "duplex": "full", "flowControl": False,
                                         "autoneg": True, "frameType": "All", "pvid": 1, "vlans": [1]})
        self.assertEqual((w["ports"][2]["speed"], w["ports"][2]["duplex"], w["ports"][2]["flowControl"]), (100, "half", True))
        self.assertEqual((w["ports"][3]["speed"], w["ports"][3]["pvid"], w["ports"][3]["vlans"]), (0, 20, [1, 20]))
        self.assertEqual(w["trunks"], [])

    def test_web_read_logs_in_and_out(self):
        w = self.c.Web(self.values["url"], PASSWORD).read()
        self.assertEqual(w["system"]["Software Version"], "PA.03.01")
        self.assertIsNone(Switch.session, "logged out again")
        self.assertEqual([x for x in Switch.log if x[0] == "POST"], [("POST", "/login.html"), ("POST", "/logout.html")])

    def test_web_never_takes_over_another_admins_session(self):
        Switch.session = "other"
        with self.assertRaises(self.c.WebBusy):
            self.c.Web(self.values["url"], PASSWORD).read()
        self.assertEqual(Switch.session, "other")
        self.assertFalse([x for x in Switch.log if x[0] == "POST"], "no login, no logout, no duplicate.html")

    def test_web_wrong_password(self):
        with self.assertRaisesRegex(self.c.WebError, "refused"):
            self.c.Web(self.values["url"], "wrong").read()

    # --- HTTP ---
    def test_overview_merges_snmp_and_web_and_hides_secrets(self):
        code, d = self.req("GET", "/api/overview", role="admin")
        self.assertEqual(code, 200, d)
        self.assertEqual((d["system"]["serial"], d["system"]["hardware"], d["system"]["mac"]), ("XX000TEST1", "R01", "00:23:47:00:00:01"))
        p1, p2, p3 = d["ports"][:3]
        self.assertEqual((p1["speed"], p1["duplex"], p1["vlans"]), (1000, "full", [1]))
        self.assertEqual((p2["speed"], p2["duplex"]), (100, "half"))
        self.assertEqual((p3["up"], p3["speed"], p3["pvid"]), (False, 0, 20))
        self.assertTrue(d["web"]["ok"] and d["snmp"]["ok"])
        blob = json.dumps(d)
        self.assertNotIn(COMMUNITY, blob)
        self.assertNotIn(PASSWORD, blob)
        self.assertIsNone(Switch.session)

    def test_overview_when_web_busy_keeps_snmp(self):
        Switch.session = "other"
        code, d = self.req("GET", "/api/overview")
        self.assertEqual(code, 200, d)
        self.assertTrue(d["web"]["busy"])
        self.assertEqual(d["ports"][0]["speed"], 0)  # unknown without the web page
        self.assertTrue(d["ports"][0]["up"])
        self.assertEqual(Switch.session, "other")

    def test_web_off_never_touches_the_web_ui(self):
        self.c.CONF.set({"id": "hp1810g", "ready": True, "values": {**self.values, "web_ui": False}, "uses": {}})
        self.c.SNMP.port = self.agent.port
        code, d = self.req("GET", "/api/overview")
        self.assertEqual(code, 200, d)
        self.assertEqual(Switch.log, [])
        self.assertFalse(d["web"]["enabled"])

    def test_stale_data_is_answered_at_once_and_refreshed_in_background(self):
        self.req("GET", "/api/overview")
        self.c._snmp_cache["at"] = 0
        t = time.time()
        code, _ = self.req("GET", "/api/overview")
        self.assertEqual(code, 200)
        self.assertLess(time.time() - t, 0.4)
        for _ in range(50):
            if not self.c._snmp_cache["running"]:
                break
            time.sleep(0.05)
        self.assertGreater(self.c._snmp_cache["at"], t - 1)

    def test_signature_and_owner_only_validate(self):
        r = urllib.request.Request(f"http://127.0.0.1:{self.srv.server_port}/api/overview")
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(r)
        self.assertEqual(e.exception.code, 401)
        code, _ = self.req("POST", "/api/_validate", {"values": self.values}, role="admin")
        self.assertEqual(code, 403)

    def test_validate(self):
        self.c.SNMP.port = self.agent.port
        orig = self.c.Snmp.__init__
        agent_port = self.agent.port

        def init(s, host="", community="", port=161, timeout=2.0, retries=1):
            orig(s, host, community, agent_port, 0.3, 0)
        self.c.Snmp.__init__ = init
        try:
            code, d = self.req("POST", "/api/_validate", {"values": self.values})
            self.assertEqual(code, 200)
            self.assertTrue(d["ok"], d)
            self.assertIn("J9029A", d["detail"])
            self.assertIsNone(Switch.session)
            code, d = self.req("POST", "/api/_validate", {"values": {**self.values, "community": "nope"}})
            self.assertFalse(d["ok"])
            code, d = self.req("POST", "/api/_validate", {"values": {**self.values, "password": "bad"}})
            self.assertFalse(d["ok"])
            self.assertIn("refused", d["error"])
            Switch.session = "other"
            code, d = self.req("POST", "/api/_validate", {"values": self.values})
            self.assertTrue(d["ok"])
            self.assertIn("not tested", d["detail"])
        finally:
            self.c.Snmp.__init__ = orig

    def test_healthz(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.srv.server_port}/healthz") as r:
            self.assertEqual(json.loads(r.read())["ok"], True)


if __name__ == "__main__":
    unittest.main()

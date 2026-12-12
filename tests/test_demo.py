"""Demo mode (gateway/lab/demo.py, issue #24): the sample data is well formed and fictional, the demo gateway never
reaches a backend, and demo mode can't be switched on by accident.

Run:  python3 -m unittest tests.test_demo"""
import http.client
import ipaddress
import json
import os
import re
import sys
import tempfile
import threading
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="labdemotest-")
for k, v in {"LAB_DB": "lab.sqlite3", "LAB_MODULES": "modules", "LAB_KEYS": "keys", "LAB_STATIC": "dist",
             "LAB_TOPOLOGY": "topology.json", "LAB_BACKENDS": "backends.json", "LAB_MASTER_KEY": "master.key"}.items():
    os.environ.setdefault(k, os.path.join(TMP, v))   # only when no other test module set the environment first
os.environ.setdefault("LAB_COOKIE_SECURE", "0")
os.environ.setdefault("LAB_TRUST_PROXY", "0")
sys.path.insert(0, os.path.join(ROOT, "gateway"))

from lab import demo  # noqa: E402  (lab.config/server: imported in the tests, after every test module set its environment)

ALLOWED_NETS = [ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24", "2001:db8::/32")]
ALLOWED_DOMAINS = ("example.com", ".example", ".test", ".invalid", ".localhost", ".in-addr.arpa")
REAL_TLDS = r"(?:com|net|org|no|io|dev|app|de|se|dk|uk|eu|cloud|xyz|info|me|tv|co|us|lan|local|home|internal)"
IPV4 = re.compile(r"(?<![\w.])(\d{1,3}(?:\.\d{1,3}){3})(?![\w.])")
MAC = re.compile(r"(?<![0-9a-f:])((?:[0-9a-f]{2}:){5}[0-9a-f]{2})(?![0-9a-f:])", re.I)
HOST = re.compile(r"(?<![\w.@-])((?:[a-z0-9-]+\.)+" + REAL_TLDS + r")(?![\w-]|\.[\w-])", re.I)


def strings(v):
    if isinstance(v, dict):
        for k, x in v.items():
            yield str(k)
            yield from strings(x)
    elif isinstance(v, list):
        for x in v:
            yield from strings(x)
    elif isinstance(v, str):
        yield v


def not_fictional(text):
    """What in `text` looks like a real address, MAC or host name (→ list of strings)."""
    bad = []
    for ip in IPV4.findall(text):
        try:
            a = ipaddress.ip_address(ip)
        except ValueError:
            continue   # 1.2.3.400: a version number, not an address
        if not any(a in n for n in ALLOWED_NETS) and not text.endswith(".in-addr.arpa") and str(a) != "0.0.0.0":
            bad.append(ip)
    for mac in MAC.findall(text):
        if not mac.lower().startswith("00:00:5e:00:53:"):
            bad.append(mac)
    for h in HOST.findall(text):
        if not h.lower().endswith(ALLOWED_DOMAINS):
            bad.append(h)
    for tok in re.findall(r"(?<![\w:])[0-9a-f]{0,4}(?::[0-9a-f]{0,4}){2,7}(?![\w:])", text, re.I):
        try:
            a = ipaddress.ip_address(tok)
        except ValueError:
            continue
        if a.version == 6 and not any(a in n for n in ALLOWED_NETS) and not a.is_loopback and str(a) != "::":
            bad.append(tok)
    return bad


class SampleData(unittest.TestCase):
    def test_fixtures_load_and_belong_to_modules(self):
        d = demo.Demo()
        self.assertGreaterEqual(len(d.ids), 4)
        for mid in d.ids:
            self.assertTrue(os.path.isfile(os.path.join(ROOT, "modules", mid, "manifest.json")), mid)

    def test_every_answer_is_a_manifest_route(self):
        """Sample answers for paths no route allows would never be reached: a typo in the fixture."""
        from lab.registry import Registry
        reg = Registry(os.path.join(ROOT, "modules"))
        d = demo.Demo()
        reg.apply(overrides={m: fx.get("settings") or {} for m, fx in d.fixtures.items()},
                  config={m: fx.get("config") or {} for m, fx in d.fixtures.items()})
        for mid, fx in d.fixtures.items():
            m = reg.get(mid)
            for a in fx["answers"]:
                if a["method"] != "GET" and a["path"].endswith("/**"):
                    continue   # a catch-all for writes (their sample answer, e.g. {"ok": true})
                probe = re.sub(r"\*\*$", "x", a["path"]).replace("*", "x1")
                self.assertIsNotNone(Registry.find_route(m, a["method"], probe),
                                     f"{mid}: {a['method']} {a['path']} is not a route in its manifest")

    def test_sample_data_is_fictional(self):
        files = [os.path.join(ROOT, "demo", "topology.json")] + [
            os.path.join(demo.FIXTURES, f) for f in sorted(os.listdir(demo.FIXTURES)) if f.endswith(".json")]
        for path in files:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            bad = sorted({b for s in strings(data) for b in not_fictional(s)})
            self.assertEqual(bad, [], f"{os.path.basename(path)}: not obviously fictional: {bad[:10]}")

    def test_the_checker_catches_real_looking_data(self):
        self.assertEqual(not_fictional("10.99.0.7"), ["10.99.0.7"])
        self.assertEqual(not_fictional("lab.mydomain.no"), ["lab.mydomain.no"])
        self.assertEqual(not_fictional("02:11:22:33:44:55"), ["02:11:22:33:44:55"])
        self.assertEqual(not_fictional("fd00::1"), ["fd00::1"])
        self.assertEqual(not_fictional("git.example.com 192.0.2.26 00:00:5e:00:53:01 2001:db8::1 debian-13.0.0-amd64.iso"), [])

    def test_relative_times(self):
        out = demo._times({"a": "$now-60", "b": ["$nowms"], "c": "$iso+0", "d": "$date", "e": "$nowhere"}, 1000000)
        self.assertEqual(out, {"a": 999940, "b": [1000000000], "c": "1970-01-12T13:46:40Z", "d": "1970-01-12",
                               "e": "$nowhere"})

    def test_answers(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "x.json"), "w") as f:
                json.dump({"answers": [
                    {"method": "GET", "path": "/a/*/b", "query": {"k": 1}, "json": {"q": 1}},
                    {"method": "GET", "path": "/a/*/b", "json": {"q": 0}},
                    {"method": "GET", "path": "/log/**", "text": "line"},
                    {"method": "GET", "path": "/img/*", "base64": "iVBORw==", "type": "image/png"}]}, f)
            dm = demo.Demo(d)
        self.assertEqual(json.loads(dm.answer("x", "GET", "/a/9/b", "k=1")[2]), {"q": 1})
        self.assertEqual(json.loads(dm.answer("x", "GET", "/a/9/b", "k=2")[2]), {"q": 0})
        self.assertEqual(dm.answer("x", "GET", "/log/x/y")[1:], ("text/plain; charset=utf-8", b"line"))
        self.assertEqual(dm.answer("x", "GET", "/img/a.png")[1:], ("image/png", b"\x89PNG"))
        for bad in ({"base64": "iVBORw=="}, {"base64": "not base64!", "type": "image/png"},
                    {"base64": "iVBORw==", "type": "image/png", "json": {}}):
            with tempfile.TemporaryDirectory() as d:
                with open(os.path.join(d, "x.json"), "w") as f:
                    json.dump({"answers": [{"method": "GET", "path": "/i", **bad}]}, f)
                with self.assertRaises(ValueError, msg=bad):
                    demo.Demo(d)
        self.assertEqual(dm.answer("x", "GET", "/nope")[0], 404)
        self.assertEqual(dm.answer("x", "DELETE", "/anything")[:1], (200,))


class CantBeSwitchedOnByAccident(unittest.TestCase):
    def test_only_the_command_line_turns_it_on(self):
        from lab import config
        with open(os.path.join(ROOT, "gateway", "lab", "config.py")) as f:
            src = f.read()
        self.assertIn("\nDEMO = None\n", src + "\n")
        self.assertNotIn("LAB_DEMO", src)
        with open(os.path.join(ROOT, "deploy", "lab.service")) as f:
            unit = f.read()
        self.assertNotIn("--demo", unit)

    def test_refuses_a_real_installation(self):
        with tempfile.NamedTemporaryFile() as f:
            with self.assertRaises(demo.NotAllowed):
                demo.prepare(real_install=(f.name,), environ={})

    def test_refuses_the_service_user(self):
        with self.assertRaises(demo.NotAllowed):
            demo.prepare(real_install=(), environ={}, user="lab")

    def test_throwaway_paths_only(self):
        env = {"LAB_DB": "/var/lib/lab/lab.sqlite3", "LAB_MASTER_KEY": "/etc/lab/master.key",
               "LAB_OIDC_ISSUER": "https://sso.example.com", "LAB_SMTP_HOST": "mail.example.com", "LAB_HOST": "0.0.0.0"}
        tmp = demo.prepare(real_install=(), environ=env, user="someone")
        self.assertTrue(env["LAB_DB"].startswith(tmp) and env["LAB_MASTER_KEY"].startswith(tmp))
        self.assertNotIn("LAB_OIDC_ISSUER", env)
        self.assertNotIn("LAB_SMTP_HOST", env)
        self.assertEqual(env["LAB_HOST"], "127.0.0.1")

    @unittest.skipIf(any(os.path.exists(p) for p in demo.REAL_INSTALL), "a real installation: demo mode refuses to run")
    def test_sigterm_removes_the_throwaway_directory(self):
        # `kill`, systemd and `docker stop` send SIGTERM; the temp dir used to stay behind (review 2026-12-10, D1)
        import signal
        import socket
        import subprocess
        import time
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        with tempfile.TemporaryDirectory() as tmpdir:
            env = {k: v for k, v in os.environ.items() if not k.startswith("LAB_")}
            env.update(TMPDIR=tmpdir, LAB_STATIC=os.path.join(TMP, "dist"))
            p = subprocess.Popen([sys.executable, "-m", "lab", "--demo", "--port", str(port)], cwd=os.path.join(ROOT, "gateway"),
                                 env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                for _ in range(100):   # up to 10 s for it to listen
                    try:
                        socket.create_connection(("127.0.0.1", port), 0.2).close()
                        break
                    except OSError:
                        time.sleep(0.1)
                self.assertTrue(os.listdir(tmpdir), "the demo made no throwaway directory")
                p.send_signal(signal.SIGTERM)
                p.wait(10)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait()
            self.assertEqual(os.listdir(tmpdir), [])


class DemoGateway(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from lab import config, server
        cls.config = config
        cls.saved = {k: getattr(config, k) for k in ("DB", "MODULES_DIR", "TOPOLOGY_FILE", "INSTALLED_DIR", "DEMO")}
        tmp = tempfile.mkdtemp(prefix="labdemo-gw-")
        config.DB = os.path.join(tmp, "lab.sqlite3")
        config.MODULES_DIR = os.path.join(ROOT, "modules")
        config.TOPOLOGY_FILE = demo.TOPOLOGY
        config.INSTALLED_DIR = os.path.join(tmp, "installed")
        config.DEMO = demo.Demo()
        cls.app = server.App()
        cls.srv = server.PooledHTTPServer(("127.0.0.1", 0), server.Handler, cls.app)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        for k, v in cls.saved.items():
            setattr(cls.config, k, v)

    def call(self, method, path, body=None, role=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Cookie": f"lab_demo_role={role}"} if role else {}
        if body is not None:
            h["Content-Type"] = "application/json"
        c.request(method, path, json.dumps(body).encode() if body is not None else None, h)
        r = c.getresponse()
        raw = r.read()
        c.close()
        try:
            return r.status, json.loads(raw), dict(r.getheaders())
        except ValueError:
            return r.status, raw.decode(errors="replace"), dict(r.getheaders())

    def test_no_login_and_roles(self):
        _, me, _ = self.call("GET", "/api/me")
        self.assertEqual(me["user"]["role"], "owner")
        self.assertEqual(me["demo"]["roles"], ["owner", "admin", "guest"])
        self.assertEqual(self.call("GET", "/api/me", role="admin")[1]["user"]["role"], "admin")
        self.assertEqual(self.call("GET", "/api/me", role="root")[1]["user"]["role"], "owner")

    def test_only_sample_modules(self):
        _, reg, _ = self.call("GET", "/api/registry")
        self.assertEqual(sorted(m["id"] for m in reg["modules"]), self.config.DEMO.ids)
        _, h, _ = self.call("GET", "/api/health")
        self.assertTrue(all(v["up"] for v in h["modules"].values()))

    def test_module_calls_are_answered_from_samples(self):
        s, body, hdr = self.call("GET", "/api/m/proxmox/cluster/resources")
        self.assertEqual(s, 200)
        self.assertEqual(hdr.get("X-Lab-Demo"), "1")
        self.assertTrue(body["data"])
        # the manifest still decides: an unknown route is refused before any sample is looked up
        self.assertEqual(self.call("GET", "/api/m/proxmox/access/users")[0], 403)
        # a guest has no infrastructure modules
        self.assertEqual(self.call("GET", "/api/m/proxmox/cluster/resources", role="guest")[0], 404)

    def test_writes_change_nothing_and_settings_are_closed(self):
        reg = self.app.registry.get("proxmox")
        w = next(r for r in reg["routes"] if r["method"] == "POST" and not r.get("owner_only") and "*" in r["path"])
        path = w["path"].replace("**", "x").replace("*", "x1")
        self.assertIn(self.call("POST", f"/api/m/proxmox{path}", {})[0], (200, 403))
        self.assertEqual(self.call("POST", "/api/config/proxmox", {"url": "https://10.0.0.1:8006"})[0], 403)
        self.assertEqual(self.call("POST", "/api/settings/login", {})[0], 403)
        self.assertEqual(self.call("POST", "/api/prefs", {"key": "theme", "value": "dark"})[0], 200)

    def test_topology(self):
        s, t, _ = self.call("GET", "/api/topology")
        self.assertEqual(s, 200)
        self.assertTrue(any(n["id"] == "internet" for n in t["nodes"]))


if __name__ == "__main__":
    unittest.main()

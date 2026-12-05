"""The optional AI agent add-on (docs/agent.md), as far as Labradoor itself is concerned:
  * the module `agent` in the gateway: strict manifest, invisible until it is set up, one read-only route;
  * the agent VM's status page (tools/agent/features/labradoor/status.py): only the gateway's signed requests get an
    answer, the answer never holds a secret, and nothing but GET /api/status exists;
  * install.sh: one opt-in question, default no, and the installer comes from the verified release, not the container.
python3 -m unittest tests.test_agent   (the agent installer itself: bash tools/dev/test-installer.sh)"""
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools", "agent", "features", "labradoor"))
sys.path.insert(0, os.path.join(REPO, "sdk", "python"))
sys.path.insert(0, os.path.join(REPO, "gateway"))
import labauth  # noqa: E402
import status  # noqa: E402
from lab.registry import Registry  # noqa: E402

KEY = "ab" * 32
SECRETS = ("labagent@pve!lab=11111111-2222-3333-4444-555555555555", "sk-ant-test-key")


class StatusTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        status.CONF_DIR = d
        status._cache.clear()
        for name, text in (("labradoor.key", KEY + "\n"), ("token", SECRETS[0] + "\n"), ("anthropic.key", SECRETS[1] + "\n"),
                           ("agent.conf", "# choices\nAI=both\nPRIMARY=codex\nAUTH=subscription\nPERMS=ask\nSAFEGUARDS=destructive,secrets\n"
                                          "PVE_ACCESS=readonly\nFEATURES=app,problemlog,labradoor\nNOTES_GIT_REMOTE=\nAGENT_VMID=321\nEVIL=1\n")):
            with open(os.path.join(d, name), "w") as f:
                f.write(text)
        status.cli_version = lambda name: "1.2.3"
        status.unit_active = lambda unit: True
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), status.Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def call(self, path="/api/status", role="owner", module="agent", key=KEY, method="GET", header=True):
        req = urllib.request.Request(self.url + path, method=method, data=b"{}" if method != "GET" else None)
        if header:
            req.add_header("X-Lab-Auth", labauth.sign(bytes.fromhex(key), {"u": "ada", "n": "Ada", "r": role, "g": [], "m": module}))
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def test_signed_owner_gets_the_setup(self):
        code, body = self.call()
        self.assertEqual(code, 200)
        d = json.loads(body)
        self.assertEqual([a["id"] for a in d["ai"]], ["claude", "codex"])
        self.assertEqual([a["id"] for a in d["ai"] if a["primary"]], ["codex"])
        self.assertEqual((d["mode"], d["proxmox"], d["auth"], d["vmid"]), ("ask", "readonly", "subscription", 321))
        self.assertEqual(d["safeguards"], ["destructive", "secrets"])
        self.assertEqual(d["extras"], ["app", "problemlog", "labradoor"])
        self.assertEqual(d["app"], {"enabled": True, "running": True, "name": "homelab"})
        self.assertNotIn("EVIL", body)

    def test_no_secret_in_the_answer(self):
        _, body = self.call()
        for s in SECRETS + (KEY,):
            self.assertNotIn(s, body)
        self.assertNotIn("token", body.lower())

    def test_admin_yes_guest_no(self):
        self.assertEqual(self.call(role="admin")[0], 200)
        self.assertEqual(self.call(role="guest")[0], 403)

    def test_unsigned_forged_or_other_module_is_refused(self):
        self.assertEqual(self.call(header=False)[0], 401)
        self.assertEqual(self.call(key="cd" * 32)[0], 401)
        self.assertEqual(self.call(module="ai")[0], 401)

    def test_only_get_status_exists(self):
        self.assertEqual(self.call(path="/api/other")[0], 404)
        self.assertEqual(self.call(path="/api/status?x=1")[0], 200)
        for m in ("POST", "PUT", "DELETE"):
            self.assertEqual(self.call(method=m)[0], 405)

    def test_only_the_gateway_address(self):
        with open(os.path.join(self.tmp.name, "labradoor.from"), "w") as f:
            f.write("10.9.9.9\n")
        self.assertEqual(self.call()[0], 403)
        with open(os.path.join(self.tmp.name, "labradoor.from"), "w") as f:
            f.write("127.0.0.1\n")
        self.assertEqual(self.call()[0], 200)

    def test_api_key_setups_have_no_app(self):
        c = status.read_conf()
        c["AUTH"] = "apikey"
        self.assertEqual(status.status(c)["app"]["enabled"], False)
        c.update(AI="codex", AUTH="subscription")
        s = status.status(c)
        self.assertEqual(([a["id"] for a in s["ai"]], s["app"]["enabled"], s["ai"][0]["primary"]), (["codex"], False, True))


class ModuleInGateway(unittest.TestCase):
    OWNER = {"username": "o", "role": "owner", "groups": []}

    def setUp(self):
        self.reg = Registry(os.path.join(REPO, "modules"))
        self.mod = self.reg.get("agent")

    def test_manifest_loads(self):
        self.assertNotIn("agent", self.reg.errors)
        self.assertTrue(self.mod and self.mod.get("_v2"))
        self.assertEqual((self.mod["category"], self.mod["kind"]), ("tools", "community"))
        self.assertIsNone(self.mod.get("connector"))
        self.assertFalse(self.mod.get("delegate"))
        self.assertEqual(self.mod["access"], {"roles": ["owner", "admin"], "groups": []})

    def test_invisible_until_set_up(self):
        """Whoever says no to the add-on never sees the module: not set up = nobody can use it, not even the owner."""
        self.reg.apply(overrides={}, config={})
        self.assertTrue(self.reg.needs_setup(self.mod))
        self.assertFalse(self.reg.can_use(self.mod, self.OWNER))
        self.assertNotIn("agent", [m["id"] for m in self.reg.visible(self.OWNER)])

    def test_set_up_it_is_read_only_for_owner_and_admin(self):
        self.reg.apply(overrides={}, config={"agent": {"url": "http://agent.example:8377"}})
        self.assertFalse(self.reg.needs_setup(self.mod))
        self.assertEqual(self.mod["backend"]["url"], "http://agent.example:8377")
        self.assertNotIn("auth", self.mod["backend"])   # its own backend: signed X-Lab-Auth, no shared credential
        self.assertTrue(self.reg.can_use(self.mod, self.OWNER))
        self.assertTrue(self.reg.can_use(self.mod, {"username": "a", "role": "admin", "groups": []}))
        self.assertFalse(self.reg.can_use(self.mod, {"username": "g", "role": "guest", "groups": ["users"]}))
        with open(os.path.join(REPO, "modules", "agent", "manifest.json"), encoding="utf-8") as f:
            routes = json.load(f)["routes"]
        self.assertEqual([(r["method"], r["path"]) for r in routes], [("GET", "/api/status")])

    def test_ai_module_untouched(self):
        ai = self.reg.get("ai")
        self.assertTrue(ai and ai.get("delegate"))
        self.assertEqual([r["id"] for r in self.mod.get("requires", [])], ["proxmox"])


class InstallerOptIn(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(REPO, "install.sh"), encoding="utf-8") as f:
            self.sh = f.read()
        self.block = self.sh[self.sh.index("# --- optional add-on: the AI agent"):]

    def test_one_question_default_no(self):
        self.assertEqual(self.sh.count("Add the AI agent? [y/N]"), 1)
        self.assertIn("ADD_AGENT=0", self.sh)
        self.assertIn('case "$ans" in y|Y|yes|YES) ADD_AGENT=1 ;; esac', self.block)
        # asked only on a fresh install with a terminal; --yes alone never adds it
        self.assertIn('if [ "$ADD_AGENT" != 1 ] && [ "$FRESH" = 1 ] && [ -n "$TTY" ]; then', self.block)
        self.assertNotIn("confirm ", self.block)

    def test_nothing_runs_without_a_yes(self):
        body = self.block[self.block.index('if [ "$ADD_AGENT" = 1 ]; then'):]
        before = self.block[:self.block.index('if [ "$ADD_AGENT" = 1 ]; then')]
        for word in ("install-agent.sh", "tar -x", "pct ", "bash "):
            self.assertNotIn(word, "\n".join(ln for ln in before.splitlines() if not ln.lstrip().startswith("#")), word)
        self.assertTrue(body.rstrip().endswith("fi\nexit 0\n}"))

    def test_installer_comes_from_the_verified_release(self):
        self.assertIn('tar -xzf "$WORK/release.tar.gz" -C "$AGENT_DIR.new" --strip-components=1 --no-same-owner', self.block)
        code = "\n".join(ln for ln in self.block.splitlines() if "echo " not in ln and not ln.lstrip().startswith("#"))
        for word in ("pct pull", "pct exec", "in_ct"):   # nothing is fetched from, or run in, the container here
            self.assertNotIn(word, code)
        # the agent failing never fails Labradoor's install
        self.assertIn('|| warn "the AI agent setup did not finish', self.block)


if __name__ == "__main__":
    unittest.main()

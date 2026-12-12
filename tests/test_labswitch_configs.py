"""netmgmt phases 3-5 in labswitch: config snapshots (export_config on recorded fixtures), redaction, diffs, the Forgejo
store (against an in-memory fake), firmware status, port templates. Offline: nothing here touches a network."""
import base64
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "sdk", "python"))
from labswitch import configs, firmware, templates  # noqa: E402
from labswitch import fixtures  # noqa: E402
from labswitch.drivers import hp1810g, routeros  # noqa: E402
from labswitch.drivers.base import DriverError  # noqa: E402
from labswitch.fixtures import ReplayRest, ReplayWeb  # noqa: E402

FIX = os.path.join(HERE, "fixtures")


class FakeForgejo:
    """Just enough of Forgejo's repo API: repo metadata, contents get/create/update, commits by path, refs."""

    def __init__(self, private=True, push=True):
        self.private, self.push = private, push
        self.commits = []      # [{sha, message, files: {path: text}}] oldest first (full tree per commit)
        self.calls = []

    def tree(self, ref=None):
        if ref in (None, "main"):
            return self.commits[-1]["files"] if self.commits else {}
        c = next((c for c in self.commits if c["sha"].startswith(ref)), None)
        return c["files"] if c else None

    def __call__(self, method, url, body, headers):
        self.calls.append((method, url, headers.get("Authorization")))
        u = urllib.parse.urlsplit(url)
        q = dict(urllib.parse.parse_qsl(u.query))
        path = u.path.split("/api/v1/repos/o/r", 1)[1]
        if path == "":
            return 200, json.dumps({"private": self.private, "permissions": {"push": self.push}, "empty": not self.commits}).encode()
        if path.startswith("/contents/"):
            f = urllib.parse.unquote(path[len("/contents/"):])
            if method == "GET":
                t = self.tree(q.get("ref"))
                if t is None or f not in t:
                    return 404, b"{}"
                return 200, json.dumps({"type": "file", "sha": configs.git_blob_sha(t[f]),
                                        "content": base64.b64encode(t[f].encode()).decode()}).encode()
            cur = self.tree()
            if method == "PUT" and body.get("sha") != configs.git_blob_sha(cur.get(f, "")):
                return 409, b'{"message": "sha does not match"}'
            if method == "POST" and f in cur:
                return 422, b'{"message": "exists"}'
            text = base64.b64decode(body["content"]).decode()
            sha = f"{len(self.commits) + 1:040x}"
            self.commits.append({"sha": sha, "message": body["message"], "files": {**cur, f: text}})
            return 201, json.dumps({"commit": {"sha": sha}, "content": {"sha": configs.git_blob_sha(text)}}).encode()
        if path == "/commits":
            out = []
            prev = None
            for c in self.commits:
                if c["files"].get(q["path"]) != (prev or {}).get(q["path"]):
                    out.append({"sha": c["sha"], "commit": {"message": c["message"], "author": {"name": "bot", "date": "2026-12-11T10:00:00Z"}}})
                prev = c["files"]
            return 200, json.dumps(list(reversed(out))[: int(q.get("limit", 30))]).encode()
        return 404, b"{}"


def store(fake=None):
    fake = fake or FakeForgejo()
    return configs.Store("http://git.example:3000", "o/r", "tok", opener=fake), fake


class Redaction(unittest.TestCase):
    def test_keys_and_known_values(self):
        row = configs.redact_row({"name": "public", "authentication-password": "*****", "secrets": "x", "comment": "hi",
                                  "community": "s3cret", "trap-community": "public", "key-type": "rsa"})
        self.assertEqual(row["authentication-password"], configs.REDACTED)
        self.assertEqual(row["secrets"], configs.REDACTED)
        self.assertEqual(row["community"], configs.REDACTED)
        self.assertEqual(row["trap-community"], "public")     # that it IS public is the finding
        self.assertEqual((row["name"], row["key-type"], row["comment"]), ("public", "rsa", "hi"))
        t = configs.redact("name=sw pw is hunter22 here\npassword=abc snmp-community: \"q w\"\n", ["hunter22", "", "ab"])
        self.assertNotIn("hunter22", t)
        self.assertIn("password=<redacted>", t)
        self.assertIn("snmp-community: <redacted>", t)
        self.assertIn("name=sw", t)

    def test_cli_config(self):
        t = configs.redact_cli("hostname sw\nusername lab password encrypted 0a1b2c privilege 15\n"
                               "snmp-server community s3cret ro view Default\nenable secret 5 $1$x\n"
                               " user-key lab rsa\n  key-string row AAAAB3Nza\n key-string\n  AAAA\n  BBBB\n\ninterface gi1\n")
        for s in ("0a1b2c", "s3cret", "AAAAB3Nza", "AAAA\n", "BBBB"):
            self.assertNotIn(s, t)
        self.assertIn("hostname sw", t)
        self.assertIn("interface gi1", t)
        self.assertIn("privilege 15", t)

    def test_render_and_diff(self):
        a = configs.render("t", [("/x", [{"b": "2", "a": "one two"}]), ("/y", [])])
        self.assertIn('/x\na="one two" b=2', a)
        self.assertIn("/y\n# (none)", a)
        b = a.replace("b=2", "b=3")
        d = configs.diff(a, b, "old", "new")
        self.assertEqual(configs.diff_stat(d), (1, 1))
        self.assertEqual(configs.diff(a, a), "")
        self.assertEqual(configs.git_blob_sha(""), "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391")


class RouterOSExport(unittest.TestCase):
    def setUp(self):
        self.d = routeros.RouterOS(rest=ReplayRest(os.path.join(FIX, "routeros-recorded")))

    def test_recorded_crs328(self):
        t = self.d.export_config()
        self.assertTrue(t.startswith("# scrubbed"), t[:60])
        for menu in ("/interface/bridge/vlan", "/interface/bridge/port", "/ip/address", "/snmp/community", "/user"):
            self.assertIn("\n" + menu + "\n", t)
        self.assertNotIn(".id=", t)
        self.assertNotIn("*****", t)                   # the device's own masks become <redacted>
        self.assertIn("secrets=<redacted>", t)
        self.assertNotRegex(t, r"\b(rx|tx)-(byte|packet)=")   # counters left out
        self.assertNotIn("forward-transitions", t)
        self.assertNotRegex(t, r"\b(tx-bpdu|rx-tc|topology-changes|port-id)=")   # STP status, not config
        self.assertEqual(t, self.d.export_config())     # stable: same answers, same text
        log = self.d.rest.log
        self.assertTrue(all(m == "GET" for m, *_ in log), "export reads with GET only")

    def test_firmware(self):
        fw = self.d.firmware()
        self.assertEqual((fw["current"], fw["channel"], fw["boot"]), ("7.19.6", "stable", "7.11"))
        self.assertTrue(fw["latest_seen_by_device"])


class HPExport(unittest.TestCase):
    def hp(self, fixdir, pw="pw-123", community="comm-xyz"):
        from labswitch.fixtures import ReplaySnmp
        web = hp1810g.HPWeb("http://192.0.2.28", pw, opener=ReplayWeb(fixdir, password=pw))
        d = hp1810g.HP1810G(web=web, snmp=ReplaySnmp(os.path.join(FIX, "hp1810g-recorded")))
        d.snmp.community = community
        return d

    def test_recorded_pages_without_the_config_file(self):
        t = self.hp(os.path.join(FIX, "hp1810g-recorded")).export_config()
        self.assertIn("/vlans/ports\nframe-types=all ingress-filter=no member-mask=1 port=1 pvid=1 vlan-aware=yes", t)
        self.assertIn("jumbo-frames=off", t)
        self.assertIn("/config-file\n# not read", t)

    def test_config_file_is_hashed_never_stored(self):
        tmp = tempfile.mkdtemp()
        try:
            for f in os.listdir(os.path.join(FIX, "hp1810g-recorded")):
                shutil.copy(os.path.join(FIX, "hp1810g-recorded", f), tmp)
            with open(os.path.join(tmp, "cfgdownload.htm"), "w", encoding="latin-1") as f:
                f.write("CONF\x00\x01pw-123\x00comm-xyz\x00binary")
            t = self.hp(tmp).export_config()
            self.assertIn("/config-file\nsha256=", t)
            self.assertNotIn("pw-123", t)
            self.assertNotIn("comm-xyz", t)
            h1 = t
            t2 = self.hp(tmp, pw="pw-999").export_config()   # the masked secret's value doesn't matter
            self.assertNotEqual(h1, t2)   # a different file (pw-123 not masked now: it isn't the password)
        finally:
            shutil.rmtree(tmp)

    def test_busy(self):
        web = hp1810g.HPWeb("http://192.0.2.28", "", opener=ReplayWeb(os.path.join(FIX, "hp1810g-recorded"), person=True))
        with self.assertRaises(DriverError) as e:
            hp1810g.HP1810G(web=web).export_config()
        self.assertTrue(e.exception.busy)

    def test_real_lldp_page(self):
        with open(os.path.join(FIX, "hp1810g-recorded", "lldptbl.html"), encoding="latin-1") as f:
            page = f.read()
        self.assertEqual(hp1810g.parse_lldp_page(page), [])
        one = (page.replace("var inUse = new Array(0,", "var inUse = new Array(1,")
               .replace("var port = new Array(0,", "var port = new Array(3,")
               .replace('var sysName = new Array(" ",', 'var sysName = new Array("sw-core",')
               .replace('var mgmtAddr = new Array(" ",', 'var mgmtAddr = new Array("192.0.2.1 (IPv4)",'))
        n = hp1810g.parse_lldp_page(one)
        self.assertEqual([(x["local_port"], x["sys_name"], x["mgmt_addr"]) for x in n], [("3", "sw-core", "192.0.2.1")])

    def test_fixture_guard_allows_only_the_download(self):
        self.assertTrue(fixtures.is_read_only("web", "POST", "/system/cfgdownload.htm", {"_submit": "Apply"}))
        self.assertFalse(fixtures.is_read_only("web", "POST", "/system/cfgdownload.htm", {"_submit": "Apply", "factory": "1"}))
        self.assertFalse(fixtures.is_read_only("web", "POST", "/system/system_config.html", {"_submit": "Apply"}))
        rec = fixtures.Recorder("hp1810g")
        op = rec.web(lambda m, p, f: "CONF secret")
        op("POST", "/system/cfgdownload.htm", {"_submit": "Apply"})
        self.assertEqual(rec.files, {})   # never recorded


class StoreTests(unittest.TestCase):
    def test_put_history_at_known_good(self):
        s, fake = store()
        self.assertEqual(s.check(), {"private": True, "push": True, "empty": True})
        p = s.path_of("crs328")
        self.assertEqual(s.get(p), (None, None))
        r1 = s.put(p, "a\n", "first")
        r2 = s.put(p, "b\n", "second", sha=configs.git_blob_sha("a\n"))
        self.assertEqual(s.get(p)[0], "b\n")
        self.assertEqual(s.at(p, r1["commit"]), "a\n")
        self.assertEqual([h["commit"] for h in s.history(p)], [r2["commit"], r1["commit"]])
        s.mark_known_good("crs328", r1["commit"], r1["blob"], "boss", "now")
        self.assertEqual(s.known_good()[0]["crs328"]["commit"], r1["commit"])
        self.assertTrue(all(a == "token tok" for _m, _u, a in fake.calls))
        with self.assertRaises(configs.StoreError):
            s.at(p, "not-a-sha")
        with self.assertRaises(configs.StoreError):
            s.path_of("../x")
        with self.assertRaises(configs.StoreError):
            s.put(p, "c\n", "stale", sha="0" * 40)


class Firmware(unittest.TestCase):
    def test_versions_and_assess(self):
        self.assertTrue(firmware.newer("PA.03.10", "PA.03.01"))
        self.assertTrue(firmware.newer("7.25.3", "7.19.6"))
        self.assertFalse(firmware.newer("7.9", "7.19.6"))
        self.assertIsNone(firmware.newer(None, "1"))
        a = firmware.assess("hp1810g", {"current": "PA.03.01"}, {"critical": ["1 (uplink)"], "macs": 4, "uplink": True})
        self.assertEqual((a["latest"], a["outdated"], a["eos"], a["automatic"]), ("PA.03.10", True, True, False))
        self.assertTrue(any("1 (uplink)" in x for x in a["downtime"]))
        self.assertTrue(a["guidance"])
        r = firmware.assess("routeros", {"current": "7.19.6", "latest_seen_by_device": "7.99.1", "boot": "7.11",
                                         "boot_upgrade": "7.19.6"})
        self.assertEqual((r["latest"], r["source"]), ("7.99.1", "the device's own update check"))
        self.assertTrue(any("RouterBOOT" in g for g in r["guidance"]))
        self.assertIsNone(firmware.assess("nope", {"current": "1"})["outdated"])
        self.assertIn("routeros", firmware.CATALOG)


class Templates(unittest.TestCase):
    def test_parse_expand_targets(self):
        t = templates.parse([json.dumps({"name": "cam", "label": "Camera", "set": {"poe": "on", "pvid": 30}})])
        self.assertEqual(set(t), {"ap", "server", "unused", "cam"})
        self.assertTrue(t["cam"]["vlan"])
        for bad in ([{"name": "X", "set": {"poe": "on"}}], [{"name": "x", "set": {"nope": 1}}], [{"name": "x", "set": {"pvid": 0}}]):
            with self.assertRaises(templates.TemplateError):
                templates.parse(bad)
        hp_caps = {"port": {"speed": ["auto", "100-full"], "flowControl": ["on", "off"]}}
        ch, skipped = templates.expand(t["ap"], ["1", "2"], hp_caps)
        self.assertEqual(ch, [{"op": "port", "port": "1", "set": {"speed": "auto"}}, {"op": "port", "port": "2", "set": {"speed": "auto"}}])
        self.assertEqual(sorted(f for f, _ in skipped), ["enabled", "poe"])
        self.assertEqual(templates.expand(t["unused"], ["1"], hp_caps)[0], [])
        tg = templates.targets_of({"targets": [{"device": "a", "ports": ["2", "1", "1"]}]})
        self.assertEqual(tg, [{"device": "a", "ports": ["1", "2"]}])
        with self.assertRaises(templates.TemplateError):
            templates.targets_of({"targets": [{"device": "a", "ports": [str(i) for i in range(70)]}]})
        self.assertEqual(templates.changeset_id("ap", tg), templates.changeset_id("ap", list(reversed(tg))))


if __name__ == "__main__":
    unittest.main()

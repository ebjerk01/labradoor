"""The shared switch layer (sdk/python/labswitch): model, engine guards/rollback/journal, the HTTP API, and the
RouterOS + HP 1810G drivers against fakes (RouterOS REST in memory; the 1810G web UI from recorded pages).
The SG300 driver has its own file (test_labswitch_sg300.py)."""
import json
import os
import re
import sys
import tempfile
import unittest
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "sdk", "python"))
sys.path.insert(0, os.path.join(HERE, "..", "gateway"))
from labswitch import Engine, http_route, normalize_changes, plan_steps, ChangeError, caps  # noqa: E402
from labswitch.engine import DriverError, Refused  # noqa: E402
from labswitch.drivers.base import Driver  # noqa: E402
from labswitch.drivers.routeros import RouterOS, expand, rsc  # noqa: E402
from labswitch.drivers import hp1810g as hp  # noqa: E402

OWNER = {"u": "boss", "r": "owner"}
ADMIN = {"u": "helper", "r": "admin"}


# --- a fake driver --------------------------------------------------------------------------------------------------
class Fake(Driver):
    name, vendor = "fake", "Test"

    def __init__(self, rollback="connector"):
        self.ports = {str(n): {"id": str(n), "index": n, "description": "", "enabled": True, "speedSetting": "auto",
                               "flowControl": "off", "pvid": 1, "untagged": [1], "tagged": [],
                               "poe": {"setting": "on"} if n < 3 else None} for n in range(1, 6)}
        self.name_ = "sw"
        self.rb = rollback
        self.fail_on = None     # a field whose write "doesn't take"
        self.down = False
        self.armed, self.calls = {}, []

    def caps(self):
        return caps(port={"enabled": True, "description": 20, "speed": ["auto", "100-full"], "flowControl": ["on", "off"],
                          "poe": ["on", "off"], "pvid": True, "vlans": True}, poeCycle=True, system=["name"], rollback=self.rb)

    def read(self):
        if self.down:
            raise DriverError("unreachable")
        return {"device": {"name": self.name_}, "ports": [json.loads(json.dumps(p)) for p in self.ports.values()]}

    def apply(self, steps, state):
        if self.down:
            raise DriverError("unreachable")
        for s in steps:
            self.calls.append((s["target"], s["field"], s["after"]))
            if s["field"] == self.fail_on:
                continue
            if s["op"] == "system":
                self.name_ = s["after"]
            elif s["op"] == "port":
                p = self.ports[s["target"]]
                if s["field"] == "poe":
                    p["poe"]["setting"] = s["after"]
                elif s["field"] == "speed":
                    p["speedSetting"] = s["after"]
                else:
                    p[s["field"]] = s["after"]

    def arm(self, cid, undo, state, seconds):
        self.armed[cid] = (undo, seconds)
        return "armed"

    def disarm(self, cid):
        self.armed.pop(cid, None)


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


def eng(drv=None, settings=None, **kw):
    return Engine("main", drv or Fake(), settings=lambda: settings or {}, clock=kw.get("clock") or Clock(),
                  journal_path=kw.get("journal"))


def do(e, changes, user=OWNER, **extra):
    p = e.plan({"changes": changes})
    return e.apply({"changes": changes, "hash": p["hash"], **extra}, user)


class Model(unittest.TestCase):
    def test_changes_are_checked_against_caps_and_ports(self):
        st = Fake().read()
        cap = Fake().caps()
        ok = normalize_changes([{"op": "port", "port": "1", "set": {"description": " AP ", "tagged": ["20", 10]}}], cap, st)
        self.assertEqual(ok, [("port", "1", {"description": "AP", "tagged": [10, 20]})])
        bad = [[{"op": "port", "port": "9", "set": {"enabled": False}}],
               [{"op": "port", "port": "1", "set": {"speed": "10-half"}}],
               [{"op": "port", "port": "1", "set": {"description": "x" * 21}}],
               [{"op": "port", "port": "1", "set": {"description": "a\nb"}}],
               [{"op": "port", "port": "1", "set": {"enabled": "no"}}],
               [{"op": "port", "port": "4", "set": {"poe": "off"}}],
               [{"op": "port", "port": "1", "set": {"untagged": [5], "tagged": [5]}}],
               [{"op": "port", "port": "1", "set": {"pvid": 5000}}],
               [{"op": "poe-cycle", "port": "4"}],
               [{"op": "system", "set": {"location": "x"}}],
               [{"op": "reboot"}], [], "x"]
        for b in bad:
            with self.assertRaises(ChangeError, msg=b):
                normalize_changes(b, cap, st)

    def test_steps_leave_out_what_is_already_so(self):
        st = Fake().read()
        steps = plan_steps(st, [("port", "1", {"description": "", "enabled": False, "untagged": [1]})])
        self.assertEqual([(s["field"], s["before"], s["after"]) for s in steps], [("enabled", True, False)])


class Guards(unittest.TestCase):
    def test_critical_port_needs_the_ack_phrase(self):
        e = eng(settings={"critical_ports": ["2"]})
        ch = [{"op": "port", "port": "2", "set": {"enabled": False}}]
        p = e.plan({"changes": ch})
        self.assertEqual(p["ack"], "2")
        self.assertIn("loses its connection", p["consequences"][0])
        with self.assertRaises(Refused) as r:
            e.apply({"changes": ch, "hash": p["hash"]}, OWNER)
        self.assertEqual(r.exception.code, 428)
        with self.assertRaises(Refused):
            e.apply({"changes": ch, "hash": p["hash"], "ack": "yes"}, OWNER)
        entry, text = e.apply({"changes": ch, "hash": p["hash"], "ack": "2"}, OWNER)
        self.assertEqual(entry["status"], "pending")   # risky → rollback timer by default
        self.assertIn("2 enabled on → off", text)

    def test_vlan_changes_are_critical_and_always_timed(self):
        e = eng()
        ch = [{"op": "port", "port": "3", "set": {"pvid": 7}}]
        p = e.plan({"changes": ch})
        self.assertEqual(p["ack"], "3")
        self.assertTrue(p["rollback"]["required"])
        entry, _ = e.apply({"changes": ch, "hash": p["hash"], "ack": "3", "rollback": 0}, OWNER)
        self.assertEqual((entry["status"], entry["rollback"]), ("pending", 60))
        e2 = eng(settings={"protect_vlans": False})
        self.assertIsNone(e2.plan({"changes": ch})["ack"])

    def test_stale_preview_is_refused(self):
        e = eng()
        ch = [{"op": "port", "port": "4", "set": {"description": "x"}}]
        p = e.plan({"changes": ch})
        e.driver.ports["4"]["description"] = "someone else"
        with self.assertRaises(Refused) as r:
            e.apply({"changes": ch, "hash": p["hash"]}, OWNER)
        self.assertEqual(r.exception.code, 409)

    def test_nothing_to_change(self):
        e = eng()
        with self.assertRaises(Refused) as r:
            do(e, [{"op": "port", "port": "4", "set": {"description": ""}}])
        self.assertEqual(r.exception.code, 400)


class Rollback(unittest.TestCase):
    def test_timer_puts_it_back_and_confirm_keeps_it(self):
        clock = Clock()
        e = eng(clock=clock)
        entry, _ = do(e, [{"op": "port", "port": "4", "set": {"speed": "100-full"}}])
        self.assertEqual(entry["status"], "pending")
        self.assertEqual(e.driver.ports["4"]["speedSetting"], "100-full")
        clock.t += 30
        self.assertEqual(e.tick(), [])
        clock.t += 31
        done = e.tick()
        self.assertEqual(len(done), 1)
        self.assertEqual(entry["status"], "reverted")
        self.assertEqual(e.driver.ports["4"]["speedSetting"], "auto")
        entry2, _ = do(e, [{"op": "port", "port": "4", "set": {"speed": "100-full"}}])
        kept, text = e.confirm(entry2["id"], OWNER)
        self.assertEqual(kept["status"], "confirmed")
        clock.t += 1000
        self.assertEqual(e.tick(), [])
        self.assertEqual(e.driver.ports["4"]["speedSetting"], "100-full")
        back, text = e.revert(entry2["id"], OWNER)
        self.assertEqual((back["status"], e.driver.ports["4"]["speedSetting"]), ("reverted", "auto"))
        self.assertIn("reverted", text)

    def test_device_timer_is_armed_first_and_disarmed_on_keep(self):
        d = Fake(rollback="device")
        e = eng(d)
        entry, text = do(e, [{"op": "port", "port": "5", "set": {"enabled": False}}])
        undo, secs = d.armed[entry["id"]]
        self.assertEqual((undo[0]["after"], secs), (True, 80))
        self.assertIn("switch timer", text)
        e.confirm(entry["id"], OWNER)
        self.assertEqual(d.armed, {})

    def test_a_write_that_does_not_take_is_put_back(self):
        d = Fake()
        d.fail_on = "description"
        e = eng(d)
        with self.assertRaises(Refused) as r:
            do(e, [{"op": "port", "port": "4", "set": {"enabled": False, "description": "x"}}])
        self.assertEqual(r.exception.code, 502)
        self.assertEqual(r.exception.extra["change"]["status"], "failed")
        self.assertTrue(d.ports["4"]["enabled"])   # the part that took was put back

    def test_journal_survives_a_restart_and_pending_is_reverted(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "j.jsonl")
            d, clock = Fake(), Clock()
            e = eng(d, journal=path, clock=clock)
            entry, _ = do(e, [{"op": "port", "port": "4", "set": {"flowControl": "on"}}])
            e2 = Engine("main", d, journal_path=path, clock=clock)   # the connector restarted
            self.assertEqual(e2.entries[entry["id"]]["status"], "pending")
            clock.t += 61
            e2.tick()
            self.assertEqual((e2.entries[entry["id"]]["status"], d.ports["4"]["flowControl"]), ("reverted", "off"))

    def test_unreachable_switch_after_change(self):
        d = Fake(rollback="device")
        clock = Clock()
        e = eng(d, clock=clock)
        entry, _ = do(e, [{"op": "port", "port": "5", "set": {"pvid": 9}}], ack="5")
        d.down = True
        clock.t += 100
        e.tick()
        self.assertEqual(entry["status"], "revert-failed")
        self.assertIn("own rollback timer is still armed", entry["error"])


class Http(unittest.TestCase):
    def test_routes_and_owner_only(self):
        e = {"main": eng()}
        code, devs, _ = http_route(e, "GET", "/api/sw/devices", None, ADMIN)
        self.assertEqual((code, devs[0]["id"], devs[0]["caps"]["port"]["enabled"]), (200, "main", True))
        ch = {"changes": [{"op": "port", "port": "4", "set": {"description": "AP"}}]}
        code, plan, _ = http_route(e, "POST", "/api/sw/devices/main/plan", ch, ADMIN)
        self.assertEqual(code, 200)
        body = {**ch, "hash": plan["hash"]}
        self.assertEqual(http_route(e, "POST", "/api/sw/devices/main/apply", body, ADMIN)[0], 403)
        code, ans, hdr = http_route(e, "POST", "/api/sw/devices/main/apply", body, {**ADMIN, "a": "boss"})  # approved
        self.assertEqual(code, 200)
        self.assertIn('4 description "" → AP', hdr["X-Lab-Audit"])
        self.assertEqual(ans["change"]["approvedBy"], "boss")
        self.assertEqual(http_route(e, "GET", "/api/sw/devices/nope/state", None, OWNER)[0], 404)
        self.assertIsNone(http_route(e, "GET", "/api/overview", None, OWNER))
        code, j, _ = http_route(e, "GET", "/api/sw/devices/main/changes", None, ADMIN)
        self.assertEqual(len(j["changes"]), 1)


# --- RouterOS ------------------------------------------------------------------------------------------------------
class FakeRest:
    """RouterOS REST in memory: enough of /interface, ethernet, poe, bridge, scheduler."""

    def __init__(self):
        names = [f"ether{i}" for i in range(1, 6)]
        self.ifs = [{".id": f"*{i}", "name": n, "type": "ether", "running": "true", "disabled": "false", "comment": ""} for i, n in enumerate(names, 1)]
        self.eth = [{".id": f"*{i}", "name": n, "auto-negotiation": "true", "speed": "1G-baseT-full", "rx-flow-control": "off",
                     "tx-flow-control": "off"} for i, n in enumerate(names, 1)]
        self.poe = [{".id": "*A", "name": "ether1", "poe-out": "auto-on"}]
        self.brs = [{".id": "*B1", "name": "br", "vlan-filtering": "true"}]
        self.bps = [{".id": f"*P{i}", "interface": n, "bridge": "br", "pvid": "1", "disabled": "false"} for i, n in enumerate(names, 1)]
        self.bvs = [{".id": "*V1", "bridge": "br", "vlan-ids": "10", "tagged": "ether1,ether2", "untagged": "", "dynamic": "false"},
                    {".id": "*V2", "bridge": "br", "vlan-ids": "20-22", "tagged": "ether1", "untagged": "", "dynamic": "false"},
                    {".id": "*V3", "bridge": "br", "vlan-ids": "30", "tagged": "", "untagged": "ether3", "dynamic": "false"},
                    {".id": "*V9", "bridge": "br", "vlan-ids": "1", "tagged": "", "untagged": "ether4", "dynamic": "true"}]
        self.sched, self.log, self.ident = [], [], {"name": "sw"}
        self.deny = set()

    def _table(self, path):
        return {"/interface": self.ifs, "/interface/ethernet": self.eth, "/interface/ethernet/poe": self.poe,
                "/interface/bridge": self.brs, "/interface/bridge/port": self.bps, "/interface/bridge/vlan": self.bvs,
                "/system/scheduler": self.sched}.get(path)

    def call(self, method, path, body=None, query=""):
        self.log.append((method, path, body))
        if (method, path) in self.deny:
            raise DriverError(f"RouterOS {method} {path}: not enough permissions (9)")
        if path == "/system/identity":
            return self.ident
        if path == "/system/resource":
            return {"board-name": "CRS3xx", "version": "7.19.6 (stable)", "cpu-load": "3"}
        if path == "/system/identity/set":
            self.ident["name"] = body["name"]
            return []
        if path == "/interface/ethernet/poe/power-cycle":
            return []
        base, _, rid = path.rpartition("/")
        if method == "GET":
            q = dict(urllib.parse.parse_qsl(query))
            rows = self._table(path) or []
            return [r for r in rows if all(r.get(k) == v for k, v in q.items() if not k.startswith("."))]
        if method == "PUT":
            self.sched.append({".id": f"*S{len(self.sched)}", **body, "next-run": "in 1m"})
            return {}
        rows = self._table(base)
        row = next(r for r in rows if r[".id"] == rid)
        if method == "PATCH":
            row.update(body)
            if base == "/interface/ethernet":   # comment/disabled show on /interface too
                i = next(x for x in self.ifs if x["name"] == row["name"])
                i.update({k: v for k, v in body.items() if k in ("comment", "disabled")})
            return {}
        if method == "DELETE":
            rows.remove(row)
            return None
        raise AssertionError(path)


class RouterOSDriver(unittest.TestCase):
    def setUp(self):
        self.rest = FakeRest()
        self.d = RouterOS(rest=self.rest)
        self.e = eng(self.d, settings={"critical_ports": ["ether2"]})

    def test_model(self):
        st = self.d.read()
        p1 = st["ports"][0]
        self.assertEqual((p1["id"], p1["speedSetting"], p1["flowControl"], p1["poe"], p1["tagged"], p1["pvid"]),
                         ("ether1", "auto", "off", {"setting": "on"}, [10, 20, 21, 22], 1))
        self.assertEqual(st["ports"][3]["untagged"], [])     # dynamic entries are not config
        self.assertTrue(self.d.caps()["port"]["vlans"])
        self.assertEqual(expand("1,5-7"), [1, 5, 6, 7])
        self.assertEqual(rsc('a"b$c\\'), '"a\\"b\\$c\\\\"')

    def test_comment_with_device_rollback_then_keep(self):
        entry, text = do(self.e, [{"op": "port", "port": "ether5", "set": {"description": "test"}}], rollback=30)
        self.assertEqual(self.rest.ifs[4]["comment"], "test")
        self.assertEqual(len(self.rest.sched), 1)
        s = self.rest.sched[0]
        self.assertEqual((s["interval"], s["policy"]), ("50s", "read,write,test"))
        self.assertIn('/interface ethernet set [find name="ether5"] comment=""', s["on-event"])
        self.assertTrue(s["on-event"].endswith(f'/system scheduler remove [find name="lab-rollback-{entry["id"]}"]'))
        self.e.confirm(entry["id"], OWNER)
        self.assertEqual(self.rest.sched, [])
        self.assertEqual(self.rest.ifs[4]["comment"], "test")

    def test_vlan_membership_edits_bridge_entries(self):
        ch = [{"op": "port", "port": "ether3", "set": {"tagged": [10], "untagged": []}}]
        p = self.e.plan({"changes": ch})
        self.assertEqual(p["ack"], "ether3")
        entry, _ = self.e.apply({"changes": ch, "hash": p["hash"], "ack": "ether3"}, OWNER)
        v1 = next(v for v in self.rest.bvs if v[".id"] == "*V1")
        v3 = next(v for v in self.rest.bvs if v[".id"] == "*V3")
        self.assertEqual((v1["tagged"], v3["untagged"]), ("ether1,ether2,ether3", ""))
        script = self.rest.sched[0]["on-event"]
        self.assertIn('/interface bridge vlan set *V1 tagged="ether1,ether2" untagged=""', script)
        self.assertIn('/interface bridge vlan set *V3 tagged="" untagged="ether3"', script)
        self.e.revert(entry["id"], OWNER)
        self.assertEqual((v1["tagged"], v3["untagged"]), ("ether1,ether2", "ether3"))
        self.assertEqual(self.rest.sched, [])

    def test_vlan_refusals(self):
        for ch, why in (([{"op": "port", "port": "ether3", "set": {"tagged": [20]}}], "share one bridge entry"),
                        ([{"op": "port", "port": "ether3", "set": {"tagged": [99]}}], "no bridge VLAN entry")):
            with self.assertRaises(Refused) as r:
                self.e.plan({"changes": ch})
            self.assertIn(why, r.exception.message)

    def test_speed_poe_cycle_and_name(self):
        do(self.e, [{"op": "port", "port": "ether4", "set": {"speed": "100-full", "flowControl": "on"}}], rollback=0)
        self.assertEqual((self.rest.eth[3]["auto-negotiation"], self.rest.eth[3]["speed"], self.rest.eth[3]["tx-flow-control"]),
                         ("false", "100M-baseT-full", "on"))
        do(self.e, [{"op": "poe-cycle", "port": "ether1"}, {"op": "system", "set": {"name": "core"}}])
        self.assertIn(("POST", "/interface/ethernet/poe/power-cycle", {"numbers": "ether1", "duration": "5s"}), self.rest.log)
        self.assertEqual(self.rest.ident["name"], "core")

    def test_missing_policy_is_reported_and_nothing_changes(self):
        self.rest.deny.add(("PUT", "/system/scheduler"))
        with self.assertRaises(Refused) as r:
            do(self.e, [{"op": "port", "port": "ether5", "set": {"enabled": False}}])
        self.assertIn("not enough permissions", r.exception.message)
        self.assertIn("nothing changed", r.exception.message)
        self.assertEqual(self.rest.ifs[4]["disabled"], "false")


# --- HP 1810G --------------------------------------------------------------------------------------------------------
FIX = os.path.join(HERE, "fixtures", "hp1810g")


class FakeHP:
    """The 1810G web UI from recorded pages, with state: speed codes, flow control, system strings, a session."""

    def __init__(self):
        self.ports_html = open(os.path.join(FIX, "ports_config.html"), encoding="latin-1").read()
        self.name_html = open(os.path.join(FIX, "system_name.html"), encoding="latin-1").read()
        self.spd, self.fc = ["3"] * 8, [""] * 8
        self.sysd = {"name": "switch-1", "location": "", "contact": ""}
        self.person = False      # a human logged in
        self.logged_in = False
        self.posts, self.logouts = [], 0
        self.ignore = False      # posts "don't take"

    def __call__(self, method, path, form):
        if self.person:
            return "<html>Duplicate Administrator</html>"
        if path == "/login.html":
            self.logged_in = True
            return "<frameset></frameset>"
        if path == "/logout.html":
            self.logged_in, self.logouts = False, self.logouts + 1
            return ""
        if not self.logged_in:
            return "<title>Login</title>"
        if method == "POST":
            self.posts.append((path, form))
            if not self.ignore:
                f = dict(form)
                if path == "/ports/ports_config.html":
                    self.spd = [f[f"S{n:02d}"] for n in range(1, 9)]
                    self.fc = ["checked" if f.get(f"F{n:02d}") == "on" else "" for n in range(1, 9)]
                elif path == "/system/system_name.html":
                    self.sysd = {"name": f["nm"], "location": f["location"], "contact": f["contact"]}
            return "<html>ok</html>"
        if path == "/ports/ports_config.html":
            h = re.sub(r"var spdDupArray = new Array\([^)]*\)", "var spdDupArray = new Array(%s)" % ",".join(f'"{x}"' for x in self.spd), self.ports_html)
            return re.sub(r"var fcCheckedArray = new Array\([^)]*\)", "var fcCheckedArray = new Array(%s)" % ",".join(f'"{x}"' for x in self.fc), h)
        if path == "/system/system_name.html":
            return (self.name_html.replace('var titleStr = "switch-1"', f'var titleStr = "{self.sysd["name"]}"')
                    .replace('var c = ""', f'var c = "{self.sysd["contact"]}"').replace('var l = ""', f'var l = "{self.sysd["location"]}"'))
        return "<html>linkStatus System Identity</html>"


class HPDriver(unittest.TestCase):
    def setUp(self):
        self.web = FakeHP()
        self.d = hp.HP1810G(web=hp.HPWeb("http://x", "", opener=self.web), status=lambda: {1: {"up": True, "speed": 1000}})
        self.e = eng(self.d, settings={"critical_ports": ["1", "2", "4"]})

    def test_parse_recorded_pages(self):
        cfg = hp.parse_ports_config(self.web.ports_html)
        self.assertEqual(len(cfg["ports"]), 8)
        self.assertEqual(cfg["ports"][1], {"code": "3", "fc": False, "locked": False, "trunk": ""})
        self.assertFalse(cfg["jumbo"])
        self.assertEqual(hp.ports_form(cfg)[:3], [("_submit", "Apply"), ("S01", "3"), ("S02", "3")])
        self.assertEqual(hp.parse_system_name(self.web.name_html), {"name": "switch-1", "location": "", "contact": ""})
        st = self.d.read()
        self.assertEqual((st["ports"][0]["up"], st["ports"][7]["speedSetting"]), (True, "auto"))
        caps_ = self.d.caps()
        self.assertFalse(caps_["port"]["enabled"] or caps_["port"]["description"] or caps_["port"]["vlans"])
        self.assertEqual(self.web.logouts, 1)

    def test_flow_control_on_a_free_port_resends_the_others_unchanged(self):
        entry, text = do(self.e, [{"op": "port", "port": "8", "set": {"flowControl": "on"}}], rollback=0)
        self.assertEqual(entry["status"], "applied")
        path, form = self.web.posts[-1]
        self.assertEqual(path, "/ports/ports_config.html")
        self.assertEqual([k for k, v in form if k.startswith("F")], ["F08"])
        self.assertEqual([v for k, v in form if k.startswith("S")], ["3"] * 8)
        self.assertFalse(self.web.logged_in)

    def test_critical_port_speed_and_system_text(self):
        p = self.e.plan({"changes": [{"op": "port", "port": "2", "set": {"speed": "100-full"}}]})
        self.assertEqual(p["ack"], "2")
        do(self.e, [{"op": "system", "set": {"location": "desk"}}])
        self.assertEqual(self.web.sysd, {"name": "switch-1", "location": "desk", "contact": ""})
        with self.assertRaises(Refused):
            self.e.plan({"changes": [{"op": "system", "set": {"location": "desk & co"}}]})
        with self.assertRaises(Refused):
            self.e.plan({"changes": [{"op": "port", "port": "3", "set": {"enabled": False}}]})

    def test_never_kicks_out_a_person(self):
        self.web.person = True
        with self.assertRaises(Refused) as r:
            self.e.plan({"changes": [{"op": "port", "port": "8", "set": {"flowControl": "on"}}]})
        self.assertEqual(r.exception.code, 409)
        self.assertTrue(r.exception.extra["busy"])
        self.assertEqual(self.web.posts, [])

    def test_post_that_does_not_take(self):
        self.web.ignore = True
        with self.assertRaises(Refused) as r:
            do(self.e, [{"op": "port", "port": "8", "set": {"speed": "100-full"}}])
        self.assertIn("did not come out as sent", r.exception.message)

    def test_timer_reverts_a_speed_change(self):
        clock = Clock()
        e = eng(self.d, clock=clock)
        entry, _ = do(e, [{"op": "port", "port": "8", "set": {"speed": "100-full"}}])
        self.assertEqual(self.web.spd[7], "1")
        clock.t += 61
        e.tick()
        self.assertEqual((entry["status"], self.web.spd[7]), ("reverted", "3"))


class GatewayAuditNote(unittest.TestCase):
    def test_only_connectors_add_audit_detail(self):
        from lab.server import audit_note
        h = {"X-Lab-Audit": json.dumps("main change 1: ether5 description \"\" → x"), "Content-Type": "x"}
        self.assertIn("→ x", audit_note({"connector": {}}, dict(h)))
        h2 = dict(h)
        self.assertEqual(audit_note({"backend": {}}, h2), "")
        self.assertNotIn("X-Lab-Audit", h2)    # stripped either way
        from lab.proxy import PASS_RESPONSE
        self.assertIn("x-lab-audit", PASS_RESPONSE)   # forward() keeps it for audit_note()


if __name__ == "__main__":
    unittest.main()

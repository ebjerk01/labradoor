"""Shared alert state (gateway/lab/alerts.py): episodes, who may close what, acknowledge/snooze that ends when it gets
worse, personal alerts, permissions, clipping and pruning.  Run: python3 -m unittest tests.test_shared_alerts

(Named to load after test_gateway.py, which configures lab.config through the environment at import time.)"""
import os
import shutil
import sys
import tempfile
import time
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "gateway"))

from lab.alerts import KEEP_DAYS, LOST_DAYS, MAX_PER_MODULE, REOPEN, AlertRoutes, Alerts  # noqa: E402
from lab.errors import HTTPError  # noqa: E402
from lab.login_api import NOT_MINE  # noqa: E402
from lab.store import Store  # noqa: E402

OWNER, ADMIN, ADMIN2, GUEST = ({"username": n, "role": r} for n, r in (("o", "owner"), ("a", "admin"), ("b", "admin"), ("g", "guest")))
T = 1_800_000_000.0
ROLES = ("guest", "admin", "owner")


def al(key="k", status="warn", **kw):
    return {"key": key, "status": status, "title": f"title {key}", **kw}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="labalerts-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = Store(os.path.join(self.tmp, "lab.sqlite3"))
        self.al = Alerts(self.store)
        for u in (OWNER, ADMIN, ADMIN2, GUEST):
            self.store.upsert_user(u["username"], "", "", [], u["role"])

    def row(self, u=OWNER, key="k"):
        return next((r for r in self.al.open(u, lambda m: True) if r["key"] == key), None)

    def raw(self, key="k"):
        return self.store.one("SELECT * FROM alerts WHERE key=? ORDER BY id DESC LIMIT 1", (key,))


class Episodes(Base):
    def test_first_seen_stays_and_missing_resolves(self):
        self.assertTrue(self.al.report(OWNER, {"m": [al()]}, T))
        self.assertFalse(self.al.report(OWNER, {"m": [al(detail="new text")]}, T + 60), "new wording is no news")
        r = self.row()
        self.assertEqual((r["first"], r["last"], r["detail"]), (T, T + 60, "new text"))
        self.assertTrue(self.al.report(OWNER, {"m": []}, T + 120))
        self.assertIsNone(self.row())
        self.assertEqual(self.raw()["resolved"], T + 120)

    def test_a_module_that_was_not_reported_keeps_its_alerts(self):
        self.al.report(OWNER, {"m": [al()], "n": [al("x")]}, T)
        self.al.report(OWNER, {"n": []}, T + 60)   # m did not load in that browser
        self.assertIsNotNone(self.row())
        self.assertIsNone(self.row(key="x"))

    def test_flapping_is_one_episode_a_later_return_a_new_one(self):
        self.al.report(OWNER, {"m": [al()]}, T)
        self.al.act(ADMIN, self.raw(), "ack", {}, T)
        self.al.report(OWNER, {"m": []}, T + 60)
        self.al.report(OWNER, {"m": [al()]}, T + 60 + REOPEN - 5)
        self.assertEqual((self.row()["first"], self.row()["acked_by"]), (T, "a"))
        self.al.report(OWNER, {"m": []}, T + 2000)
        self.al.report(OWNER, {"m": [al()]}, T + 2000 + REOPEN + 5)
        self.assertEqual((self.row()["first"], self.row()["acked_by"]), (T + 2000 + REOPEN + 5, None))
        self.assertEqual(len(self.al.history(OWNER, lambda m: True)), 2)

    def test_an_admin_cannot_close_what_only_the_owner_sees(self):
        self.al.report(OWNER, {"m": [al("secret"), al("both")]}, T)
        self.al.report(ADMIN, {"m": [al("both")]}, T + 10)
        self.assertIsNotNone(self.row(key="secret"))
        self.al.report(ADMIN, {"m": []}, T + 20)
        self.assertIsNone(self.row(key="both"), "an admin saw it, so an admin's empty list ends it")
        self.assertIsNotNone(self.row(key="secret"))
        self.al.report(OWNER, {"m": []}, T + 30)
        self.assertIsNone(self.row(key="secret"))

    def test_a_cut_list_closes_nothing(self):
        self.al.report(OWNER, {"m": [al("last")]}, T)
        self.al.report(OWNER, {"m": [al(f"k{i}") for i in range(MAX_PER_MODULE)] + [al("last")]}, T + 10)
        self.assertIsNotNone(self.row(key="last"))
        self.assertEqual(len(self.al.open(OWNER, lambda m: True)), MAX_PER_MODULE + 1)

    def test_a_half_loaded_module_closes_nothing(self):
        self.al.report(OWNER, {"m": [al("disk")]}, T)
        self.al.report(OWNER, {"m": [al("degraded", "bad", partial=True)]}, T + 10)
        self.assertIsNotNone(self.row(key="disk"))
        self.al.report(OWNER, {"m": []}, T + 20)
        self.assertIsNone(self.row(key="disk"))

    def test_junk_is_dropped_and_text_clipped(self):
        self.al.report(OWNER, {"m": [None, 3, {}, al(status="ok"), {"key": "n", "status": "bad"}, al("long", title="x" * 900, detail="a\x00b\n\u202ec")]}, T)
        rows = self.al.open(OWNER, lambda m: True)
        self.assertEqual([r["key"] for r in rows], ["long"])
        self.assertEqual((len(rows[0]["title"]), rows[0]["detail"]), (240, "a b c"))
        with self.assertRaises(HTTPError):
            self.al.report(OWNER, {"m": "no list"}, T)


class Quiet(Base):
    def test_worse_brings_it_back(self):
        for do, data in (("ack", {}), ("snooze", {"hours": 24})):
            self.al.report(OWNER, {do: [al(do)]}, T)
            self.al.act(ADMIN, self.raw(do), do, data, T)
            self.assertFalse(self.al.report(OWNER, {do: [al(do)]}, T + 5))
            r = self.row(key=do)
            self.assertTrue(r["acked_by"] or r["snooze_until"])
            self.assertTrue(self.al.report(OWNER, {do: [al(do, "bad")]}, T + 10))
            r = self.row(key=do)
            self.assertEqual((r["acked_by"], r["snooze_until"]), (None, None))

    def test_better_keeps_it_quiet(self):
        self.al.report(OWNER, {"m": [al(status="bad")]}, T)
        self.al.act(ADMIN, self.raw(), "ack", {}, T)
        self.al.report(OWNER, {"m": [al(status="warn")]}, T + 5)
        self.al.report(OWNER, {"m": [al(status="bad")]}, T + 10)
        self.assertEqual(self.row()["acked_by"], "a")

    def test_actions(self):
        self.al.report(OWNER, {"m": [al()]}, T)
        for bad in ({"hours": 0}, {"hours": -1}, {"hours": "24"}, {"hours": True}, {"hours": 1e9}, {"hours": float("nan")}, {}):
            with self.assertRaises(HTTPError):
                self.al.act(ADMIN, self.raw(), "snooze", bad)
        for who in ("g", "nobody"):
            with self.assertRaises(HTTPError):
                self.al.act(ADMIN, self.raw(), "assign", {"to": who})
        with self.assertRaises(HTTPError):
            self.al.act(ADMIN, self.raw(), "drop table", {})
        self.al.act(ADMIN, self.raw(), "assign", {"to": "b"})
        self.al.act(ADMIN, self.raw(), "note", {"text": "waiting for\na disk"})
        r = self.row()
        self.assertEqual((r["assignee"], r["note"], r["note_by"]), ("b", "waiting for a disk", "a"))
        self.al.act(ADMIN, self.raw(), "assign", {"to": None})
        self.al.act(ADMIN, self.raw(), "note", {"text": ""})
        self.assertEqual((self.row()["assignee"], self.row()["note_by"]), (None, None))


class Personal(Base):
    def test_only_its_person_sees_it(self):
        self.al.report(ADMIN, {"m": [al("parcel", personal=True), al("shared")]}, T)
        yes = lambda m: True  # noqa: E731
        self.assertEqual({r["key"]: r["personal"] for r in self.al.open(ADMIN, yes)}, {"parcel": True, "shared": False})
        for u in (OWNER, ADMIN2):
            self.assertEqual([r["key"] for r in self.al.open(u, yes)], ["shared"])
            self.assertEqual([r["key"] for r in self.al.history(u, yes)], ["shared"])
        self.al.report(OWNER, {"m": [al("shared")]}, T + 5)   # the owner's list has no such parcel: it stays the admin's
        self.assertIsNotNone(self.row(ADMIN, "parcel"))
        self.al.report(OWNER, {"m": [al("parcel", personal=True), al("shared")]}, T + 6)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM alerts WHERE key='parcel'")["n"], 2)


class Prune(Base):
    def test_prune(self):
        now = time.time()
        self.al.report(OWNER, {"m": [al("lost")]}, now - (LOST_DAYS + 1) * 86400)
        self.al.report(OWNER, {"n": [al("old")]}, now - (KEEP_DAYS + 9) * 86400)
        self.al.report(OWNER, {"n": []}, now - (KEEP_DAYS + 1) * 86400)
        self.al.report(OWNER, {"n": [al("open")]}, now)
        self.al.prune(now)
        self.assertEqual(self.raw("lost")["resolved"], self.raw("lost")["last"])
        self.assertIsNone(self.raw("old"))
        self.assertIsNotNone(self.row(key="open"))


class Routes(Base):
    """The handler's part: roles, module access, limits, audit, who hears about it."""

    def call(self, user, method, path, body=None, q=None):
        test, sent = self, []
        mods = {"mm": {"id": "mm"}, "hidden": {"id": "hidden"}}
        self.published = getattr(self, "published", [])

        class H(AlertRoutes):
            app = types.SimpleNamespace(
                store=test.store, alerts=test.al,
                registry=types.SimpleNamespace(get=mods.get, can_use=lambda m, u: m["id"] != "hidden" or u["role"] == "owner"),
                events=types.SimpleNamespace(publish=lambda e, may: test.published.append((e, [u["username"] for u in (OWNER, ADMIN, GUEST) if may(u)]))))

            def _need(self, role="guest"):
                if ROLES.index(user["role"]) < ROLES.index(role):
                    raise HTTPError(403, "not allowed")
                return user

            def _json(self, code, data):
                sent.append(data)

            def _body(self, limit=0):
                return body
        r = H()._alerts_get(path, q or {}) if method == "GET" else H()._alerts_post(path)
        return NOT_MINE if r is NOT_MINE else sent[0]

    def test_guests_are_refused_everywhere(self):
        for m, p in (("GET", "/api/alerts"), ("POST", "/api/alerts/report"), ("POST", "/api/alerts/act")):
            with self.assertRaises(HTTPError) as e:
                self.call(GUEST, m, p, {"modules": {}})
            self.assertEqual(e.exception.code, 403)
        self.assertIs(self.call(GUEST, "GET", "/api/other"), NOT_MINE)
        self.assertIs(self.call(GUEST, "POST", "/api/alerts"), NOT_MINE)

    def test_module_access_decides(self):
        r = self.call(OWNER, "POST", "/api/alerts/report", {"modules": {"mm": [al()], "hidden": [al("h")], "gone": [al("z")]}})
        self.assertEqual([x["key"] for x in r["alerts"]], ["k", "h"], "a module that does not exist stores nothing")
        self.assertIsNone(self.raw("z"))
        self.assertEqual([x["key"] for x in self.call(ADMIN, "GET", "/api/alerts")["alerts"]], ["k"])
        self.assertEqual([x["key"] for x in self.call(ADMIN, "GET", "/api/alerts", q={"history": ["1"]})["alerts"]], ["k"])
        self.call(ADMIN, "POST", "/api/alerts/report", {"modules": {"hidden": []}})
        self.assertIsNone(self.raw("h")["resolved"], "no access: its report is ignored")
        with self.assertRaises(HTTPError) as e:
            self.call(ADMIN, "POST", "/api/alerts/act", {"ids": [self.raw("h")["id"]], "do": "ack"})
        self.assertEqual(e.exception.code, 404)

    def test_act_audits_and_tells_admins_only(self):
        self.call(OWNER, "POST", "/api/alerts/report", {"modules": {"mm": [al(), al("mine", personal=True)]}})
        self.published.clear()
        r = self.call(ADMIN, "POST", "/api/alerts/act", {"ids": [self.raw()["id"]], "do": "ack"})
        self.assertEqual(r["alerts"][0]["acked_by"], "a")
        self.assertEqual(self.published, [({"t": "alerts"}, ["o", "a"])])
        a = self.store.audit_list(1)[0]
        self.assertEqual((a["username"], a["action"], a["target"], a["detail"]), ("a", "alert", "title k", "acknowledged"))
        with self.assertRaises(HTTPError):   # someone else's personal alert
            self.call(ADMIN, "POST", "/api/alerts/act", {"ids": [self.raw("mine")["id"]], "do": "ack"})
        self.call(OWNER, "POST", "/api/alerts/act", {"ids": [self.raw("mine")["id"]], "do": "note", "text": "private"})
        a = self.store.audit_list(1)[0]   # every admin reads the audit log
        self.assertNotIn("mine", a["target"])
        self.assertNotIn("private", a["detail"])

    def test_bad_input(self):
        for body in ({}, {"modules": []}, {"modules": {"../x": []}}, {"modules": {f"m{i}": [] for i in range(400)}}):
            with self.assertRaises(HTTPError):
                self.call(OWNER, "POST", "/api/alerts/report", body)
        for ids in (None, [], ["1"], [True], [1] * 201, {"a": 1}):
            with self.assertRaises(HTTPError):
                self.call(OWNER, "POST", "/api/alerts/act", {"ids": ids, "do": "ack"})
        with self.assertRaises(HTTPError):
            self.call(OWNER, "GET", "/api/alerts", q={"history": ["1"], "limit": ["x"]})


if __name__ == "__main__":
    unittest.main()

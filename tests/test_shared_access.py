"""Guests asking for access (gateway/lab/access.py): who sees and decides what, limits, and that nothing is granted.
(Loads after test_gateway.py, which configures lab.config at import time.)  Run: python3 -m unittest tests.test_shared_access"""
import os
import shutil
import sys
import tempfile
import time
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "gateway"))

from lab import access  # noqa: E402
from lab.errors import HTTPError  # noqa: E402
from lab.login_api import NOT_MINE  # noqa: E402
from lab.store import Store  # noqa: E402

OWNER, ADMIN, G1, G2 = ({"username": n, "role": r} for n, r in (("o", "owner"), ("a", "admin"), ("g1", "guest"), ("g2", "guest")))


class Access(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="labaccess-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = Store(os.path.join(self.tmp, "lab.sqlite3"))
        for u in (OWNER, ADMIN, G1, G2):
            self.store.upsert_user(u["username"], "", "", ["x"], u["role"])
        self.published = []

    def call(self, u, path="/api/access", body=None):
        h = access.AccessRoutes()
        h.app = types.SimpleNamespace(store=self.store, events=types.SimpleNamespace(publish=lambda e, may: self.published.append((e, may))))
        h._need = lambda role="guest": u
        h._body = lambda: body
        h._json = lambda code, obj: obj
        r = h._access_get(path) if body is None else h._access_post(path)
        return r if r is NOT_MINE else r["requests"]

    def refused(self, code, *a):
        with self.assertRaises(HTTPError) as e:
            self.call(*a)
        self.assertEqual(e.exception.code, code)

    def test_round_trip_grants_nothing(self):
        r = self.call(G1, body={"text": "  films\n\u202eplease "})
        self.assertEqual([(x["username"], x["text"], x["status"]) for x in r], [("g1", "films please", "open")])
        self.assertEqual(self.call(G2), [], "a guest sees their own only")
        self.assertEqual(len(self.call(ADMIN)), 1)
        self.assertEqual(access.pending(self.store), 1)
        event, may = self.published[-1]
        self.assertEqual((event, [may(u) for u in (OWNER, ADMIN, G1, G2)]), ({"t": "access"}, [True, True, True, False]))
        path = f"/api/access/{r[0]['id']}"
        self.refused(403, ADMIN, path, {"do": "done"})
        self.refused(403, G1, path, {"do": "done"})
        self.refused(404, G2, path, {"do": "withdraw"})
        self.refused(403, OWNER, path, {"do": "withdraw"})
        self.refused(400, OWNER, path, {"do": "grant"})
        self.call(OWNER, path, {"do": "done", "reply": "look now"})
        mine = self.call(G1)[0]
        self.assertEqual((mine["status"], mine["reply"], mine["decided_by"]), ("done", "look now", "o"))
        self.refused(409, OWNER, path, {"do": "decline"})
        u = self.store.user("g1")
        self.assertEqual((u["role"], u["groups"]), ("guest", ["x"]))
        self.assertEqual([a["action"] for a in self.store.audit_list()], ["access-request"] * 2)

    def test_limits(self):
        for bad in ("", "a", None, " \n "):
            self.refused(400, G1, "/api/access", {"text": bad})
        self.refused(400, ADMIN, "/api/access", {"text": "everything"})
        for i in range(access.MAX_OPEN):
            r = self.call(G1, body={"text": "x" * 900})
        self.assertEqual(len(r[0]["text"]), 500)
        self.refused(429, G1, "/api/access", {"text": "one more"})
        self.call(G2, body={"text": "someone else still can"})
        for i in range(access.MAX_PER_DAY - access.MAX_OPEN):   # asking and withdrawing does not go round the limit
            self.call(G1, f"/api/access/{self.call(G1)[0]['id']}", {"do": "withdraw"})
            self.call(G1, body={"text": "again"})
        self.call(G1, f"/api/access/{self.call(G1)[0]['id']}", {"do": "withdraw"})
        self.refused(429, G1, "/api/access", {"text": "again"})

    def test_paths_prune_and_deleted_accounts(self):
        self.assertIs(self.call(G1, "/api/accessories"), NOT_MINE)
        self.assertIs(self.call(OWNER, "/api/access/1/x", {}), NOT_MINE)
        r = self.call(G1, body={"text": "old"})
        self.call(OWNER, f"/api/access/{r[0]['id']}", {"do": "decline"})
        self.call(G1, body={"text": "waits"})
        access.prune(self.store, time.time() + (access.KEEP_DAYS + 1) * 86400)
        self.assertEqual([x["text"] for x in self.call(OWNER)], ["waits"])
        self.store.delete_user("g1")
        self.assertEqual(self.call(OWNER), [])


if __name__ == "__main__":
    unittest.main()

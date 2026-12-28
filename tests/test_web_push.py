"""Web push (gateway/lab/push.py): the signature, where it may post, who gets it, what it says and to whom.
(Loads after test_gateway.py, which configures lab.config at import time.)  Run: python3 -m unittest tests.test_web_push"""
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "gateway"))

from lab import push  # noqa: E402
from lab.errors import HTTPError  # noqa: E402
from lab.login_api import NOT_MINE  # noqa: E402
from lab.store import Store  # noqa: E402

OWNER, OWNER2, ADMIN, GUEST = ({"username": n, "role": r} for n, r in (("o", "owner"), ("o2", "owner"), ("a", "admin"), ("g", "guest")))
FCM = "https://fcm.googleapis.com/fcm/send/abc:def"
unb64 = lambda s: base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))  # noqa: E731


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="labpush-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = Store(os.path.join(self.tmp, "lab.sqlite3"))
        for u in (OWNER, OWNER2, ADMIN, GUEST):
            self.store.upsert_user(u["username"], "", "", [], u["role"])
        self.key = os.path.join(self.tmp, "vapid.pem")
        self.push = push.Push(self.store, self.key)
        self.queued, self.posts, self.answer = [], [], (201, "")
        self.push.enqueue = self.queued.append

        def post(host, path, headers):
            self.posts.append((host, path, headers))
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer
        self.push._post = post

    def call(self, u, method, path, body=None, q=None, ua="Mozilla/5.0 (Linux; Android 16) Chrome/140 Mobile Safari/537.36"):
        h = push.PushRoutes()
        h.app = types.SimpleNamespace(store=self.store, push=self.push)
        h.headers = {"User-Agent": ua}

        def need(role="guest"):
            if ("guest", "admin", "owner").index(u["role"]) < ("guest", "admin", "owner").index(role):
                raise HTTPError(403, "not allowed")
            return u
        h._need, h._body, h._json = need, lambda: body or {}, lambda code, obj: obj
        return h._push_get(path, q or {}) if method == "GET" else h._push_post(path)

    def refused(self, code, *a, **kw):
        with self.assertRaises(HTTPError) as e:
            self.call(*a, **kw)
        self.assertEqual(e.exception.code, code)

    def on(self, u=OWNER, endpoint=FCM, **kw):
        return self.call(u, "POST", "/api/push", {"endpoint": endpoint}, **kw)["devices"][-1]


class Signature(Base):
    def test_token_verifies_with_the_public_key(self):
        pub = self.push.vapid.public()
        self.assertEqual(len(unb64(pub)), 65)
        self.assertEqual(unb64(pub)[0], 4)
        self.assertEqual(os.stat(self.key).st_mode & 0o777, 0o600)
        for origin in ("https://a.example", "https://b.example"):
            head, body, sig = self.push.vapid.token(origin).split(".")
            claims = json.loads(unb64(body))
            self.assertEqual((json.loads(unb64(head))["alg"], claims["aud"]), ("ES256", origin))
            self.assertTrue(3600 < claims["exp"] - time.time() <= 24 * 3600)
            self.assertNotIn("@", claims["sub"].replace("@example.com", ""), "no real address leaves by default")
            raw = unb64(sig)
            self.assertEqual(len(raw), 64)
            ints = b"".join(b"\x02" + bytes([len(x)]) + x for x in (v if v[0] < 128 else b"\0" + v for v in
                            (raw[i:i + 32].lstrip(b"\0") or b"\0" for i in (0, 32))))
            with open(f"{self.tmp}/sig", "wb") as f:
                f.write(b"\x30" + bytes([len(ints)]) + ints)
            subprocess.run(["openssl", "pkey", "-in", self.key, "-pubout", "-out", f"{self.tmp}/pub"], check=True)
            r = subprocess.run(["openssl", "dgst", "-sha256", "-verify", f"{self.tmp}/pub", "-signature", f"{self.tmp}/sig"],
                               input=f"{head}.{body}".encode(), capture_output=True, check=False)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.push.vapid.token("https://a.example"), self.push.vapid.token("https://a.example"), "reused while fresh")
        self.assertEqual(push.Vapid(self.key).public(), pub, "the key stays")

    def test_short_integers_are_padded(self):
        der = b"\x30\x07\x02\x01\x05\x02\x02\x00\xff"
        self.assertEqual(push.der_to_raw(der), b"\0" * 31 + b"\x05" + b"\0" * 31 + b"\xff")
        for bad in (b"", b"\x30\x02\x02\x00", b"\x31\x06\x02\x01\x05\x02\x01\x05", b"\x30\x26\x02\x21" + b"\x01" * 33 + b"\x02\x01\x01"):
            with self.assertRaises((ValueError, IndexError)):
                push.der_to_raw(bad)


class Addresses(Base):
    def test_only_the_known_push_services(self):
        for ok in (FCM, "https://updates.push.services.mozilla.com/wpush/v2/gAAA", "https://web.push.apple.com/QGx", "https://wns2-par02p.notify.windows.com/w/?token=a%2b"):
            push.check_endpoint(ok)
        for bad in (None, 5, "", "http://fcm.googleapis.com/x", "https://10.0.0.1/x", "https://localhost/x", "https://evil.example/fcm.googleapis.com",
                    "https://fcm.googleapis.com.evil.example/x", "https://fcm.googleapis.com@evil.example/x", "https://u:p@fcm.googleapis.com/x",
                    "https://fcm.googleapis.com:8443/x", "https://fcm.googleapis.com:x/", "https://a.b.notify.windows.com/x", "https://fcm.googleapis.com/a b",
                    "https://fcm.googleapis.com/\r\nX: y", "https://fcm.googleapis.com/" + "x" * 2000, "https://[::1]/x", "file:///etc/passwd"):
            self.refused(400, OWNER, "POST", "/api/push", {"endpoint": bad})
        self.assertEqual(self.store.q("SELECT * FROM push_devices"), [])


class Devices(Base):
    def test_owner_only(self):
        for u in (ADMIN, GUEST):
            for m, p in (("GET", "/api/push"), ("GET", "/api/push/text"), ("POST", "/api/push"), ("POST", "/api/push/1/test"), ("POST", "/api/push/1/remove")):
                self.refused(403, u, m, p, {"endpoint": FCM})
        self.assertIs(self.call(OWNER, "GET", "/api/pushy"), NOT_MINE)
        self.assertIs(self.call(OWNER, "POST", "/api/push/1/x"), NOT_MINE)

    def test_on_test_off(self):
        d = self.on()
        self.assertEqual(d["label"], "Chrome on Android")
        self.assertNotIn("endpoint", d, "the address is never handed out")
        self.assertEqual(self.on()["id"], d["id"], "twice is once")
        self.refused(404, OWNER2, "POST", f"/api/push/{d['id']}/test")
        self.refused(404, OWNER2, "POST", f"/api/push/{d['id']}/remove")
        self.call(OWNER, "POST", f"/api/push/{d['id']}/test")
        self.assertEqual(self.queued, [d["id"]])
        self.assertEqual(self.push.send(d["id"]), 201)
        host, path, headers = self.posts[0]
        self.assertEqual((host, path, headers["Content-Length"]), ("fcm.googleapis.com", "/fcm/send/abc:def", "0"))
        self.assertRegex(headers["Authorization"], r"^vapid t=[\w-]+\.[\w-]+\.[\w-]+, k=[\w-]+$")
        text = self.call(OWNER, "GET", "/api/push/text", q={"d": [d["hash"]]})
        self.assertIn("works", text["title"])
        self.assertIn("already answered", self.call(OWNER, "GET", "/api/push/text", q={"d": [d["hash"]]})["body"], "a test shows once")
        self.assertEqual(self.call(OWNER, "POST", f"/api/push/{d['id']}/remove")["devices"], [])
        self.assertEqual([a["action"] for a in self.store.audit_list()], ["push-off", "push-on"])

    def test_the_oldest_device_goes(self):
        for i in range(push.MAX_DEVICES + 2):
            self.on(endpoint=f"{FCM}{i}")
        self.assertEqual(len(self.call(OWNER, "GET", "/api/push")["devices"]), push.MAX_DEVICES)

    def test_a_browser_belongs_to_who_turned_it_on_last(self):
        self.on()
        self.on(OWNER2)
        self.assertEqual(self.call(OWNER, "GET", "/api/push")["devices"], [])

    def test_only_active_owners_are_woken(self):
        a, b = self.on(), self.on(OWNER2, FCM + "2")
        self.push.approval_asked()
        self.assertEqual(self.queued, [a["id"], b["id"]])
        self.queued.clear()
        self.store.set_role("o2", "admin")
        self.store.update_user("o", disabled=True)
        self.push.approval_asked()
        self.assertEqual(self.queued, [])
        self.store.delete_user("o")
        self.assertEqual(len(self.store.q("SELECT * FROM push_devices")), 1)

    def test_answers_of_the_service(self):
        d = self.on()
        for answer, want in (((500, "oops"), "answered 500"), (OSError("no route"), "OSError"), ((201, ""), None)):
            self.answer = answer
            self.push.send(d["id"])
            err = self.call(OWNER, "GET", "/api/push")["devices"][0]["error"]
            self.assertTrue(err is None if want is None else want in err, err)
        self.answer = (410, "gone")
        self.push.send(d["id"])
        self.assertEqual(self.call(OWNER, "GET", "/api/push")["devices"], [])
        self.assertIsNone(self.push.send(d["id"]))

    def test_text_names_the_newest_request(self):
        rows = [{"requester": "kari", "label": "reboot proxy", "created": 1}, {"requester": "ola", "label": "stop media", "created": 2}]
        self.store.approvals = lambda status=None: rows
        t = self.call(OWNER, "GET", "/api/push/text")
        self.assertEqual((t["title"], t["body"], t["url"]), ("ola asks for approval", "stop media\n+ 1 more waiting", "/?approvals=1"))


if __name__ == "__main__":
    unittest.main()

"""Tests for the authentik connector against a fake Authentik API (recorded answer shapes of the v3 API, fictional data).
Nothing here talks to a real Authentik. Run: python3 -m unittest discover -s connectors/authentik"""
import http.client
import importlib.util
import json
import logging
import os
import secrets
import sys
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "sdk", "python"))
import labauth  # noqa: E402

TMP = tempfile.mkdtemp(prefix="aktest-")
with open(os.path.join(TMP, "authentik.key"), "w") as f:
    f.write(secrets.token_hex(32))
os.environ.update(LAB_KEY_FILE=os.path.join(TMP, "authentik.key"), CONNECTOR_ID="authentik")
spec = importlib.util.spec_from_file_location("ak_connector", os.path.join(HERE, "connector.py"))
C = importlib.util.module_from_spec(spec)
spec.loader.exec_module(C)
C.log.setLevel(logging.ERROR)  # refusals are logged as warnings: expected here

TOKEN = "TOKEN-lab-gateway-SECRET"
G_ADMINS, G_HOMELAB, G_CHILD, G_SUCHILD = (f"00000000-0000-4000-8000-00000000000{i}" for i in (1, 2, 3, 4))
G_ROLES, G_MEDIA, G_KNIT = (f"00000000-0000-4000-8000-00000000000{i}" for i in (5, 6, 7))
A_MEDIA, A_LAB, A_WIKI = (f"00000000-0000-4000-9000-00000000000{i}" for i in (1, 2, 3))
B_MEDIA, B_KNIT, B_WIKI, B_USER = (f"00000000-0000-4000-a000-00000000000{i}" for i in (1, 2, 3, 4))
STAGE = "00000000-0000-4000-b000-000000000001"


def user(pk, username, groups=(), **kw):
    base = {"pk": pk, "username": username, "name": username.title(), "is_active": True, "last_login": None,
            "is_superuser": False, "groups": list(groups), "groups_obj": [], "roles": [], "email": f"{username}@example.com",
            "avatar": "", "attributes": {}, "uid": f"uid-{pk}", "path": "users", "type": "internal", "uuid": f"u-{pk}"}
    base.update(kw)
    return base


def group(pk, name, **kw):
    base = {"pk": pk, "num_pk": len(pk), "name": name, "is_superuser": False, "parents": [], "parents_obj": [],
            "users": [], "attributes": {}, "roles": [], "roles_obj": [], "children": [], "children_obj": []}
    base.update(kw)
    return base


def fixture():
    return {
        "users": {
            1: user(1, "akadmin", [G_ADMINS], is_superuser=True),
            4: user(4, "lab-gateway", type="service_account", path="goauthentik.io/service-accounts", email=""),
            5: user(5, "ak-outpost-embedded", type="internal_service_account", email=""),
            6: user(6, "alice", [G_MEDIA]),
            7: user(7, "bob", [G_HOMELAB, G_MEDIA]),
            8: user(8, "carol", roles=["00000000-0000-4000-c000-000000000001"]),
            9: user(9, "Dave"),
            10: user(10, "erin", email=""),
        },
        "groups": {
            G_ADMINS: group(G_ADMINS, "authentik Admins", is_superuser=True, users=[1]),
            G_HOMELAB: group(G_HOMELAB, "homelab-admins", users=[7]),
            G_CHILD: group(G_CHILD, "homelab-ops", parents=[G_HOMELAB]),
            G_SUCHILD: group(G_SUCHILD, "admins-junior", parents=[G_ADMINS]),
            G_ROLES: group(G_ROLES, "lab-gateway-role", roles=["00000000-0000-4000-c000-000000000002"], users=[4]),
            G_MEDIA: group(G_MEDIA, "media-users", users=[6, 7]),
            G_KNIT: group(G_KNIT, "knit-users"),
        },
        "providers": [
            {"pk": 1, "name": "media", "component": "ak-provider-oauth2-form", "verbose_name": "OAuth2/OpenID Provider",
             "assigned_application_slug": "media", "assigned_application_name": "Media", "client_secret": "NOPE"},
            {"pk": 2, "name": "lab", "component": "ak-provider-oauth2-form", "verbose_name": "OAuth2/OpenID Provider",
             "assigned_application_slug": "lab", "assigned_application_name": "Lab"},
            {"pk": 3, "name": "wiki", "component": "ak-provider-proxy-form", "verbose_name": "Proxy Provider",
             "assigned_application_slug": "wiki", "assigned_application_name": "Wiki"},
            {"pk": 4, "name": "orphan", "component": "ak-provider-ldap-form", "verbose_name": "LDAP Provider",
             "assigned_application_slug": None},
        ],
        "apps": {
            "media": {"pk": A_MEDIA, "slug": "media", "name": "Media", "provider": 1, "group": "",
                      "provider_obj": {"pk": 1, "name": "media", "component": "ak-provider-oauth2-form",
                                       "verbose_name": "OAuth2/OpenID Provider", "client_secret": "NOPE"},
                      "launch_url": "https://media.example.com/", "meta_launch_url": "", "policy_engine_mode": "any"},
            "lab": {"pk": A_LAB, "slug": "lab", "name": "Lab", "provider": 2, "group": "",
                    "provider_obj": {"pk": 2, "name": "lab"}, "policy_engine_mode": "any"},
            "wiki": {"pk": A_WIKI, "slug": "wiki", "name": "Wiki", "provider": 3, "group": "",
                     "provider_obj": {"pk": 3, "name": "wiki"}, "policy_engine_mode": "any"},
        },
        "bindings": {
            B_MEDIA: {"pk": B_MEDIA, "target": A_MEDIA, "group": G_MEDIA, "user": None, "policy": None, "order": 0},
            B_KNIT: {"pk": B_KNIT, "target": A_MEDIA, "group": G_KNIT, "user": None, "policy": None, "order": 10},
            B_WIKI: {"pk": B_WIKI, "target": A_WIKI, "group": G_KNIT, "user": None, "policy": None, "order": 0},
            B_USER: {"pk": B_USER, "target": A_WIKI, "group": None, "user": 6, "policy": None, "order": 5},
        },
        "events": [{"pk": f"e{i}", "action": a, "user": {"pk": 6, "username": "alice"}, "client_ip": "192.0.2.10",
                    "created": "2026-11-27T10:00:00Z", "context": {}} for i, a in enumerate(("login", "login_failed", "logout"))],
    }


class FakeAuthentik(BaseHTTPRequestHandler):
    """Authentik's v3 API, just the parts the connector uses. Answers follow the real shapes (pagination, 204s)."""
    state = fixture()
    calls = []
    redirect = False

    def log_message(self, *a):
        pass

    def _send(self, code, obj=None, headers=None):
        raw = json.dumps(obj).encode() if obj is not None else b""
        self.send_response(code)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    @staticmethod
    def page(items, q):
        size, page = int(q.get("page_size", 20)), int(q.get("page", 1))
        chunk = items[(page - 1) * size: page * size]
        more = page * size < len(items)
        return {"pagination": {"next": page + 1 if more else 0, "previous": page - 1, "count": len(items),
                               "current": page, "total_pages": -(-len(items) // size)}, "results": chunk}

    def handle_any(self, method):
        url = urllib.parse.urlsplit(self.path)
        path, q = url.path, dict(urllib.parse.parse_qsl(url.query))
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n)) if n else None
        auth = self.headers.get("Authorization")
        FakeAuthentik.calls.append((method, path, q, body, auth))
        st = FakeAuthentik.state
        if path == "/-/health/live/":
            return self._send(204)
        if auth != f"Bearer {TOKEN}" and auth != "Bearer SUPER":
            return self._send(403, {"detail": "Authentication credentials were not provided."})
        if FakeAuthentik.redirect:
            return self._send(302, None, {"Location": "http://203.0.113.66/steal"})
        if path == "/api/v3/core/users/me/":
            me = st["users"][4] if auth == f"Bearer {TOKEN}" else dict(st["users"][1])
            return self._send(200, {"user": me, "original": None})
        if path == "/api/v3/core/users/" and method == "GET":
            return self._send(200, self.page(sorted(st["users"].values(), key=lambda u: u["username"]), q))
        if path == "/api/v3/core/users/" and method == "POST":
            pk = max(st["users"]) + 1
            st["users"][pk] = user(pk, body["username"], body.get("groups") or [], name=body["name"], email=body["email"])
            return self._send(201, st["users"][pk])
        parts = path.strip("/").split("/")
        if parts[:4] == ["api", "v3", "core", "users"] and len(parts) >= 5:
            u = st["users"].get(int(parts[4]))
            if not u:
                return self._send(404, {"detail": "Not found."})
            if len(parts) == 5 and method == "GET":
                return self._send(200, u)
            if len(parts) == 5 and method == "PATCH":
                u.update(body)
                return self._send(200, u)
            if len(parts) == 5 and method == "DELETE":
                del st["users"][u["pk"]]
                return self._send(204)
            if parts[5] == "recovery":
                return self._send(200, {"link": f"https://sso.example.com/recovery/?token=TOK{u['pk']}"})
            if parts[5] == "recovery_email":
                return self._send(204)
            if parts[5] == "set_password":
                return self._send(204)
        if path == "/api/v3/core/groups/" and method == "GET":
            gs = sorted(st["groups"].values(), key=lambda g: g["name"])
            if q.get("name"):
                gs = [g for g in gs if g["name"] == q["name"]]
            return self._send(200, self.page(gs, q))
        if path == "/api/v3/core/groups/" and method == "POST":
            pk = f"00000000-0000-4000-8000-0000000000{len(st['groups']) + 10:02d}"
            st["groups"][pk] = group(pk, body["name"], is_superuser=body.get("is_superuser", False))
            return self._send(201, st["groups"][pk])
        if parts[:4] == ["api", "v3", "core", "groups"] and len(parts) >= 5:
            g = st["groups"].get(parts[4])
            if not g:
                return self._send(404, {"detail": "Not found."})
            if len(parts) == 5:
                return self._send(200, g)
            if parts[5] == "add_user":
                g["users"].append(body["pk"])
                return self._send(204)
            if parts[5] == "remove_user":
                g["users"].remove(body["pk"])
                return self._send(204)
        if path == "/api/v3/core/applications/" and method == "GET":
            return self._send(200, self.page([], q))  # only the apps the CALLER may open: none for this account
        if parts[:4] == ["api", "v3", "core", "applications"] and len(parts) == 5:
            a = st["apps"].get(parts[4])
            return self._send(200, a) if a else self._send(404, {"detail": "Not found."})
        if path == "/api/v3/providers/all/":
            return self._send(200, self.page(st["providers"], q))
        if path == "/api/v3/policies/bindings/" and method == "GET":
            bs = [b for b in st["bindings"].values() if not q.get("target") or b["target"] == q["target"]]
            return self._send(200, self.page(bs, q))
        if path == "/api/v3/policies/bindings/" and method == "POST":
            pk = f"00000000-0000-4000-a000-0000000000{len(st['bindings']) + 10:02d}"
            st["bindings"][pk] = dict(body, pk=pk, user=None, policy=None)
            return self._send(201, st["bindings"][pk])
        if parts[:4] == ["api", "v3", "policies", "bindings"] and len(parts) == 5:
            b = st["bindings"].get(parts[4])
            if not b:
                return self._send(404, {"detail": "Not found."})
            if method == "DELETE":
                del st["bindings"][parts[4]]
                return self._send(204)
            return self._send(200, b)
        if path == "/api/v3/events/events/":
            return self._send(200, self.page(st["events"], q))
        return self._send(404, {"detail": "Not found."})

    def do_GET(self):
        self.handle_any("GET")

    def do_POST(self):
        self.handle_any("POST")

    def do_PATCH(self):
        self.handle_any("PATCH")

    def do_DELETE(self):
        self.handle_any("DELETE")


AK_SRV = ThreadingHTTPServer(("127.0.0.1", 0), FakeAuthentik)
threading.Thread(target=AK_SRV.serve_forever, daemon=True).start()
AK_URL = f"http://127.0.0.1:{AK_SRV.server_address[1]}"
VALUES = {"url": AK_URL + "/", "token": TOKEN, "verify_tls": True, "protected_users": ["dave"],
          "protected_groups": ["Homelab-Admins"], "protected_apps": ["lab"], "recovery_email_stage": "", "recovery_hours": 24}


def configure(**over):
    C.CONF.set({"id": "authentik", "ready": True, "values": dict(VALUES, **over), "uses": {}})


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = C.PooledHTTPServer(("127.0.0.1", 0), C.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        FakeAuthentik.state = fixture()
        FakeAuthentik.calls = []
        FakeAuthentik.redirect = False
        configure()

    def req(self, method, path, role="owner", approved=None, body=None, raw=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=10)
        h = {"Content-Type": "application/json"}
        if role:
            claims = {"u": {"owner": "owner1", "admin": "admin1", "guest": "guest1"}[role], "r": role, "g": [], "m": "authentik"}
            if approved:
                claims["a"] = approved
            h[labauth.HEADER] = labauth.sign(C.KEY, claims)
        conn.request(method, path, body=raw if raw is not None else (json.dumps(body) if body is not None else None), headers=h)
        r = conn.getresponse()
        text = r.read()
        conn.close()
        self.assertNotIn(TOKEN, text.decode())  # never, in any answer
        return r.status, json.loads(text or b"{}")

    def upstream(self, method=None, prefix=""):
        return [c for c in FakeAuthentik.calls if (method is None or c[0] == method) and c[1].startswith(prefix)]

    def writes(self):
        return [c for c in FakeAuthentik.calls if c[0] != "GET"]


class Reads(Base):
    def test_users_are_marked_with_why_they_are_protected(self):
        code, d = self.req("GET", "/api/v3/core/users/?page_size=300&ordering=username", "admin")
        self.assertEqual(code, 200)
        why = {u["username"]: u["lab_protected"] for u in d["results"]}
        self.assertEqual(why, {"akadmin": "superuser", "lab-gateway": "lab's own service account",
                               "ak-outpost-embedded": "service account", "alice": None, "bob": None,
                               "carol": "holds RBAC roles", "Dave": "on the protect list", "erin": None})
        # the token went upstream, the page size was passed on
        self.assertTrue(all(c[4] == f"Bearer {TOKEN}" for c in FakeAuthentik.calls))
        self.assertEqual(self.upstream("GET", "/api/v3/core/users/")[0][2]["page_size"], "300")

    def test_groups_are_marked_including_inheritance(self):
        code, d = self.req("GET", "/api/v3/core/groups/?page_size=300&include_users=false")
        self.assertEqual(code, 200)
        why = {g["name"]: g["lab_protected"] for g in d["results"]}
        self.assertEqual(why["authentik Admins"], "superuser group")
        self.assertEqual(why["homelab-admins"], "on the protect list")  # case-insensitive
        self.assertEqual(why["homelab-ops"], "on the protect list (inherits from homelab-admins)")
        self.assertEqual(why["admins-junior"], "superuser group (inherits from authentik Admins)")
        self.assertEqual(why["lab-gateway-role"], "carries RBAC roles")
        self.assertIsNone(why["media-users"])
        self.assertIsNone(why["knit-users"])

    def test_one_user_one_group_one_app(self):
        self.assertEqual(self.req("GET", "/api/v3/core/users/1/")[1]["lab_protected"], "superuser")
        self.assertIsNone(self.req("GET", "/api/v3/core/users/6/")[1]["lab_protected"])
        self.assertEqual(self.req("GET", f"/api/v3/core/groups/{G_CHILD}/")[1]["lab_protected"],
                         "on the protect list (inherits from homelab-admins)")
        self.assertEqual(self.req("GET", "/api/v3/core/applications/media/")[1]["slug"], "media")  # the wizard's check
        self.assertEqual(self.req("GET", "/api/v3/core/applications/nope/")[0], 404)  # upstream status kept

    def test_query_allow_list(self):
        self.assertEqual(self.req("GET", "/api/v3/core/users/?is_superuser=true")[0], 400)
        self.assertEqual(self.req("GET", "/api/v3/core/users/?page_size=abc")[0], 400)
        self.req("GET", "/api/v3/core/users/?page_size=99999")
        self.assertEqual([c for c in self.upstream("GET") if c[1] == "/api/v3/core/users/"][-1][2]["page_size"], "500")
        self.assertEqual(self.req("GET", "/api/v3/core/users/0/")[0], 404)
        self.assertEqual(self.req("GET", "/api/v3/core/users/me/")[0], 404)
        self.assertEqual(self.req("GET", "/api/v3/core/tokens/")[0], 404)
        self.assertEqual(self.req("GET", "/api/v3/providers/oauth2/1/")[0], 404)  # client secrets live there

    def test_events_and_bindings(self):
        code, d = self.req("GET", "/api/v3/events/events/?page_size=60&ordering=-created", "admin")
        self.assertEqual((code, [e["action"] for e in d["results"]]), (200, ["login", "login_failed", "logout"]))
        code, d = self.req("GET", "/api/v3/policies/bindings/?page_size=500")
        self.assertEqual(len(d["results"]), 4)

    def test_apps_with_providers_without_secrets(self):
        code, d = self.req("GET", "/api/lab/apps", "admin")
        self.assertEqual(code, 200)
        self.assertEqual([a["slug"] for a in d["apps"]], ["lab", "media", "wiki"])
        self.assertEqual({a["slug"]: a["lab_protected"] for a in d["apps"]}, {"lab": "on the protect list", "media": None, "wiki": None})
        self.assertEqual(len(d["providers"]), 4)
        self.assertNotIn("NOPE", json.dumps(d))
        n = len(FakeAuthentik.calls)
        self.req("GET", "/api/lab/apps")
        self.assertEqual(len(FakeAuthentik.calls), n)  # 10 min cache

    def test_status(self):
        code, d = self.req("GET", "/api/lab/status", "admin")
        self.assertEqual(code, 200)
        self.assertEqual((d["self"], d["email_recovery"], d["deletes"]), (4, False, False))
        self.assertEqual(d["protected"], {"users": ["dave"], "groups": ["homelab-admins"], "apps": ["lab"]})

    def test_who_may_read(self):
        self.assertEqual(self.req("GET", "/api/v3/core/users/", role=None)[0], 401)
        self.assertEqual(self.req("GET", "/api/v3/core/users/", role="guest")[0], 401)
        conn = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=10)
        bad = labauth.sign(b"x" * 32, {"u": "owner1", "r": "owner", "m": "authentik"})
        conn.request("GET", "/api/v3/core/users/", headers={labauth.HEADER: bad})
        self.assertEqual(conn.getresponse().status, 401)
        conn.close()

    def test_needs_setup_and_health(self):
        self.assertEqual(self.req("GET", "/healthz", role=None)[0], 200)
        C.CONF.set({"id": "authentik", "ready": False, "missing": ["token"], "values": {"url": AK_URL}, "uses": {}})
        code, d = self.req("GET", "/api/v3/core/users/")
        self.assertEqual(code, 503)
        self.assertIn("needs setup", d["error"])
        self.assertEqual(self.req("GET", "/healthz", role=None)[0], 503)

    def test_redirects_are_not_followed(self):
        FakeAuthentik.redirect = True
        code, _ = self.req("GET", "/api/v3/events/events/")
        self.assertEqual(code, 502)
        self.assertFalse([c for c in FakeAuthentik.calls if "steal" in c[1]])


class Writes(Base):
    def test_create_user(self):
        code, u = self.req("POST", "/api/v3/core/users/", body={"username": "frank", "name": "Frank F",
                                                                "email": "frank@example.com", "groups": [G_MEDIA]})
        self.assertEqual(code, 200, u)
        (post,) = self.upstream("POST", "/api/v3/core/users/")
        self.assertEqual(post[3], {"username": "frank", "name": "Frank F", "email": "frank@example.com", "groups": [G_MEDIA],
                                   "is_active": True, "type": "internal", "path": "users"})
        self.assertIsNone(u["lab_protected"])

    def test_create_user_refusals(self):
        for body, code in (({"username": "x", "type": "service_account"}, 400),
                           ({"username": "x", "is_superuser": True}, 400),
                           ({"username": "x", "groups": [G_ADMINS]}, 403),
                           ({"username": "x", "groups": [G_SUCHILD]}, 403),
                           ({"username": "x", "groups": [G_HOMELAB]}, 403),
                           ({"username": "x", "groups": [G_ROLES]}, 403),
                           ({"username": "DAVE"}, 403),
                           ({"username": "bad name"}, 400),
                           ({"name": "no username"}, 400)):
            self.assertEqual(self.req("POST", "/api/v3/core/users/", body=body)[0], code, body)
        self.assertEqual(self.writes(), [])

    def test_deactivate_and_edit(self):
        code, u = self.req("PATCH", "/api/v3/core/users/6/", body={"is_active": False})
        self.assertEqual((code, u["is_active"]), (200, False))
        self.assertEqual(self.writes()[-1][:4], ("PATCH", "/api/v3/core/users/6/", {}, {"is_active": False}))
        self.assertEqual(self.req("PATCH", "/api/v3/core/users/6/", body={"name": "Alice B", "email": "ab@example.com"})[0], 200)
        self.assertEqual(self.req("PATCH", "/api/v3/core/users/6/", body={"is_active": "no"})[0], 400)
        self.assertEqual(self.req("PATCH", "/api/v3/core/users/6/", body={"type": "service_account"})[0], 400)
        self.assertEqual(self.req("PATCH", "/api/v3/core/users/6/", body={"path": "x", "is_active": True})[0], 400)
        self.assertEqual(self.req("PATCH", "/api/v3/core/users/6/", body={})[0], 400)

    def test_protected_users_cant_be_touched_even_by_the_owner(self):
        for pk, why in ((1, "superuser"), (4, "lab's own service account"), (5, "service account"),
                        (8, "holds RBAC roles"), (9, "on the protect list")):
            for method, path, body in (("PATCH", f"/api/v3/core/users/{pk}/", {"is_active": False}),
                                       ("POST", f"/api/v3/core/users/{pk}/recovery/", {}),
                                       ("POST", f"/api/v3/core/users/{pk}/set_password/", {"password": "x" * 16}),
                                       ("POST", f"/api/v3/core/groups/{G_MEDIA}/add_user/", {"pk": pk}),
                                       ("POST", f"/api/v3/core/groups/{G_MEDIA}/remove_user/", {"pk": pk})):
                code, d = self.req(method, path, body=body)
                self.assertEqual(code, 403, (pk, path))
                self.assertIn(why, d["error"])
        self.assertEqual(self.writes(), [])

    def test_membership(self):
        self.assertEqual(self.req("POST", f"/api/v3/core/groups/{G_KNIT}/add_user/", body={"pk": 6})[0], 200)
        self.assertEqual(self.req("POST", f"/api/v3/core/groups/{G_MEDIA}/remove_user/", body={"pk": 7})[0], 200)
        self.assertEqual([c[:4] for c in self.writes()],
                         [("POST", f"/api/v3/core/groups/{G_KNIT}/add_user/", {}, {"pk": 6}),
                          ("POST", f"/api/v3/core/groups/{G_MEDIA}/remove_user/", {}, {"pk": 7})])
        # the cached list was dropped: the next read shows the change
        code, d = self.req("GET", f"/api/v3/core/groups/{G_KNIT}/")
        self.assertEqual(d["users"], [6])

    def test_protected_groups_cant_be_changed(self):
        for g in (G_ADMINS, G_SUCHILD, G_HOMELAB, G_CHILD, G_ROLES):
            for verb in ("add_user", "remove_user"):
                code, d = self.req("POST", f"/api/v3/core/groups/{g}/{verb}/", body={"pk": 6})
                self.assertEqual(code, 403, (g, verb))
        self.assertEqual(self.req("POST", "/api/v3/core/groups/not-a-uuid/add_user/", body={"pk": 6})[0], 400)
        self.assertEqual(self.req("POST", f"/api/v3/core/groups/{G_KNIT}/add_user/", body={"pk": "6"})[0], 400)
        self.assertEqual(self.req("POST", f"/api/v3/core/groups/{G_KNIT}/add_user/", body={"pk": True})[0], 400)
        self.assertEqual(self.writes(), [])

    def test_a_group_whose_parent_lab_cant_see_is_protected(self):
        FakeAuthentik.state["groups"][G_KNIT]["parents"] = ["00000000-0000-4000-8000-000000000099"]
        code, d = self.req("POST", f"/api/v3/core/groups/{G_KNIT}/add_user/", body={"pk": 6})
        self.assertEqual(code, 403)
        self.assertIn("can't see", d["error"])

    def test_old_single_parent_field(self):
        g = FakeAuthentik.state["groups"][G_KNIT]
        del g["parents"]
        g["parent"] = G_ADMINS
        self.assertEqual(self.req("POST", f"/api/v3/core/groups/{G_KNIT}/add_user/", body={"pk": 6})[0], 403)

    def test_create_group(self):
        code, g = self.req("POST", "/api/v3/core/groups/", body={"name": "garden-users"})
        self.assertEqual(code, 200)
        self.assertEqual(self.writes()[-1][3], {"name": "garden-users", "is_superuser": False})
        self.assertIsNone(g["lab_protected"])
        self.assertEqual(self.req("POST", "/api/v3/core/groups/", body={"name": "x", "is_superuser": True})[0], 400)
        self.assertEqual(self.req("POST", "/api/v3/core/groups/", body={"name": "x", "parents": [G_ADMINS]})[0], 400)
        self.assertEqual(self.req("POST", "/api/v3/core/groups/", body={"name": "HOMELAB-ADMINS"})[0], 403)
        self.assertEqual(self.req("POST", "/api/v3/core/groups/", body={"name": "bad/name"})[0], 400)
        self.assertEqual(len(self.writes()), 1)

    def test_recovery_link(self):
        code, d = self.req("POST", "/api/v3/core/users/6/recovery/", body={})
        self.assertEqual((code, d), (200, {"link": "https://sso.example.com/recovery/?token=TOK6", "hours": 24}))
        self.assertEqual(self.writes()[-1][3], {"token_duration": "hours=24"})
        self.assertEqual(self.req("POST", "/api/v3/core/users/6/recovery/", body={"token_duration": "days=365"})[0], 400)

    def test_recovery_email(self):
        code, d = self.req("POST", "/api/v3/core/users/6/recovery_email/", body={})
        self.assertEqual(code, 409)
        self.assertIn("no recovery e-mail stage", d["error"])
        configure(recovery_email_stage=STAGE.upper(), recovery_hours=6)
        code, d = self.req("POST", "/api/v3/core/users/6/recovery_email/", body={})
        self.assertEqual((code, d), (200, {"sent": True, "to": "alice@example.com", "hours": 6}))
        self.assertEqual(self.writes()[-1][3], {"email_stage": STAGE, "token_duration": "hours=6"})
        self.assertEqual(self.req("POST", "/api/v3/core/users/10/recovery_email/", body={})[0], 409)  # no address
        self.assertEqual(self.req("POST", "/api/v3/core/users/1/recovery_email/", body={})[0], 403)

    def test_set_password(self):
        self.assertEqual(self.req("POST", "/api/v3/core/users/6/set_password/", body={"password": "short"})[0], 400)
        self.assertEqual(self.req("POST", "/api/v3/core/users/6/set_password/", body={"password": "a-long-enough-pass"})[0], 200)
        self.assertEqual(self.writes()[-1][3], {"password": "a-long-enough-pass"})

    def test_no_deletes(self):
        for path in ("/api/v3/core/users/6/", f"/api/v3/core/groups/{G_KNIT}/"):
            self.assertEqual(self.req("DELETE", path)[0], 405)
        self.assertEqual(self.req("PUT", "/api/v3/core/users/6/", body={})[0], 405)
        self.assertEqual(self.req("PATCH", f"/api/v3/core/groups/{G_KNIT}/", body={"is_superuser": True})[0], 405)
        self.assertEqual(self.writes(), [])

    def test_no_query_on_writes(self):
        self.assertEqual(self.req("POST", "/api/v3/core/users/6/recovery/?token_duration=days%3D9", body={})[0], 400)

    def test_grant_and_revoke(self):
        code, b = self.req("POST", "/api/v3/policies/bindings/", body={"target": A_WIKI, "group": G_MEDIA})
        self.assertEqual(code, 200, b)
        self.assertEqual(self.writes()[-1][3], {"target": A_WIKI, "group": G_MEDIA, "order": 15, "enabled": True,
                                                "negate": False, "timeout": 30})
        self.assertEqual(self.req("POST", "/api/v3/policies/bindings/", body={"target": A_WIKI, "group": G_MEDIA})[0], 409)
        self.assertEqual(self.req("DELETE", f"/api/v3/policies/bindings/{B_KNIT}/")[0], 200)
        self.assertEqual(self.writes()[-1][:2], ("DELETE", f"/api/v3/policies/bindings/{B_KNIT}/"))

    def test_grant_and_revoke_refusals(self):
        self.assertEqual(self.req("POST", "/api/v3/policies/bindings/", body={"target": A_LAB, "group": G_MEDIA})[0], 403)
        self.assertEqual(self.req("POST", "/api/v3/policies/bindings/", body={"target": A_MEDIA, "group": G_HOMELAB})[0], 403)
        self.assertEqual(self.req("POST", "/api/v3/policies/bindings/", body={"target": A_MEDIA, "group": G_ADMINS})[0], 403)
        self.assertEqual(self.req("POST", "/api/v3/policies/bindings/", body={"target": A_MEDIA, "user": 6})[0], 400)
        self.assertEqual(self.req("POST", "/api/v3/policies/bindings/",
                                  body={"target": "00000000-0000-4000-9000-000000000099", "group": G_MEDIA})[0], 404)
        self.assertEqual(self.req("DELETE", f"/api/v3/policies/bindings/{B_USER}/")[0], 403)  # a user binding
        code, d = self.req("DELETE", f"/api/v3/policies/bindings/{B_WIKI}/")  # wiki's last group binding... not last:
        self.assertEqual(code, 200, d)                                         # the user binding stays
        del FakeAuthentik.state["bindings"][B_USER]
        FakeAuthentik.state["bindings"][B_WIKI] = {"pk": B_WIKI, "target": A_WIKI, "group": G_KNIT, "user": None,
                                                   "policy": None, "order": 0}
        code, d = self.req("DELETE", f"/api/v3/policies/bindings/{B_WIKI}/")
        self.assertEqual(code, 409)
        self.assertIn("every Authentik user", d["error"])

    def test_only_the_owner_or_an_approved_request(self):
        self.assertEqual(self.req("PATCH", "/api/v3/core/users/6/", "admin", body={"is_active": False})[0], 403)
        self.assertEqual(self.req("PATCH", "/api/v3/core/users/6/", "guest", body={"is_active": False})[0], 403)
        self.assertEqual(self.req("PATCH", "/api/v3/core/users/6/", None, body={"is_active": False})[0], 401)
        self.assertEqual(self.writes(), [])
        self.assertEqual(self.req("PATCH", "/api/v3/core/users/6/", "admin", approved="owner1", body={"is_active": False})[0], 200)
        # protected stays protected with an approval, and an approved request never carries a password
        self.assertEqual(self.req("PATCH", "/api/v3/core/users/1/", "admin", approved="owner1", body={"is_active": False})[0], 403)
        code, d = self.req("POST", "/api/v3/core/users/6/set_password/", "admin", approved="owner1", body={"password": "x" * 16})
        self.assertEqual(code, 400)
        self.assertEqual(len(self.writes()), 1)

    def test_bad_bodies(self):
        self.assertEqual(self.req("POST", "/api/v3/core/groups/", raw="[1]")[0], 400)
        self.assertEqual(self.req("POST", "/api/v3/core/groups/", raw="nope")[0], 400)
        self.assertEqual(self.req("POST", "/api/v3/core/groups/", raw="x" * 20000)[0], 413)

    def test_upstream_errors_are_passed_on_without_secrets(self):
        configure(token="WRONG")
        code, d = self.req("POST", "/api/v3/core/groups/", body={"name": "x"})
        self.assertEqual(code, 403)
        self.assertNotIn("WRONG", json.dumps(d))


class Validate(Base):
    def test_candidate_values(self):
        code, d = self.req("POST", "/api/_validate", body={"values": {"url": AK_URL, "token": TOKEN}})
        self.assertEqual((code, d), (200, {"ok": True, "detail": "signed in as lab-gateway"}))
        code, d = self.req("POST", "/api/_validate", body={"values": {"url": AK_URL, "token": "SUPER"}})
        self.assertTrue(d["ok"])
        self.assertIn("SUPERUSER", d["detail"])
        code, d = self.req("POST", "/api/_validate", body={"values": {"url": AK_URL, "token": "bad"}})
        self.assertEqual(d, {"ok": False, "error": "the token was refused"})
        code, d = self.req("POST", "/api/_validate", body={"values": {"url": AK_URL, "token": TOKEN, "recovery_email_stage": "x"}})
        self.assertFalse(d["ok"])
        code, d = self.req("POST", "/api/_validate", body={"values": {"url": "http://127.0.0.1:9", "token": TOKEN}})
        self.assertFalse(d["ok"])
        self.assertEqual(self.req("POST", "/api/_validate", "admin", body={"values": {}})[0], 403)

    def test_protect_lists_from_config(self):
        configure(protected_users=[], protected_groups=[], protected_apps=[])
        code, d = self.req("GET", "/api/v3/core/users/9/")
        self.assertIsNone(d["lab_protected"])
        # the built-in rules don't depend on the lists
        self.assertEqual(self.req("GET", "/api/v3/core/users/4/")[1]["lab_protected"], "lab's own service account")
        self.assertEqual(self.req("POST", f"/api/v3/core/groups/{G_ADMINS}/add_user/", body={"pk": 6})[0], 403)


if __name__ == "__main__":
    unittest.main()

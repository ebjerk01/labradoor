"""Labradoor connector `authentik`: users, groups, app access and events of an Authentik server, with a protect list.

Authentik's API is reached with ONE service-account token (an RBAC role, deliberately not a superuser). The gateway
used to forward the browser's calls to Authentik directly; that could not refuse a change to a particular account. This
connector sits in between and:

  * answers the reads the module's UI needs on Authentik's own paths (so the UI, the AD/Jellyfin peers and the wizard's
    plan checks keep working), with an allow-list of query parameters, and marks each user and group it returns with
    `lab_protected` (the reason, or null);
  * does a small, fixed set of writes, each re-checked here: create a user, (de)activate one / change name or email,
    a recovery link or recovery e-mail, set a password, create a group, add/remove a member, grant/revoke an app to a
    group. Deleting users or groups is NOT offered (deactivate instead);
  * refuses every write that touches a protected user, group or app — for the owner too:
      - lab's own service account (users/me of the token), every superuser, every service account, every user that
        holds RBAC roles directly;
      - every superuser group, every group that carries RBAC roles, and every group below one of those (members of a
        child group inherit the parent's superuser flag, roles and app access);
      - the installation's lists: `protected_users`, `protected_groups` (and the groups below them), `protected_apps`;
  * runs writes only for the owner, or for an admin request the owner approved (claim "a"); the gateway asks for that
    approval and writes the audit entry (every write route is owner_only in the manifest).

Config (module config, from the gateway — connectors/README.md):
  url, token, verify_tls      the Authentik server (its own address is fine) and the service account's API token
  protected_users / protected_groups / protected_apps   lists of usernames, group names, application slugs
  recovery_email_stage        uuid of an Authentik e-mail stage: enables "send recovery e-mail"
  recovery_hours              how long a recovery link/e-mail is valid (default 24)
Never returns or logs the token. A recovery link is returned once, to the caller that made it (the route is `secret`).
"""
import json
import logging
import os
import re
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, "/opt/lab/sdk/python")
sys.path.insert(0, os.path.join(HERE, "..", "..", "sdk", "python"))
import labauth  # noqa: E402
import labconn  # noqa: E402

ID = os.environ.get("CONNECTOR_ID", "authentik")
PORT = int(os.environ.get("PORT", "8123"))
KEY = labconn.load_key(ID)
log = logging.getLogger(ID)

SERVICE_TYPES = {"service_account", "internal_service_account"}
PK_RE = re.compile(r"^[1-9][0-9]{0,9}$")
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
SLUG_RE = re.compile(r"^[-a-zA-Z0-9_]{1,50}$")
USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@+-]{0,149}$")
GROUP_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,79}$")
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}$")
LIST_MAX = 500
TTL_LIST, TTL_EVENTS, TTL_APPS, TTL_ME = 15, 5, 600, 600


class ApiError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


# --- Authentik's API -----------------------------------------------------------------------------------------------
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):  # never carry the token to wherever a redirect points
        return None


def _upstream_error(code, obj):
    """A short, credential-free text from an Authentik error answer."""
    if isinstance(obj, dict):
        for k in ("detail", "non_field_errors", "error"):
            if obj.get(k):
                v = obj[k]
                return str(v[0] if isinstance(v, list) and v else v)[:300]
        parts = [f"{k}: {v[0] if isinstance(v, list) and v else v}" for k, v in obj.items()
                 if isinstance(v, (str, list)) and k not in ("code",)]
        if parts:
            return "; ".join(parts)[:300]
    return f"Authentik answered {code}"


class Upstream:
    def __init__(self, url, token, verify=True, timeout=20):
        self.base, self.token, self.timeout = url.rstrip("/"), token, timeout
        ctx = ssl.create_default_context() if verify else ssl._create_unverified_context()  # noqa: S323 (owner's choice)
        self.opener = urllib.request.build_opener(_NoRedirect(), urllib.request.HTTPSHandler(context=ctx))

    def send(self, method, path, query=None, body=None):
        """→ (status, parsed JSON or None). Network trouble → ApiError 502."""
        url = self.base + path + (("?" + urllib.parse.urlencode(query, doseq=True)) if query else "")
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}", "Accept": "application/json",
            **({"Content-Type": "application/json"} if data is not None else {})})
        try:
            with self.opener.open(req, timeout=self.timeout) as r:
                code, raw = r.status, r.read()
        except urllib.error.HTTPError as e:
            code, raw = e.code, e.read() or b""
        except (OSError, ValueError) as e:
            raise ApiError(502, f"Authentik unreachable: {e.__class__.__name__}") from None
        try:
            return code, (json.loads(raw) if raw else None)
        except ValueError:
            return code, None

    def call(self, method, path, query=None, body=None, ok=(200,)):
        code, obj = self.send(method, path, query, body)
        if code not in ok:
            raise ApiError(code if 400 <= code < 500 else 502, _upstream_error(code, obj))
        return obj

    def every(self, path, query=None):
        """All results of a paginated list."""
        out, page = [], 1
        while page and page < 50:
            d = self.call("GET", path, dict(query or {}, page=page, page_size=LIST_MAX)) or {}
            out += d.get("results") or []
            page = int((d.get("pagination") or {}).get("next") or 0)
        return out


class Cache:
    def __init__(self):
        self.lock, self.d = threading.Lock(), {}

    def get(self, key, ttl, fn):
        with self.lock:
            hit = self.d.get(key)
            if hit and time.monotonic() - hit[0] < ttl:
                return hit[1]
        v = fn()
        with self.lock:
            self.d[key] = (time.monotonic(), v)
        return v

    def drop(self, key):
        with self.lock:
            self.d.pop(key, None)

    def clear(self, keep=()):
        with self.lock:
            self.d = {k: v for k, v in self.d.items() if k in keep}


# --- the installation's values ------------------------------------------------------------------------------------
AK = None
CACHE = Cache()
PROTECT = {"users": set(), "groups": set(), "apps": set()}
EMAIL_STAGE = ""
RECOVERY_HOURS = 24


def _names(v):
    return {str(x).strip().lower() for x in (v or []) if str(x).strip()}


def configure(v, conf=None):
    global AK, EMAIL_STAGE, RECOVERY_HOURS
    AK = Upstream(labconn.url(v, "url"), labconn.text(v, "token"), verify=v.get("verify_tls") is not False)
    PROTECT.update(users=_names(v.get("protected_users")), groups=_names(v.get("protected_groups")),
                   apps=_names(v.get("protected_apps")))
    stage = labconn.text(v, "recovery_email_stage").lower()
    EMAIL_STAGE = stage if UUID_RE.match(stage) else ""
    try:
        RECOVERY_HOURS = min(168, max(1, int(v.get("recovery_hours") or 24)))
    except (TypeError, ValueError):
        RECOVERY_HOURS = 24
    CACHE.clear()


CONF = labconn.Config(ID, KEY, apply=configure)


def validate(values):
    """Config test with the CANDIDATE values: who is the token? (never echoes it)"""
    url, token = labconn.url(values, "url"), labconn.text(values, "token")
    if not url or not token:
        return {"ok": False, "error": "URL and API token are required"}
    stage = labconn.text(values, "recovery_email_stage")
    if stage and not UUID_RE.match(stage.lower()):
        return {"ok": False, "error": "recovery e-mail stage: the stage's uuid (or empty)"}
    try:
        me = Upstream(url, token, verify=values.get("verify_tls") is not False, timeout=10).call("GET", "/api/v3/core/users/me/")
    except ApiError as e:
        return {"ok": False, "error": "the token was refused" if e.code in (401, 403) else str(e)}
    u = (me or {}).get("user") or {}
    if not u.get("username"):
        return {"ok": False, "error": "unexpected answer from /api/v3/core/users/me/ (is this Authentik?)"}
    warn = " — it is a SUPERUSER: use a dedicated account with an RBAC role instead" if u.get("is_superuser") else ""
    return {"ok": True, "detail": f"signed in as {u['username']}{warn}"}


# --- what is protected --------------------------------------------------------------------------------------------
def self_pk():
    me = CACHE.get("me", TTL_ME, lambda: AK.call("GET", "/api/v3/core/users/me/"))
    return ((me or {}).get("user") or {}).get("pk")


def all_groups():
    return CACHE.get("groups:all", TTL_LIST, lambda: {g["pk"]: g for g in AK.every("/api/v3/core/groups/", {"include_users": "false"})})


def _parents(g):
    ps = g.get("parents")
    if isinstance(ps, list):
        return ps
    return [g["parent"]] if g.get("parent") else []  # Authentik before 2025.8: one parent


def user_protected(u, me=None):
    """The reason this user may not be changed from lab, or None."""
    if not isinstance(u, dict):
        return "unknown user"
    if me is not None and u.get("pk") == me:
        return "lab's own service account"
    if u.get("is_superuser"):
        return "superuser"
    if u.get("type") in SERVICE_TYPES:
        return "service account"
    if u.get("roles"):
        return "holds RBAC roles"
    if str(u.get("username", "")).lower() in PROTECT["users"]:
        return "on the protect list"
    return None


def group_protected(g, groups):
    """The reason this group's members/access may not be changed from lab, or None. Looks up the parent chain too."""
    seen, todo, first = set(), [g], True
    while todo:
        x = todo.pop()
        if x is None:
            return "a parent group lab can't see"  # fail closed
        if not isinstance(x, dict) or x.get("pk") in seen:
            continue
        seen.add(x.get("pk"))
        via = "" if first else f" (inherits from {x.get('name')})"
        if x.get("is_superuser"):
            return "superuser group" + via
        if x.get("roles"):
            return "carries RBAC roles" + via
        if str(x.get("name", "")).lower() in PROTECT["groups"]:
            return "on the protect list" + via
        todo += [groups.get(p) for p in _parents(x)]
        first = False
    return None


def app_protected(app):
    return "on the protect list" if str((app or {}).get("slug", "")).lower() in PROTECT["apps"] else None


def mark_users(obj, me):
    for u in (obj or {}).get("results") or ([obj] if isinstance(obj, dict) and "username" in obj else []):
        u["lab_protected"] = user_protected(u, me)
    return obj


def mark_groups(obj, groups):
    for g in (obj or {}).get("results") or ([obj] if isinstance(obj, dict) and "name" in obj else []):
        g["lab_protected"] = group_protected(groups.get(g.get("pk"), g), groups)
    return obj


# --- reads ----------------------------------------------------------------------------------------------------------
_Q_LIST = {"page_size", "page", "ordering", "search"}
READS = [  # (lab path regex, upstream path template, allowed query, post-processing)
    (re.compile(r"^/api/v3/core/users$"), "/api/v3/core/users/",
     _Q_LIST | {"include_groups", "is_active", "type", "username"}, "users"),
    (re.compile(r"^/api/v3/core/users/([1-9][0-9]{0,9})$"), "/api/v3/core/users/{0}/", set(), "users"),
    (re.compile(r"^/api/v3/core/groups$"), "/api/v3/core/groups/", _Q_LIST | {"include_users", "name"}, "groups"),
    (re.compile(r"^/api/v3/core/groups/([0-9a-f-]{36})$"), "/api/v3/core/groups/{0}/", {"include_users"}, "groups"),
    (re.compile(r"^/api/v3/core/applications/([-a-zA-Z0-9_]{1,50})$"), "/api/v3/core/applications/{0}/", set(), None),
    (re.compile(r"^/api/v3/policies/bindings$"), "/api/v3/policies/bindings/", _Q_LIST | {"target"}, None),
    (re.compile(r"^/api/v3/events/events$"), "/api/v3/events/events/", _Q_LIST | {"action", "username"}, "events"),
]


def _query(q, allowed):
    out = {}
    for k, vs in q.items():
        if k not in allowed:
            raise ApiError(400, f"query parameter {k!r} is not allowed here")
        v = vs[-1]
        if len(v) > 200:
            raise ApiError(400, f"{k}: too long")
        if k in ("page_size", "page"):
            if not v.isdigit() or int(v) < 1:
                raise ApiError(400, f"{k}: a positive number")
            v = str(min(int(v), LIST_MAX if k == "page_size" else 1000))
        out[k] = v
    return out


def read(path, q):
    for rx, tpl, allowed, kind in READS:
        m = rx.match(path)
        if not m:
            continue
        if any(not (UUID_RE.match(g) or PK_RE.match(g) or SLUG_RE.match(g)) for g in m.groups()):
            raise ApiError(400, "bad id")
        up, query = tpl.format(*m.groups()), _query(q, allowed)
        key = up + "?" + urllib.parse.urlencode(sorted(query.items()))
        obj = CACHE.get(key, TTL_EVENTS if kind == "events" else TTL_LIST, lambda: AK.call("GET", up, query))
        obj = json.loads(json.dumps(obj))  # the marks below must not land in the cache's copy
        if kind == "users":
            return mark_users(obj, self_pk())
        if kind == "groups":
            return mark_groups(obj, all_groups())
        return obj
    return None


APP_KEYS = ("pk", "slug", "name", "group", "provider", "launch_url", "meta_launch_url", "meta_description",
            "meta_publisher", "policy_engine_mode", "open_in_new_tab")
PROVIDER_KEYS = ("pk", "name", "component", "verbose_name", "assigned_application_slug", "assigned_application_name",
                 "assigned_backchannel_application_slug")


def apps():
    """Every application with its provider. /core/applications/ lists only the apps the CALLER may open (the full list
    is superuser-only, and this account is not one), so: providers (view_provider) → their app slugs → each app."""
    def load():
        provs = AK.every("/api/v3/providers/all/")
        slugs = sorted({p.get("assigned_application_slug") for p in provs if p.get("assigned_application_slug")})
        out = []
        with ThreadPoolExecutor(max_workers=6) as pool:
            for a in pool.map(lambda s: _try_app(s), slugs):
                if a:
                    p = a.get("provider_obj") or {}
                    out.append(dict({k: a.get(k) for k in APP_KEYS},
                                    provider_obj={k: p.get(k) for k in ("pk", "name", "component", "verbose_name")}))
        return {"apps": sorted(out, key=lambda a: (a.get("name") or "").lower()),
                "providers": [{k: p.get(k) for k in PROVIDER_KEYS} for p in provs]}
    d = json.loads(json.dumps(CACHE.get("apps", TTL_APPS, load)))
    for a in d["apps"]:
        a["lab_protected"] = app_protected(a)
    return d


def _try_app(slug):
    if not SLUG_RE.match(slug or ""):
        return None
    try:
        return AK.call("GET", f"/api/v3/core/applications/{slug}/")
    except ApiError as e:
        log.info("app %s: %s", slug, e)
        return None


def status(claims):
    return {"connector": ID, "you": claims["u"], "role": claims["r"], "self": self_pk(),
            "email_recovery": bool(EMAIL_STAGE), "recovery_hours": RECOVERY_HOURS,
            "deletes": False, "protected": {k: sorted(v) for k, v in PROTECT.items()},
            "rules": ["lab's own service account", "superusers and superuser groups", "service accounts",
                      "users and groups with RBAC roles", "groups below a protected group", "the protect lists"]}


# --- writes ---------------------------------------------------------------------------------------------------------
def _keys(body, allowed, required=()):
    extra = set(body) - set(allowed)
    if extra:
        raise ApiError(400, f"field {sorted(extra)[0]!r} is not allowed here")
    for k in required:
        if body.get(k) in (None, ""):
            raise ApiError(400, f"{k} is required")


def _str(body, k, rx, what, required=False):
    v = body.get(k)
    if v is None and not required:
        return None
    if not isinstance(v, str) or not rx.match(v.strip()):
        raise ApiError(400, f"{k}: {what}")
    return v.strip()


def _user(pk):
    if not PK_RE.match(str(pk)):
        raise ApiError(400, "bad user id")
    return AK.call("GET", f"/api/v3/core/users/{pk}/")


def _changeable_user(pk):
    u = _user(pk)
    why = user_protected(u, self_pk())
    if why:
        raise ApiError(403, f"{u.get('username')} is protected ({why}): change it in Authentik itself")
    return u


def _changeable_group(uuid, groups=None):
    if not UUID_RE.match(str(uuid)):
        raise ApiError(400, "bad group id")
    groups = groups if groups is not None else _fresh_groups()
    g = groups.get(uuid)
    if not g:
        raise ApiError(404, "no such group")
    why = group_protected(g, groups)
    if why:
        raise ApiError(403, f"group {g.get('name')} is protected ({why}): change it in Authentik itself")
    return g


def _fresh_groups():
    CACHE.drop("groups:all")
    return all_groups()


def w_create_user(body):
    _keys(body, ("username", "name", "email", "groups"), ("username",))
    username = _str(body, "username", USERNAME_RE, "letters, digits and . _ @ + - (up to 150)", True)
    name = _str(body, "name", re.compile(r"^[^\x00-\x1f]{1,256}$"), "up to 256 characters") or username
    email = _str(body, "email", EMAIL_RE, "an e-mail address") if body.get("email") else ""
    if username.lower() in PROTECT["users"]:
        raise ApiError(403, f"{username} is on the protect list")
    gs = body.get("groups") or []
    if not isinstance(gs, list) or len(gs) > 20 or not all(isinstance(x, str) for x in gs):
        raise ApiError(400, "groups: a list of group ids")
    groups = _fresh_groups() if gs else {}
    for x in gs:
        _changeable_group(x, groups)
    u = AK.call("POST", "/api/v3/core/users/", body={"username": username, "name": name, "email": email,
                                                    "groups": list(dict.fromkeys(gs)), "is_active": True,
                                                    "type": "internal", "path": "users"}, ok=(200, 201))
    return f"create user {username}", mark_users(u, self_pk())


def w_edit_user(pk, body):
    _keys(body, ("is_active", "name", "email"))
    if not body:
        raise ApiError(400, "nothing to change")
    patch = {}
    if "is_active" in body:
        if not isinstance(body["is_active"], bool):
            raise ApiError(400, "is_active: true or false")
        patch["is_active"] = body["is_active"]
    if "name" in body:
        patch["name"] = _str(body, "name", re.compile(r"^[^\x00-\x1f]{1,256}$"), "up to 256 characters", True)
    if "email" in body:
        patch["email"] = _str(body, "email", EMAIL_RE, "an e-mail address", True) if body["email"] else ""
    u = _changeable_user(pk)
    out = AK.call("PATCH", f"/api/v3/core/users/{u['pk']}/", body=patch)
    what = ("activate" if patch.get("is_active") else "deactivate") if list(patch) == ["is_active"] else "edit"
    return f"{what} user {u.get('username')}", mark_users(out, self_pk())


def w_recovery(pk, body):
    _keys(body, ())
    u = _changeable_user(pk)
    out = AK.call("POST", f"/api/v3/core/users/{u['pk']}/recovery/", body={"token_duration": f"hours={RECOVERY_HOURS}"})
    if not isinstance(out, dict) or not out.get("link"):
        raise ApiError(502, "Authentik gave no link (is a recovery flow set on the brand?)")
    return f"recovery link for {u.get('username')}", {"link": out["link"], "hours": RECOVERY_HOURS}


def w_recovery_email(pk, body):
    _keys(body, ())
    if not EMAIL_STAGE:
        raise ApiError(409, "no recovery e-mail stage is configured (Settings → authentik → connection)")
    u = _changeable_user(pk)
    if not u.get("email"):
        raise ApiError(409, f"{u.get('username')} has no e-mail address")
    AK.call("POST", f"/api/v3/core/users/{u['pk']}/recovery_email/",
            body={"email_stage": EMAIL_STAGE, "token_duration": f"hours={RECOVERY_HOURS}"}, ok=(200, 204))
    return f"recovery e-mail for {u.get('username')}", {"sent": True, "to": u["email"], "hours": RECOVERY_HOURS}


def w_set_password(pk, body, approved):
    _keys(body, ("password",), ("password",))
    if approved:
        # an admin's request sits in lab's approval table: it must not carry a password — use a recovery link
        raise ApiError(400, "an approved request can't carry a password: send a recovery link instead")
    pw = body["password"]
    if not isinstance(pw, str) or not 12 <= len(pw) <= 256:
        raise ApiError(400, "password: 12 to 256 characters")
    u = _changeable_user(pk)
    AK.call("POST", f"/api/v3/core/users/{u['pk']}/set_password/", body={"password": pw}, ok=(200, 204))
    return f"set password for {u.get('username')}", {"ok": True}


def w_create_group(body):
    _keys(body, ("name",), ("name",))
    name = _str(body, "name", GROUP_NAME_RE, "letters, digits, space and . _ - (up to 80)", True)
    if name.lower() in PROTECT["groups"]:
        raise ApiError(403, f"{name} is on the protect list")
    g = AK.call("POST", "/api/v3/core/groups/", body={"name": name, "is_superuser": False}, ok=(200, 201))
    return f"create group {name}", mark_groups(g, _fresh_groups())


def w_member(uuid, body, add):
    _keys(body, ("pk",), ("pk",))
    if not isinstance(body["pk"], int) or isinstance(body["pk"], bool):
        raise ApiError(400, "pk: the user's id")
    g = _changeable_group(uuid)
    u = _changeable_user(body["pk"])
    AK.call("POST", f"/api/v3/core/groups/{g['pk']}/{'add_user' if add else 'remove_user'}/", body={"pk": u["pk"]},
            ok=(200, 204))
    return f"{'add' if add else 'remove'} {u.get('username')} {'to' if add else 'from'} {g.get('name')}", {"ok": True}


def _app_by_pk(pk):
    a = next((x for x in apps()["apps"] if x.get("pk") == pk), None)
    if not a:
        raise ApiError(404, "no such application")
    return a


def w_grant(body):
    _keys(body, ("target", "group"), ("target", "group"))
    if not (isinstance(body["target"], str) and UUID_RE.match(body["target"])):
        raise ApiError(400, "target: the application's id")
    a = _app_by_pk(body["target"])
    if app_protected(a):
        raise ApiError(403, f"access to {a.get('slug')} is protected: change it in Authentik itself")
    g = _changeable_group(body["group"])
    existing = AK.every("/api/v3/policies/bindings/", {"target": a["pk"]})
    if any(b.get("group") == g["pk"] for b in existing):
        raise ApiError(409, f"{g.get('name')} already has {a.get('slug')}")
    order = max([b.get("order") or 0 for b in existing] + [0]) + 10
    out = AK.call("POST", "/api/v3/policies/bindings/", body={"target": a["pk"], "group": g["pk"], "order": order,
                                                              "enabled": True, "negate": False, "timeout": 30},
                  ok=(200, 201))
    return f"grant {g.get('name')} → {a.get('slug')}", out


def w_revoke(uuid, body):
    _keys(body, ())
    if not UUID_RE.match(uuid):
        raise ApiError(400, "bad binding id")
    b = AK.call("GET", f"/api/v3/policies/bindings/{uuid}/")
    if not b.get("group") or b.get("user") or b.get("policy"):
        raise ApiError(403, "only group bindings can be revoked from lab")
    a = _app_by_pk(b.get("target"))
    if app_protected(a):
        raise ApiError(403, f"access to {a.get('slug')} is protected: change it in Authentik itself")
    g = _changeable_group(b["group"])
    rest = [x for x in AK.every("/api/v3/policies/bindings/", {"target": a["pk"]}) if x.get("pk") != uuid]
    if not rest:
        raise ApiError(409, f"{g.get('name')} is the last binding of {a.get('slug')}: revoking it would open the app "
                            f"to every Authentik user (do that in Authentik itself if you mean it)")
    AK.call("DELETE", f"/api/v3/policies/bindings/{uuid}/", ok=(200, 204))
    return f"revoke {g.get('name')} → {a.get('slug')}", {"ok": True}


USER_W = re.compile(r"^/api/v3/core/users/([^/]+)(?:/(recovery|recovery_email|set_password))?$")
GROUP_W = re.compile(r"^/api/v3/core/groups/([^/]+)/(add_user|remove_user)$")
BINDING_W = re.compile(r"^/api/v3/policies/bindings/([^/]+)$")


def write(method, path, body, approved):
    """→ (what, answer) or raises ApiError. 404/405 for anything not in the fixed set (deletes of users/groups)."""
    if method == "POST" and path == "/api/v3/core/users":
        return w_create_user(body)
    if method == "POST" and path == "/api/v3/core/groups":
        return w_create_group(body)
    if method == "POST" and path == "/api/v3/policies/bindings":
        return w_grant(body)
    m = USER_W.match(path)
    if m:
        pk, verb = m.groups()
        fn = {("PATCH", None): lambda: w_edit_user(pk, body),
              ("POST", "recovery"): lambda: w_recovery(pk, body),
              ("POST", "recovery_email"): lambda: w_recovery_email(pk, body),
              ("POST", "set_password"): lambda: w_set_password(pk, body, approved)}.get((method, verb))
        if not fn:
            raise ApiError(405, "not offered from lab (deactivate a user instead of deleting it)")
        return fn()
    m = GROUP_W.match(path)
    if m and method == "POST":
        return w_member(m.group(1), body, m.group(2) == "add_user")
    m = BINDING_W.match(path)
    if m and method == "DELETE":
        return w_revoke(m.group(1), body)
    if re.match(r"^/api/v3/core/(users|groups)/[^/]+$", path):
        raise ApiError(405, "not offered from lab")
    raise ApiError(404, "not found")


# --- HTTP -----------------------------------------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        log.debug(fmt, *args)

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _claims(self):
        # per request, never cached on the handler (keep-alive connections carry many users)
        if self.client_address[0] != "127.0.0.1":
            return None
        return labauth.verify(self.headers.get(labauth.HEADER), KEY, ID)

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ApiError(400, "bad Content-Length") from None
        if n < 0 or n > 16384:
            raise ApiError(413, "body too large")
        raw = self.rfile.read(n) if n else b""
        if not raw:
            return {}
        try:
            d = json.loads(raw)
        except ValueError:
            raise ApiError(400, "body must be JSON") from None
        if not isinstance(d, dict):
            raise ApiError(400, "body must be a JSON object")
        return d

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        path = url.path.rstrip("/") or "/"
        if path == "/healthz":
            if not CONF.ready:
                return self._json(503, {"ok": False, "config": False, "error": CONF.why()})
            try:
                code, _ = CACHE.get("health", 10, lambda: AK.send("GET", "/-/health/live/"))
            except ApiError as e:
                return self._json(502, {"ok": False, "error": str(e)})
            return self._json(200 if code in (200, 204) else 502, {"ok": code in (200, 204)})
        claims = self._claims()
        if not claims or not labauth.at_least(claims, "admin"):
            return self._json(401, {"error": "lab signature required"})
        if not CONF.ready:
            return self._json(503, {"error": CONF.why()})
        try:
            q = urllib.parse.parse_qs(url.query, keep_blank_values=True)
            if path == "/api/lab/status":
                return self._json(200, status(claims))
            if path == "/api/lab/apps":
                return self._json(200, apps())
            out = read(path, q)
            if out is None:
                return self._json(404, {"error": "not found"})
            return self._json(200, out)
        except ApiError as e:
            return self._json(e.code, {"error": str(e)})

    def _write(self, method):
        path = urllib.parse.urlsplit(self.path).path.rstrip("/")
        claims = self._claims()
        if not claims:
            return self._json(401, {"error": "lab signature required"})
        try:
            if method == "POST" and path == "/api/_validate":
                try:
                    return self._json(200, validate(labconn.candidate(claims, self._body())))
                except PermissionError as e:
                    return self._json(403, {"error": str(e)})
                except ValueError as e:
                    return self._json(400, {"error": str(e)})
            if not CONF.ready:
                return self._json(503, {"error": CONF.why()})
            # identity changes: the owner, or an admin's request the owner approved (claim "a")
            if claims["r"] != "owner" and not claims.get("a"):
                return self._json(403, {"error": "owner only"})
            if urllib.parse.urlsplit(self.path).query:
                raise ApiError(400, "no query string on writes")
            who = claims["u"] + (f" (approved by {claims['a']})" if claims.get("a") else "")
            body = self._body()
            try:
                what, out = write(method, path, body, bool(claims.get("a")))
            except ApiError as e:
                if e.code in (400, 403, 409):
                    log.warning("%s %s by %s refused: %s", method, path, who, e)
                raise
            finally:
                CACHE.clear(keep=("me", "apps"))
            log.info("%s by %s", what, who)
            return self._json(200, out if out is not None else {"ok": True})
        except ApiError as e:
            return self._json(e.code, {"error": str(e)})

    def do_POST(self):
        return self._write("POST")

    def do_PATCH(self):
        return self._write("PATCH")

    def do_PUT(self):
        return self._json(405, {"error": "method not allowed"})

    def do_DELETE(self):
        return self._write("DELETE")


class PooledHTTPServer(ThreadingHTTPServer):
    request_queue_size = 128   # Python's default is 5: a burst of requests waited seconds for TCP retries
    daemon_threads = True
    pool = ThreadPoolExecutor(max_workers=8)

    def process_request(self, request, client_address):
        self.pool.submit(self.process_request_thread, request, client_address)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    log.info("connector %s on 127.0.0.1:%s (key %s)", ID, PORT, "ok" if KEY else "MISSING")
    CONF.start()
    PooledHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()

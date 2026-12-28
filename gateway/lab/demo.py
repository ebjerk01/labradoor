"""Demo mode (issue #24): Labradoor with sample data and no real backends, to try it or take screenshots.

    python3 -m lab --demo [--port 8199] [--host 127.0.0.1]

Only that command line turns it on: no environment variable, setting or file can, so a real installation (whose
service runs `python3 -m lab`) never becomes a demo by accident. Before anything else is imported, `prepare()`:

  * refuses to start on a host that looks like a real installation (/etc/lab/lab.env or the master key exists) or as
    the gateway's service user;
  * points every path at a fresh temporary directory (database, keys, master key, installed modules, topology), so
    nothing of a real installation is read or written, and deletes it on exit;
  * listens on 127.0.0.1:8199 unless told otherwise, with no single sign-on, no mail and no trusted proxy.

The running gateway then (server.py, `config.DEMO`):

  * answers every module call from `demo/fixtures/<id>.json` instead of a backend; writes change nothing;
  * has no login: everyone is the demo user, with a role picked in the UI (owner / admin / guest, a cookie);
  * enables only the modules that have sample data, starts no connectors, checks no backends, offers no updates or
    catalogs.

Sample data must be obviously fictional: example.com / .example / .test names, RFC 5737 (192.0.2.0/24,
198.51.100.0/24, 203.0.113.0/24) and RFC 3849 (2001:db8::/32) addresses, RFC 7042 MACs (00:00:5e:00:53:xx).
tests/test_demo.py refuses anything else that looks like an address or a host name.
"""
import atexit
import base64
import json
import os
import re
import shutil
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FIXTURES = os.path.join(ROOT, "demo", "fixtures")
TOPOLOGY = os.path.join(ROOT, "demo", "topology.json")
ROLES = ("owner", "admin", "guest")
ROLE_COOKIE = "lab_demo_role"
REAL_INSTALL = ("/etc/lab/lab.env", "/etc/lab/master.key")
SERVICE_USER = "lab"   # deploy/lab.service runs the gateway as this user
# "$now", "$now-300" → unix seconds; "$nowms-300" → milliseconds; "$iso-300" → ISO 8601 UTC; "$date+86400" → YYYY-MM-DD
_TIME = re.compile(r"^\$(now|nowms|iso|date)([+-]\d+)?$")


class NotAllowed(RuntimeError):
    pass


def _whoami():
    import pwd
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return ""


def prepare(host="127.0.0.1", port=8199, real_install=REAL_INSTALL, environ=None, user=None):
    """Set up the environment for a demo gateway; call before `lab.config` is imported. → the temporary directory."""
    env = os.environ if environ is None else environ
    user = _whoami() if user is None else user
    found = [p for p in real_install if os.path.exists(p)]
    if found:
        raise NotAllowed(f"this looks like a real Labradoor installation ({', '.join(found)}): demo mode refuses to "
                         "run here. Try it on another machine, or in a container of its own.")
    if user == SERVICE_USER:
        raise NotAllowed(f"demo mode does not run as the gateway's own user ({SERVICE_USER}): start it as yourself")
    tmp = tempfile.mkdtemp(prefix="labradoor-demo-")
    atexit.register(shutil.rmtree, tmp, True)
    # everything a real installation keeps elsewhere: here, inside the throwaway directory
    keep = ("LAB_STATIC", "LAB_MODULES", "LAB_SANDBOX_ALL")   # where the UI and modules are; stricter UI sandboxing
    for k in [k for k in env if k.startswith("LAB_") and k not in keep]:
        del env[k]
    env.update({
        "LAB_HOST": host, "LAB_PORT": str(port), "LAB_PUBLIC_URL": f"http://{'localhost' if host in ('127.0.0.1', '::1') else host}:{port}",
        "LAB_DB": os.path.join(tmp, "lab.sqlite3"), "LAB_KEYS": os.path.join(tmp, "keys"),
        "LAB_MASTER_KEY": os.path.join(tmp, "master.key"), "LAB_INSTALLED_MODULES": os.path.join(tmp, "installed"),
        "LAB_TOPOLOGY": TOPOLOGY, "LAB_BACKENDS": os.path.join(tmp, "backends.json"),
        "LAB_RELEASE_PUB": os.path.join(tmp, "release.pub"), "LAB_PUBLISHERS": os.path.join(tmp, "publishers.d"),
        "LAB_SETUP_LINK_FILE": os.path.join(tmp, "setup-link"),
        "LAB_MODULE_HELPER": os.path.join(tmp, "no-helper.sock"), "LAB_COOKIE_SECURE": "0", "LAB_TRUST_PROXY": "0",
        "LAB_HEALTH_INTERVAL": "86400", "LAB_BRAND": "labradoor demo",
    })
    env.setdefault("LAB_STATIC", os.path.join(ROOT, "ui", "dist"))
    env.setdefault("LAB_MODULES", os.path.join(ROOT, "modules"))
    return tmp


def _pattern(p):
    out, segs = [], p.strip("/").split("/") if p != "/" else []
    for i, s in enumerate(segs):
        if s == "**" and i == len(segs) - 1:
            out.append("(?:/.*)?")
            break
        out.append("/" + ("[^/]+" if s == "*" else re.escape(s)))
    return re.compile("^" + "".join(out) + "/?$")


def _times(v, now):
    """Replace "$now-300"-style strings (see _TIME) so sample data always looks recent."""
    if isinstance(v, dict):
        return {k: _times(x, now) for k, x in v.items()}
    if isinstance(v, list):
        return [_times(x, now) for x in v]
    if isinstance(v, str):
        m = _TIME.match(v)
        if m:
            t = now + int(m.group(2) or 0)
            kind = m.group(1)
            if kind == "now":
                return int(t)
            if kind == "nowms":
                return int(t * 1000)
            if kind == "date":
                return time.strftime("%Y-%m-%d", time.gmtime(t))
            return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
    return v


def load_fixture(path):
    with open(path, encoding="utf-8") as f:
        fx = json.load(f)
    if not isinstance(fx, dict) or not isinstance(fx.get("answers", []), list):
        raise ValueError(f"{path}: expected {{config, settings, answers: [...]}}")
    for a in fx.get("answers", []):
        if not (isinstance(a, dict) and a.get("method") in ("GET", "POST", "PUT", "PATCH", "DELETE")
                and isinstance(a.get("path"), str) and a["path"].startswith("/")):
            raise ValueError(f"{path}: every answer needs a method and a path starting with /: {str(a)[:120]}")
        if sum(k in a for k in ("json", "text", "base64")) != 1:
            raise ValueError(f"{path}: answer {a['method']} {a['path']}: give exactly one of json / text / base64")
        if "base64" in a:   # bytes (an image): with its type, e.g. {"base64": "iVBOR…", "type": "image/png"}
            if not re.fullmatch(r"[a-z]+/[a-z0-9.+-]+", str(a.get("type", ""))):
                raise ValueError(f"{path}: answer {a['method']} {a['path']}: base64 needs a type")
            a["_bytes"] = base64.b64decode(a["base64"], validate=True)
        a["_re"] = _pattern(a["path"])
    return fx


class Demo:
    """The demo's sample data and its stand-ins for the backends, the login and the health checks."""

    def __init__(self, fixtures_dir=FIXTURES):
        self.fixtures = {}
        if os.path.isdir(fixtures_dir):
            for f in sorted(os.listdir(fixtures_dir)):
                if f.endswith(".json"):
                    self.fixtures[f[:-5]] = load_fixture(os.path.join(fixtures_dir, f))

    @property
    def ids(self):
        return sorted(self.fixtures)

    def seed(self, store, registry):
        """Write the sample modules' connection values into the (throwaway) database and turn every other module off."""
        for mid, m in registry.modules.items():
            fx = self.fixtures.get(mid)
            if not fx:
                store.set_module_setting(mid, "_enabled", False)
                continue
            fields = {f["key"]: f for f in (m.get("config") or {}).get("fields", [])}
            for k, v in (fx.get("config") or {}).items():
                store.set_module_config(mid, k, v, secret=fields.get(k, {}).get("type") == "secret")
            for f in fields.values():  # a required field the fixture left out: a placeholder, never a real value
                if f.get("required") and f["key"] not in (fx.get("config") or {}):
                    v = {"url": f"https://{mid}.example.com", "bool": True, "int": 1}.get(f["type"], "demo")
                    store.set_module_config(mid, f["key"], v, secret=f["type"] == "secret")
            for k, v in (fx.get("settings") or {}).items():
                store.set_module_setting(mid, k, v)

        for r in ROLES:
            u = self.user(r)
            store.upsert_user(u["username"], u["name"], "", u["groups"], r)   # People, and who an alert can be assigned to

    def user(self, role):
        role = role if role in ROLES else "owner"
        return {"username": f"demo-{role}", "name": f"Demo {role}", "role": role, "groups": ["demo"], "via": "demo",
                "email": "", "disabled": 0, "totp": None, "pw_hash": None}

    def health(self, registry):
        now = time.time()
        return {mid: {"up": True, "ms": 12.0 + i, "checked": now, "error": ""}
                for i, mid in enumerate(self.ids) if registry.get(mid)}

    def answer(self, mid, method, path, query=""):
        """(status, content type, bytes) for a module call: the first matching sample answer; a write with none
        succeeds without changing anything; a read with none is a 404."""
        fx = self.fixtures.get(mid) or {}
        q = dict(x.split("=", 1) if "=" in x else (x, "") for x in query.split("&") if x) if query else {}
        for a in fx.get("answers", []):
            if a["method"] != method or not a["_re"].match(path):
                continue
            want = a.get("query") or {}
            if any(q.get(k) != str(v) for k, v in want.items()):
                continue
            status = int(a.get("status", 200))
            if "text" in a:
                return status, "text/plain; charset=utf-8", str(a["text"]).encode()
            if "base64" in a:
                return status, a["type"], a["_bytes"]
            return status, "application/json; charset=utf-8", json.dumps(_times(a["json"], time.time())).encode()
        if method != "GET":
            return 200, "application/json; charset=utf-8", b"{}"
        return 404, "application/json; charset=utf-8", json.dumps(
            {"error": f"demo mode: no sample data for {method} {path}"}).encode()

    def forward(self, mod, _key, _user, method, path, query="", *_a, **_kw):
        """Same shape as proxy.forward: (status, headers, body)."""
        code, ctype, data = self.answer(mod["id"], method, path, query)
        return code, {"Content-Type": ctype, "X-Lab-Demo": "1"}, data

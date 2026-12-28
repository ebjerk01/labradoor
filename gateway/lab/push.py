"""Web push to the owner's phone or browser when an admin asks for an approval (Settings → you, per device).

The message sent through the browser maker's push service (Google, Apple, Mozilla, Microsoft) is EMPTY: it only wakes the
service worker (ui/public/sw.js), which asks this gateway, with the user's own login, what to show. So the service learns
that something happened and when, never what; and a device whose login has ended shows a neutral line only.

Because there is no content there is nothing to encrypt, and the device's keys are not stored. What proves that the
message is ours is a VAPID token (RFC 8292): a JWT signed with ES256 by a key made here on first use (openssl, next to
the database). A subscription address comes from the browser, so it is checked against the known push services: the
gateway never posts anywhere else."""
import base64
import hashlib
import http.client
import json
import logging
import os
import queue
import re
import ssl
import subprocess
import threading
import time
import urllib.parse

from . import config
from .errors import HTTPError
from .login_api import NOT_MINE

log = logging.getLogger("lab.push")
SERVICES = re.compile(r"^(fcm\.googleapis\.com|android\.googleapis\.com|updates\.push\.services\.mozilla\.com|web\.push\.apple\.com|"
                      r"[a-z0-9-]+\.push\.apple\.com|[a-z0-9-]+\.notify\.windows\.com)$")
MAX_DEVICES = 10      # per account; the oldest one goes
TTL = 6 * 3600        # how long the service keeps it for a phone that is off
TEST_SECONDS = 120
ONE_RE = re.compile(r"^/api/push/(\d{1,12})/(test|remove)$")


def _b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _openssl(*args, data=None):
    p = subprocess.run(["openssl", *args], input=data, capture_output=True, timeout=10, check=False)
    if p.returncode:
        raise RuntimeError(f"openssl {args[0]}: {p.stderr.decode(errors='replace').strip()[:200]}")
    return p.stdout


def der_to_raw(der):
    """An ECDSA signature: DER SEQUENCE{INTEGER r, INTEGER s} (openssl) → r ‖ s, 32 bytes each (JWS)."""
    if len(der) < 8 or der[0] != 0x30 or der[1] != len(der) - 2:
        raise ValueError("not a P-256 signature")
    out, i = b"", 2
    for _ in range(2):
        if der[i] != 0x02:
            raise ValueError("not a P-256 signature")
        n = der[i + 1]
        v = der[i + 2:i + 2 + n].lstrip(b"\0")
        if len(v) > 32:
            raise ValueError("not a P-256 signature")
        out += v.rjust(32, b"\0")
        i += 2 + n
    return out


class Vapid:
    """The gateway's push identity. The key is made on first use; losing it only means: turn notifications on again."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self._pub = None
        self._tokens = {}

    def public(self):
        """The public key as the browser wants it: the uncompressed point (65 bytes), base64url."""
        with self.lock:
            if self._pub is None:
                if not os.path.exists(self.path):
                    pem = _openssl("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256")
                    fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(fd, "wb") as f:
                        f.write(pem)
                self._pub = _b64(_openssl("pkey", "-in", self.path, "-pubout", "-outform", "DER")[-65:])
            return self._pub

    def token(self, origin, now=None):
        now = int(now or time.time())
        with self.lock:
            t = self._tokens.get(origin)
        if t and t[0] > now + 3600:
            return t[1]
        exp = now + 12 * 3600
        head = _b64(b'{"typ":"JWT","alg":"ES256"}')
        body = _b64(json.dumps({"aud": origin, "exp": exp, "sub": config.PUSH_CONTACT}, separators=(",", ":")).encode())
        sig = der_to_raw(_openssl("dgst", "-sha256", "-sign", self.path, data=f"{head}.{body}".encode()))
        jwt = f"{head}.{body}.{_b64(sig)}"
        with self.lock:
            self._tokens[origin] = (exp, jwt)
        return jwt


def check_endpoint(url):
    """The address of a subscription: https, a known push service, nothing odd in it. → (host, path) | HTTPError"""
    if not isinstance(url, str) or len(url) > 2000 or not re.fullmatch(r"[\x21-\x7e]+", url):
        raise HTTPError(400, "bad subscription")
    try:
        u = urllib.parse.urlsplit(url)
        ok = u.scheme == "https" and u.port in (None, 443) and u.username is None and u.password is None and SERVICES.match(u.hostname or "")
    except ValueError:
        ok = False
    if not ok:
        raise HTTPError(400, "this browser's push service is not one Labradoor knows")
    return u.hostname, (u.path or "/") + (f"?{u.query}" if u.query else "")


def device_label(ua):
    ua = str(ua or "")
    os_ = next((n for k, n in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"), ("Mac OS X", "Mac"),
                               ("CrOS", "Chromebook"), ("Linux", "Linux")) if k in ua), "device")
    br = next((n for k, n in (("Edg", "Edge"), ("SamsungBrowser", "Samsung Internet"), ("OPR/", "Opera"), ("Firefox", "Firefox"), ("Chrome", "Chrome"),
                              ("Safari", "Safari")) if k in ua), "browser")
    return f"{br} on {os_}"


class Push:
    def __init__(self, store, key_path):
        self.store, self.vapid = store, Vapid(key_path)
        self.q = queue.Queue(maxsize=200)
        self._thread = None
        self._lock = threading.Lock()

    def approval_asked(self):
        """Wake every device of every active owner. Never delays or fails the request that caused it."""
        for r in self.store.q("SELECT p.id FROM push_devices p JOIN users u ON u.username=p.username WHERE u.role='owner' AND u.disabled=0"):
            self.enqueue(r["id"])

    def enqueue(self, did):
        with self._lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._loop, name="push", daemon=True)
                self._thread.start()
        try:
            self.q.put_nowait(did)
        except queue.Full:
            log.warning("push queue full")

    def _loop(self):
        while True:
            did = self.q.get()
            try:
                self.send(did)
            except Exception:  # noqa: BLE001 — one device's trouble must not stop the others
                log.exception("push failed")

    def _post(self, host, path, headers):
        c = http.client.HTTPSConnection(host, 443, timeout=10, context=ssl.create_default_context())
        try:
            c.request("POST", path, body=b"", headers=headers)   # http.client follows no redirects
            r = c.getresponse()
            return r.status, r.read(300).decode(errors="replace")
        finally:
            c.close()

    def send(self, did):
        d = self.store.one("SELECT * FROM push_devices WHERE id=?", (did,))
        if not d:
            return None
        host, path = check_endpoint(d["endpoint"])
        try:
            code, text = self._post(host, path, {
                "TTL": str(TTL), "Urgency": "high", "Content-Length": "0",
                "Authorization": f"vapid t={self.vapid.token(f'https://{host}')}, k={self.vapid.public()}"})
        except (OSError, http.client.HTTPException) as e:
            code, text = 0, type(e).__name__
        if code in (404, 410):   # turned off in the browser, or the app was removed
            self.store.x("DELETE FROM push_devices WHERE id=?", (did,))
            log.info("push: %s is gone (%s), removed", d["label"], code)
        elif 200 <= code < 300:
            self.store.x("UPDATE push_devices SET last_ok=?, error=NULL WHERE id=?", (time.time(), did))
        else:
            self.store.x("UPDATE push_devices SET error=? WHERE id=?", (f"{host} answered {code}" if code else f"{host}: {text}", did))
            log.warning("push to %s failed: %s %s", host, code, text[:200])
        return code


class PushRoutes:
    """Owner only: GET /api/push → {key, devices} · POST /api/push {endpoint} turns a device on ·
    POST /api/push/<id>/test · /api/push/<id>/remove.  GET /api/push/text?d=<hash> → what the service worker shows."""

    def _push_get(self, path, q):
        if path == "/api/push/text":
            return self._json(200, self._push_text(self._need("owner"), (q.get("d") or [""])[0]))
        if path != "/api/push":
            return NOT_MINE
        u = self._need("owner")
        return self._json(200, {"key": self._push_key(), "devices": self._push_devices(u)})

    def _push_key(self):
        try:
            return self.app.push.vapid.public()
        except (OSError, RuntimeError, subprocess.SubprocessError) as e:
            log.warning("no push key: %s", e)
            raise HTTPError(503, "push needs the openssl program on the server") from None

    def _push_devices(self, u):
        rows = self.app.store.q("SELECT id, hash, label, created, last_ok, error FROM push_devices WHERE username=? ORDER BY id", (u["username"],))
        return rows   # never the address: whoever has it could be told apart by it

    def _push_text(self, u, h):
        """Only for the owner's own login: the newest requests that still wait."""
        st = self.app.store
        d = st.one("SELECT id, test_until FROM push_devices WHERE hash=? AND username=?", (h, u["username"]))
        if d and d["test_until"] and d["test_until"] > time.time():
            st.x("UPDATE push_devices SET test_until=NULL WHERE id=?", (d["id"],))
            return {"title": f"{config.BRAND}: it works", "body": "Approval requests will show up like this.", "tag": "test", "url": "/#/settings"}
        rows = st.approvals("pending")
        if not rows:
            return {"title": config.BRAND, "body": "The approval request is already answered.", "tag": "approvals", "url": "/", "quiet": True}
        new = max(rows, key=lambda r: r["created"])
        more = f"\n+ {len(rows) - 1} more waiting" if len(rows) > 1 else ""
        return {"title": f"{new['requester']} asks for approval", "body": f"{new['label']}{more}", "tag": "approvals", "url": "/?approvals=1"}

    def _push_post(self, path):
        m = ONE_RE.match(path)
        if path != "/api/push" and not m:
            return NOT_MINE
        u, a = self._need("owner"), self.app
        if m:
            d = a.store.one("SELECT * FROM push_devices WHERE id=? AND username=?", (int(m.group(1)), u["username"]))
            if not d:
                raise HTTPError(404, "no such device")
            if m.group(2) == "test":
                a.store.x("UPDATE push_devices SET test_until=? WHERE id=?", (time.time() + TEST_SECONDS, d["id"]))
                a.push.enqueue(d["id"])
            else:
                a.store.x("DELETE FROM push_devices WHERE id=?", (d["id"],))
                a.store.audit(u, "push-off", "", d["label"], "ok")
            return self._json(200, {"devices": self._push_devices(u)})
        self._push_key()
        endpoint = self._body().get("endpoint")
        check_endpoint(endpoint)
        h, now = hashlib.sha256(endpoint.encode()).hexdigest(), time.time()
        known = a.store.one("SELECT id FROM push_devices WHERE hash=? AND username=?", (h, u["username"]))
        if not known:
            label = device_label(self.headers.get("User-Agent"))
            a.store.x("DELETE FROM push_devices WHERE hash=?", (h,))   # the same browser, another account: now this one's
            a.store.x("INSERT INTO push_devices(username, endpoint, hash, label, created) VALUES (?,?,?,?,?)", (u["username"], endpoint, h, label, now))
            a.store.x("DELETE FROM push_devices WHERE username=? AND id NOT IN (SELECT id FROM push_devices WHERE username=? ORDER BY id DESC LIMIT ?)",
                      (u["username"], u["username"], MAX_DEVICES))
            a.store.audit(u, "push-on", "", label, "ok")
        return self._json(200, {"devices": self._push_devices(u)})

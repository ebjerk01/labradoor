"""Labradoor connector `mikrotik`: a MikroTik RouterOS 7 switch/router over its REST API.

Until 2026-12-11 the gateway called RouterOS REST directly (backend.auth basic). Writes now need more than one call
each (preview, a rollback timer on the switch, read-back, journal), so the module goes through this connector:
  * READS are passed through unchanged: GET <routeros path> → GET {url}/rest<path> with the same query string, plus
    the two read-only monitor POSTs. The gateway's manifest routes decide which paths a user may read; this
    connector additionally passes only GETs and those two POSTs (defence in depth).
  * WRITES go through the shared switch layer (sdk/python/labswitch): /api/sw/devices/main/{plan,apply,changes/…}.
    The engine enforces the critical ports + VLAN guard (module settings critical_ports, protect_vlans), the
    rollback timer (rollback_s; RouterOS gets a scheduler entry that undoes the change by itself) and the journal.

Config (module config): url, username, password, verify_tls. The RouterOS user needs read, write, test, api,
rest-api (no ssh/ftp/policy/password/sensitive/reboot), restricted to the lab host's address.
"""
import json
import logging
import os
import sys
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, "/opt/lab/sdk/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "sdk", "python"))
import labauth  # noqa: E402
import labconn  # noqa: E402
from labswitch import Engine, http_route  # noqa: E402
from labswitch.drivers.routeros import RouterOS, Rest  # noqa: E402
from labswitch.engine import DriverError  # noqa: E402

ID = os.environ.get("CONNECTOR_ID", "mikrotik")
PORT = int(os.environ.get("PORT", "8120"))
KEY = labconn.load_key(ID)
DEVICE = "main"   # phase 1: one device per connector; the API is per device already (docs/netmgmt-plan.md)
READ_POSTS = ("/interface/ethernet/monitor", "/interface/ethernet/poe/monitor")
log = logging.getLogger(ID)

STATE = {"rest": None, "engines": {}}


def _settings():
    return CONF.current_settings()


def configure(v, conf=None):
    url = labconn.url(v, "url")
    rest = Rest(url, labconn.text(v, "username"), v.get("password") or "", v.get("verify_tls", True) is not False)
    STATE["rest"] = rest
    journal = os.path.join(labconn.state_dir(ID), f"journal-{DEVICE}.jsonl") if os.path.isdir(labconn.state_dir(ID)) else None
    eng = Engine(DEVICE, RouterOS(rest=rest), settings=_settings, journal_path=journal)
    eng.on_timer = lambda e, text: log.warning("rollback timer: %s", text)
    STATE["engines"] = {DEVICE: eng}


CONF = labconn.Config(ID, KEY, apply=configure)


def validate(values):
    url = labconn.url(values, "url")
    if not url:
        return {"ok": False, "error": "no URL"}
    rest = Rest(url, labconn.text(values, "username"), values.get("password") or "", values.get("verify_tls", True) is not False)
    try:
        ident = rest.call("GET", "/system/identity") or {}
        res = rest.call("GET", "/system/resource") or {}
    except DriverError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "detail": f"RouterOS {res.get('version', '?')} on {res.get('board-name', '?')}: {ident.get('name', '?')}"}


_health = {"at": 0.0, "ok": False, "error": ""}


def health():
    now = time.time()
    if now - _health["at"] >= 15:
        try:
            STATE["rest"].call("GET", "/system/identity")
            _health.update(ok=True, error="", at=now)
        except DriverError as e:
            _health.update(ok=False, error=str(e), at=now)
    return _health["ok"], _health["error"]


def passthrough(method, path, query, body):
    """A read for RouterOS itself → (status, bytes)."""
    if method == "POST" and path not in READ_POSTS:
        return 403, b'{"error": "only reads pass through; changes go through /api/sw"}'
    if ".." in path or not path.startswith("/") or path.startswith("/api/"):
        return 404, b'{"error": "not found"}'
    try:
        obj = json.loads(body or b"null") if method == "POST" else None
    except ValueError:
        return 400, b'{"error": "bad JSON"}'
    try:
        return STATE["rest"].raw(method, path, query, obj)
    except OSError as e:
        return 502, json.dumps({"error": f"switch unreachable ({e.__class__.__name__})"}).encode()


def dispatch(method, path, query, body, claims):
    """→ (status, headers, bytes) for one signed request."""
    if path.startswith("/api/sw/") or path == "/api/sw":
        try:
            data = json.loads(body or b"{}") if method == "POST" else None
        except ValueError:
            return 400, {}, b'{"error": "bad JSON"}'
        r = http_route(STATE["engines"], method, path, data, claims)
        if r is None:
            return 404, {}, b'{"error": "not found"}'
        code, obj, hdr = r
        hdr = {k: json.dumps(v) for k, v in hdr.items()}   # ASCII-safe (the audit text has arrows)
        return code, hdr, json.dumps(obj).encode()
    if method not in ("GET", "POST"):
        return 405, {}, b'{"error": "method not allowed"}'
    code, data = passthrough(method, path, query, body)
    return code, {}, data


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        log.debug(fmt, *args)

    def _send(self, code, data, headers=None):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _claims(self):
        if self.client_address[0] != "127.0.0.1":
            return None
        return labauth.verify(self.headers.get(labauth.HEADER), KEY, ID)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if 0 < n <= 256 * 1024 else b""

    def _handle(self, method):
        u = urllib.parse.urlsplit(self.path)
        if u.path == "/healthz" and method == "GET":
            if not CONF.ready:
                return self._send(200, b'{"ok": true, "config": false}')
            ok, err = health()
            return self._send(200 if ok else 503, json.dumps({"ok": ok, "config": True, **({"error": err} if err else {})}).encode())
        claims = self._claims()
        if not claims:
            return self._send(401, b'{"error": "lab signature required"}')
        body = self._body() if method != "GET" else b""
        if u.path == "/api/_validate" and method == "POST":
            try:
                return self._send(200, json.dumps(validate(labconn.candidate(claims, json.loads(body or b"{}")))).encode())
            except PermissionError as e:
                return self._send(403, json.dumps({"error": str(e)}).encode())
            except ValueError as e:
                return self._send(400, json.dumps({"error": str(e)}).encode())
        if not CONF.ready:
            return self._send(503, json.dumps({"error": CONF.why()}).encode())
        code, hdr, data = dispatch(method, u.path, u.query, body, claims)
        self._send(code, data, hdr)

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PATCH(self):
        self._handle("PATCH")

    def do_PUT(self):
        self._handle("PUT")

    def do_DELETE(self):
        self._handle("DELETE")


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

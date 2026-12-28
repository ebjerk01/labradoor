"""Labradoor connector `hp1810g`: an HP ProCurve 1810G "web-managed" switch (v1, J9028A/J9029A, PA.03.x firmware).

The switch has no API. It offers two read paths, both used here, and nothing is ever written to it:
  * SNMP v2c, read-only community (factory: enabled, "public"): system + uptime, per-port oper/admin state, byte,
    packet, error and discard counters (IF-MIB) and the learned MAC table (BRIDGE-MIB). Polled live (cached CACHE_S).
  * the web UI (frames + JavaScript arrays, password only, factory: blank): speed/duplex, flow control,
    auto-negotiation, PVID, VLAN membership, trunks, hardware version and serial number. All of it is on ONE page
    (status/status_ov.html), read at most every `web_interval` seconds.

The web UI allows ONE admin session, bound to the client's IP address, and a login silently takes the session over
from whoever has it. So the connector first asks for the page without logging in: "Duplicate Administrator" means
somebody else is logged in right now, and the read is skipped (the last answer is kept and flagged `busy`) rather
than kicking them out. Otherwise it logs in, reads the page and logs out straight away.

The firmware has no port enable/disable and no port descriptions (ifAlias is the port number, not settable), and
SNMP is read-only. What its web forms CAN change (speed/duplex, flow control, system name/location/contact) goes
through the shared switch layer (sdk/python/labswitch, driver drivers/hp1810g.py): /api/sw/devices/main/…, owner
only, preview → guard → apply → read back → rollback timer, with the same never-kick-a-person rule (one lock
for reads and writes).

Config (module config, from the gateway — connectors/README.md): url (http://<switch>), password (the web UI's,
blank = factory default), community (SNMP read community), web_ui (bool), web_interval (seconds).
"""
import gzip
import json
import logging
import os
import random
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, "/opt/lab/sdk/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "sdk", "python"))
import labauth  # noqa: E402
import labconn  # noqa: E402
from labswitch import Engine, http_route  # noqa: E402
from labswitch.drivers.hp1810g import HP1810G, HPWeb  # noqa: E402

ID = os.environ.get("CONNECTOR_ID", "hp1810g")
PORT = int(os.environ.get("PORT", "8119"))
KEY = labconn.load_key(ID)
CACHE_S = 15          # SNMP answers are reused this long (the shell polls every 15 s per open tab)
WEB_MIN_S = 60        # never read the web UI more often than this, even when a port changed state
log = logging.getLogger(ID)


# --- SNMP v2c (just enough BER for GET / GETBULK) ------------------------------------------------------------------
class SnmpError(Exception):
    pass


def _len(n):
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def _tlv(tag, val):
    return bytes([tag]) + _len(len(val)) + val


def _int(i):
    return _tlv(0x02, i.to_bytes(max(1, (i.bit_length() + 8) // 8), "big", signed=True))


def _oid(oid):
    p = [int(x) for x in oid.strip(".").split(".")]
    if len(p) < 2:
        raise ValueError("bad OID")
    out = bytearray([40 * p[0] + p[1]])
    for x in p[2:]:
        chunk = [x & 0x7F]
        x >>= 7
        while x:
            chunk.append(0x80 | (x & 0x7F))
            x >>= 7
        out += bytes(reversed(chunk))
    return _tlv(0x06, bytes(out))


def _read(buf, i):
    """One TLV at buf[i] → (tag, value bytes, next index). Raises SnmpError on a truncated packet."""
    if i + 2 > len(buf):
        raise SnmpError("truncated SNMP answer")
    tag, n = buf[i], buf[i + 1]
    i += 2
    if n & 0x80:
        k = n & 0x7F
        if not 0 < k <= 4 or i + k > len(buf):
            raise SnmpError("bad BER length")
        n = int.from_bytes(buf[i:i + k], "big")
        i += k
    if i + n > len(buf):
        raise SnmpError("truncated SNMP answer")
    return tag, buf[i:i + n], i + n


def _oid_str(v):
    if not v:
        return ""
    p, x = [v[0] // 40, v[0] % 40], 0
    for b in v[1:]:
        x = (x << 7) | (b & 0x7F)
        if not b & 0x80:
            p.append(x)
            x = 0
    return ".".join(map(str, p))


END = object()  # noSuchObject / noSuchInstance / endOfMibView


def _value(tag, v):
    if tag == 0x02:
        return int.from_bytes(v, "big", signed=True)
    if tag in (0x41, 0x42, 0x43, 0x46):  # Counter32, Gauge32, TimeTicks, Counter64
        return int.from_bytes(v, "big")
    if tag == 0x04:
        return bytes(v)
    if tag == 0x06:
        return _oid_str(v)
    if tag == 0x40:
        return ".".join(map(str, v))
    if tag in (0x80, 0x81, 0x82):
        return END
    return None


def encode_request(community, pdu_tag, rid, oids, non_rep=0, max_rep=0):
    vbl = b"".join(_tlv(0x30, _oid(o) + b"\x05\x00") for o in oids)
    pdu = _tlv(pdu_tag, _int(rid) + _int(non_rep) + _int(max_rep) + _tlv(0x30, vbl))
    return _tlv(0x30, _int(1) + _tlv(0x04, community.encode()) + pdu)


def decode_response(data):
    """→ (request id, error status, [(oid, value)])."""
    _, msg, _ = _read(data, 0)
    _, _ver, i = _read(msg, 0)
    _, _comm, i = _read(msg, i)
    tag, pdu, _ = _read(msg, i)
    if tag != 0xA2:
        raise SnmpError("not an SNMP response")
    _, rid, j = _read(pdu, 0)
    _, est, j = _read(pdu, j)
    _, _eix, j = _read(pdu, j)
    _, vbl, _ = _read(pdu, j)
    out, k = [], 0
    while k < len(vbl):
        _, vb, k = _read(vbl, k)
        _, o, m = _read(vb, 0)
        t, v, _ = _read(vb, m)
        out.append((_oid_str(o), _value(t, v)))
    return int.from_bytes(rid, "big", signed=True), int.from_bytes(est, "big"), out


class Snmp:
    def __init__(self, host="", community="", port=161, timeout=2.0, retries=1):
        self.host, self.community, self.port, self.timeout, self.retries = host, community, port, timeout, retries

    def _ask(self, pdu_tag, oids, non_rep=0, max_rep=0):
        if not self.host or not self.community:
            raise SnmpError("SNMP not configured")
        last = None
        for _ in range(self.retries + 1):
            rid = random.randint(1, 2**31 - 1)
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.settimeout(self.timeout)
                s.connect((self.host, self.port))  # connected: only the switch's answers arrive
                s.send(encode_request(self.community, pdu_tag, rid, oids, non_rep, max_rep))
                deadline = time.monotonic() + self.timeout
                while True:
                    s.settimeout(max(0.05, deadline - time.monotonic()))
                    got, est, vbs = decode_response(s.recv(65535))
                    if got == rid:
                        break
                if est:
                    raise SnmpError(f"SNMP error status {est}")
                return vbs
            except (socket.timeout, TimeoutError) as e:
                last = e
            except OSError as e:
                raise SnmpError(f"SNMP: {e.__class__.__name__}") from e
            finally:
                s.close()
        raise SnmpError("SNMP: no answer (wrong community, SNMP off, or unreachable)") from last

    def get(self, oids):
        return {o: (None if v is END else v) for o, v in self._ask(0xA0, list(oids))}

    def walk(self, root, max_rep=16, limit=4000):
        """Every (oid, value) under `root`, by GETBULK."""
        root = root.strip(".")
        out, cur = [], root
        while len(out) < limit:
            vbs = self._ask(0xA5, [cur], 0, max_rep)
            if not vbs:
                break
            for o, v in vbs:
                if v is END or not o.startswith(root + "."):
                    return out
                out.append((o, v))
            if vbs[-1][0] == cur:
                break
            cur = vbs[-1][0]
        return out


def column(snmp, root):
    """A table column → {index suffix (str): value}."""
    n = len(root.strip(".")) + 1
    return {o[n:]: v for o, v in snmp.walk(root)}


SYS = "1.3.6.1.2.1.1"
IF = "1.3.6.1.2.1.2.2.1"
IFX = "1.3.6.1.2.1.31.1.1.1"
IF_COLS = {"oper": IF + ".8", "inOct": IFX + ".6", "outOct": IFX + ".10", "inErr": IF + ".14", "outErr": IF + ".20",
           # slow: read every SLOW_S only (the agent answers ~20 ms per value, so every value counts)
           "admin": IF + ".7", "lastChange": IF + ".9", "inUcast": IF + ".11", "inNUcast": IF + ".12", "inDisc": IF + ".13",
           "outUcast": IF + ".17", "outNUcast": IF + ".18", "outDisc": IF + ".19"}
FAST = ("oper", "inOct", "outOct", "inErr", "outErr")
SLOW_S = 120          # ifIndex list, MAC table, system strings and the slow counters
CHUNK = 40            # values per GET: the 1810G drops answers above ~60
IF_DESCR = IF + ".2"
BASE_PORT_IF = "1.3.6.1.2.1.17.1.4.1.2"
FDB_PORT = "1.3.6.1.2.1.17.4.3.1.2"
# J9028A/J9029A are the ProCurve 1800-24G/-8G (PA/PB.03 firmware, last release PA.03.10, 2013); the 1810G-8/-24
# are J9449A/J9450A (P.x firmware). The web UI and SNMP this connector uses are the 1800's.
MODELS = {"J9028A": "1800-24G", "J9029A": "1800-8G", "J9449A": "1810G-8", "J9450A": "1810G-24"}


def _txt(v):
    return v.decode("latin-1").strip() if isinstance(v, bytes) else ("" if v is None else str(v))


def get_many(snmp, oids, chunk=CHUNK):
    out = {}
    for i in range(0, len(oids), chunk):
        out.update(snmp.get(oids[i:i + chunk]))
    return out


def snmp_slow(snmp):
    """What changes rarely: system strings, the port list, the bridge-port map and the learned MAC table."""
    s = snmp.get([f"{SYS}.{i}.0" for i in (1, 4, 5, 6)])
    descr = _txt(s.get(f"{SYS}.1.0"))
    m = re.match(r"^\s*(?:PROCURVE|HP|ProCurve)?\s*(J\d{4}A)\b(?:\s*-\s*(\S+))?", descr, re.I)
    part = m.group(1).upper() if m else ""
    system = {"descr": descr, "part": part, "model": MODELS.get(part, ""), "firmware": (m.group(2) if m else "") or "",
              "contact": _txt(s.get(f"{SYS}.4.0")), "name": _txt(s.get(f"{SYS}.5.0")), "location": _txt(s.get(f"{SYS}.6.0"))}
    ifs = {}
    for idx, d in column(snmp, IF_DESCR).items():
        pm = re.search(r"#\s*(\d+)", _txt(d))
        if pm:  # skip "IP Interface" (the management interface)
            ifs[idx] = int(pm.group(1))
    base = {k: str(v) for k, v in column(snmp, BASE_PORT_IF).items()}
    macs = []
    for idx, bport in column(snmp, FDB_PORT).items():
        octs = idx.split(".")
        port = ifs.get(base.get(str(bport), ""))
        if len(octs) != 6 or not port:
            continue  # port 0 = the switch itself
        b = [int(x) for x in octs]
        if not b[0] & 1:  # not a group address (the reserved 01:80:c2 block sits on a port as "mgmt")
            macs.append({"mac": ":".join(f"{x:02x}" for x in b), "port": port})
    macs.sort(key=lambda x: (x["port"], x["mac"]))
    return {"system": system, "ifs": ifs, "macs": macs}


def snmp_read(snmp, slow=None):
    """Live port state + counters (+ the slow part when `slow` is None or carries no counters yet) → plain dict."""
    full = slow is None or "cols" not in slow
    if full:
        slow = snmp_slow(snmp)
    ifs = slow["ifs"]
    names = list(IF_COLS) if full else list(FAST)
    oids = [f"{SYS}.3.0"] + [f"{IF_COLS[k]}.{idx}" for idx in ifs for k in names]
    got = get_many(snmp, oids)
    cols = {k: dict((slow.get("cols") or {}).get(k) or {}) for k in IF_COLS}
    for idx in ifs:
        for k in names:
            cols[k][idx] = got.get(f"{IF_COLS[k]}.{idx}")
    slow = {**slow, "cols": {k: v for k, v in cols.items() if k not in FAST}}
    uptime = (got.get(f"{SYS}.3.0") or 0) // 100
    ports = []
    for idx, n in ifs.items():
        g = lambda k: cols[k].get(idx) or 0  # noqa: E731
        lc = g("lastChange") // 100
        ports.append({"port": n, "ifIndex": int(idx), "up": cols["oper"].get(idx) == 1, "enabled": cols["admin"].get(idx) != 2,
                      "rxBytes": g("inOct"), "txBytes": g("outOct"), "rxPkts": g("inUcast") + g("inNUcast"),
                      "txPkts": g("outUcast") + g("outNUcast"), "rxErr": g("inErr"), "txErr": g("outErr"),
                      "rxDisc": g("inDisc"), "txDisc": g("outDisc"), "changedAgo": max(0, uptime - lc) if lc else None,
                      "macs": sum(1 for x in slow["macs"] if x["port"] == n)})
    ports.sort(key=lambda p: p["port"])
    return {"system": {**slow["system"], "uptime": uptime}, "ports": ports, "macs": slow["macs"]}, slow


# --- web UI ---------------------------------------------------------------------------------------------------------
class WebBusy(Exception):
    """Somebody else is logged in to the web UI: leave them alone."""


class WebError(Exception):
    pass


class Web:
    PAGE = "/status/status_ov.html"

    def __init__(self, url="", password="", timeout=15):
        self.url, self.password, self.timeout = url.rstrip("/"), password or "", timeout
        self.lock = threading.Lock()

    def _req(self, path, form=None):
        data = urllib.parse.urlencode(form).encode() if form is not None else None
        r = urllib.request.Request(self.url + path, data=data, method="POST" if form is not None else "GET",
                                   headers={"Accept-Encoding": "gzip", "User-Agent": "labradoor-hp1810g"})
        try:
            with urllib.request.urlopen(r, timeout=self.timeout) as resp:
                body = resp.read(1 << 20)
                if resp.headers.get("Content-Encoding") == "gzip" or body[:2] == b"\x1f\x8b":
                    body = gzip.decompress(body)
        except urllib.error.HTTPError as e:
            raise WebError(f"web UI answered {e.code}") from e
        except (OSError, EOFError) as e:
            raise WebError(f"web UI unreachable ({e.__class__.__name__})") from e
        return body.decode("latin-1")

    @staticmethod
    def kind(html):
        if "Duplicate Administrator" in html:
            return "busy"
        if "implementLoginFrames" in html or "<title>Login</title>" in html:
            return "login"
        if "linkStatus" in html and "System Identity" in html:
            return "page"
        return "other"

    def read(self):
        """The status page as a parsed dict. Raises WebBusy (someone else is logged in) or WebError."""
        if not self.url:
            raise WebError("no URL")
        with self.lock:
            html = self._req(self.PAGE)
            k = self.kind(html)
            if k == "busy":
                raise WebBusy("another admin is logged in to the web UI")
            logged_in = False
            try:
                if k != "page":
                    ans = self._req("/login.html", {"password": self.password})
                    if "<frameset" not in ans:
                        if 'showFailedLogin = "true"' in ans:
                            raise WebError("the switch refused the web password")
                        raise WebError("unexpected answer to the web login")
                    logged_in = True
                    html = self._req(self.PAGE)
                    k = self.kind(html)
                    if k == "busy":
                        logged_in = False  # someone took the session over in between: not ours to end
                        raise WebBusy("another admin is logged in to the web UI")
                    if k != "page":
                        raise WebError("status page not available after login")
                else:
                    logged_in = True  # a session of ours left over: end it after reading
                return parse_status(html)
            finally:
                if logged_in:
                    try:
                        self._req("/logout.html", {"tmp": "0"})
                    except WebError:
                        log.warning("web logout failed; the session times out on the switch")

    def check_login(self):
        """Config test: log in and out once (unless someone else is logged in) → detail text."""
        try:
            d = self.read()
        except WebBusy:
            return "web UI in use by another admin (password not tested)"
        return f"web UI ok ({d['system'].get('Software Version', '?')})"


ARRAY_RE = re.compile(r"var\s+(\w+)\s*=\s*new\s+Array\s*\(([^)]*)\)")
PAIR_RE = re.compile(r'<td class="head">([^<]+)</td>\s*<td class="data">([^<]*)</td>')
SPEED_RE = re.compile(r"^(\d+)\s*([FH])DX$", re.I)


def _ports(spec):
    out = []
    for part in str(spec or "").replace(" ", "").split(","):
        m = re.match(r"^(\d+)(?:-(\d+))?$", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2) or m.group(1))
            out += list(range(a, min(b, a + 64) + 1))
    return out


def parse_status(html):
    """status/status_ov.html → {system: {label: value}, ports: {n: {...}}, vlans: [{id, ports}], trunks: [...]}."""
    arrays = {k: re.findall(r'"([^"]*)"', v) for k, v in ARRAY_RE.findall(html)}
    system = {k.strip(): v.strip() for k, v in PAIR_RE.findall(html)}
    a = lambda k, i: (arrays.get(k) or [])[i].strip() if i < len(arrays.get(k) or []) else ""  # noqa: E731
    vlans = [{"id": int(v), "ports": _ports(a("vlanPorts", i))} for i, v in enumerate(arrays.get("vlanList") or []) if v.strip().isdigit()]
    ports = {}
    for i in range(len(arrays.get("linkStatus") or [])):
        n = i + 1
        sd = a("duplexStatus", i)
        m = SPEED_RE.match(sd)
        ports[n] = {"link": a("linkStatus", i).lower() == "up", "speedDuplex": sd,
                    "speed": int(m.group(1)) if m else 0, "duplex": ("full" if m.group(2).upper() == "F" else "half") if m else "",
                    "flowControl": a("fcStatus", i).lower() == "enabled", "autoneg": a("autoNeg", i).lower() == "enabled",
                    "frameType": a("frameType", i), "pvid": int(a("pvid", i)) if a("pvid", i).isdigit() else None,
                    "vlans": [v["id"] for v in vlans if n in v["ports"]]}
    trunks = [{"name": f"T{t}", "ports": _ports(a("trunkMembers", i))} for i, t in enumerate(arrays.get("trunkNames") or []) if t.strip()]
    for i, yes in enumerate(arrays.get("lacpViews") or []):
        if yes.strip() == "yes":
            trunks.append({"name": f"L{i + 1}", "ports": _ports(a("lacpMembers", i)), "lacp": True})
    return {"system": system, "ports": ports, "vlans": vlans, "trunks": trunks}


# --- state ----------------------------------------------------------------------------------------------------------
SNMP = Snmp()
WEB = Web()
OPTS = {"web_ui": True, "web_interval": 300}
_snmp_cache = {"at": 0.0, "slowAt": 0.0, "data": None, "slow": None, "error": None, "running": False}
_web = {"at": 0.0, "tried": 0.0, "data": None, "error": None, "busy": False, "links": None}
_lock = threading.Lock()


def _host(url):
    return urllib.parse.urlsplit(url).hostname or ""


def _clamp(v, lo, hi, default):
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


def configure(v, conf=None):
    url = labconn.url(v, "url")
    SNMP.host, SNMP.community = _host(url), labconn.text(v, "community")
    WEB.url, WEB.password = url, (v.get("password") or "")
    OPTS.update(web_ui=v.get("web_ui", True) is not False, web_interval=_clamp(v.get("web_interval"), WEB_MIN_S, 86400, 300))
    _snmp_cache.update(at=0.0, slowAt=0.0, data=None, slow=None, error=None, running=False)
    _web.update(at=0.0, tried=0.0, data=None, error=None, busy=False, links=None)
    # writes: the same web UI, the same lock as the reads (one session at a time, ours or nobody's)
    drv = HP1810G(web=HPWeb(url, v.get("password") or "", lock=WEB.lock), status=_live_ports)
    sd = labconn.state_dir(ID)
    eng = Engine(DEVICE, drv, settings=lambda: CONF.current_settings(),
                 journal_path=os.path.join(sd, f"journal-{DEVICE}.jsonl") if os.path.isdir(sd) else None)
    eng.on_timer = lambda e, text: log.warning("rollback timer: %s", text)
    ENGINES.clear()
    ENGINES[DEVICE] = eng


DEVICE = "main"
ENGINES = {}


def _live_ports():
    """{port: {up, speed, duplex}} from the last poll (no extra switch traffic)."""
    d = build(_snmp_cache["data"], _snmp_cache["error"], _web, time.time())
    return {p["port"]: {"up": p.get("up"), "speed": p.get("speed"), "duplex": p.get("duplex")} for p in d["ports"]}


def sw(method, path, body, claims):
    """The switch API (labswitch.http) → (status, obj, headers) or None."""
    try:
        data = json.loads(body or b"{}") if method == "POST" else None
    except ValueError:
        return 400, {"error": "bad JSON"}, {}
    r = http_route(ENGINES, method, path, data, claims)
    if r is None:
        return None
    code, obj, hdr = r
    if code < 400 and method == "POST" and ("/apply" in path or "/changes/" in path):
        _web["at"] = 0.0   # read the web page again soon: the speed settings may have changed
    return code, obj, {k: json.dumps(v) for k, v in hdr.items()}


CONF = labconn.Config(ID, KEY, apply=configure)


def validate(values):
    url = labconn.url(values, "url")
    if not url:
        return {"ok": False, "error": "no URL"}
    try:
        s = Snmp(_host(url), labconn.text(values, "community")).get([f"{SYS}.1.0"])
    except SnmpError as e:
        return {"ok": False, "error": str(e)}
    detail = f"SNMP ok: {_txt(s.get(SYS + '.1.0'))}"
    if values.get("web_ui", True) is not False:
        try:
            detail += "; " + Web(url, values.get("password") or "").check_login()
        except WebError as e:
            return {"ok": False, "error": f"{detail}; {e}"}
    return {"ok": True, "detail": detail}


def _web_due(links, now):
    if not OPTS["web_ui"] or now - _web["tried"] < WEB_MIN_S:
        return False
    if now - _web["at"] >= OPTS["web_interval"] or _web["data"] is None:
        return now - _web["tried"] >= (OPTS["web_interval"] if _web["busy"] or _web["error"] else 0)
    return _web["links"] is not None and links != _web["links"]  # a port went up/down: its speed is news


def refresh():
    """One poll: SNMP (the slow part every SLOW_S), then the web UI when due. Runs alone (_lock)."""
    with _lock:
        now = time.time()
        try:
            full = _snmp_cache["slow"] is None or now - _snmp_cache["slowAt"] >= SLOW_S
            data, slow = snmp_read(SNMP, None if full else _snmp_cache["slow"])
            _snmp_cache.update(data=data, slow=slow, error=None, at=now, slowAt=now if full else _snmp_cache["slowAt"])
        except SnmpError as e:
            _snmp_cache.update(error=str(e), at=now)
        sd = _snmp_cache["data"]
        links = [p["up"] for p in sd["ports"]] if sd else None
        if _web_due(links, now):
            _web["tried"] = now
            try:
                _web.update(data=WEB.read(), at=now, error=None, busy=False, links=links)
            except WebBusy:
                _web["busy"] = True
            except WebError as e:
                _web.update(error=str(e), busy=False)


def _background():
    try:
        refresh()
    except Exception:  # noqa: BLE001  (keep the connector up; the next poll tries again)
        log.exception("refresh failed")
    finally:
        _snmp_cache["running"] = False


def fetch(force=False):
    """The latest data. The first call (or `force`) waits for a poll; later calls answer at once and start a poll in
    the background when the data is older than CACHE_S (the switch takes ~1 s per poll)."""
    now = time.time()
    if force or (_snmp_cache["data"] is None and _web["data"] is None):
        refresh()
    elif now - _snmp_cache["at"] >= CACHE_S and not _snmp_cache["running"]:
        _snmp_cache["running"] = True
        threading.Thread(target=_background, name="poll", daemon=True).start()
    return build(_snmp_cache["data"], _snmp_cache["error"], _web, now)


def build(sd, snmp_error, web, now):
    wd = web.get("data") or {}
    ws, wp = wd.get("system") or {}, wd.get("ports") or {}
    sysd = dict((sd or {}).get("system") or {})
    sysd.update({"hardware": ws.get("Hardware Version", ""), "serial": ws.get("Serial Number", ""),
                 "ip": ws.get("IP Address", "") or SNMP.host, "mask": ws.get("Subnet Mask", ""), "gateway": ws.get("Gateway IP Address", ""),
                 "mac": ws.get("MAC Address", "").replace("-", ":").lower(), "mgmtVlan": ws.get("Management VLAN", "")})
    if not sysd.get("firmware"):
        sysd["firmware"] = ws.get("Software Version", "")
    if not sysd.get("name"):
        sysd["name"] = ws.get("System Name", "")
    ports = []
    for p in (sd or {}).get("ports") or [{"port": n, "up": w["link"]} for n, w in sorted(wp.items())]:
        w = wp.get(p["port"]) or {}
        fresh = bool(w) and w.get("link") == p.get("up")  # the web row describes the link that is there now
        ports.append({**p, "speed": w.get("speed", 0) if fresh and p.get("up") else 0,
                      "duplex": w.get("duplex", "") if fresh and p.get("up") else "",
                      "flowControl": w.get("flowControl"), "autoneg": w.get("autoneg"), "pvid": w.get("pvid"),
                      "frameType": w.get("frameType"), "vlans": w.get("vlans", [])})
    return {"at": now, "system": sysd, "ports": ports, "macs": (sd or {}).get("macs") or [],
            "vlans": wd.get("vlans") or [], "trunks": wd.get("trunks") or [],
            "snmp": {"ok": sd is not None and not snmp_error, "error": snmp_error},
            "web": {"enabled": OPTS["web_ui"], "ok": bool(wd) and not web.get("error"), "at": web.get("at") or None,
                    "busy": bool(web.get("busy")), "error": web.get("error")}}


_health = {"at": 0.0, "ok": False, "error": ""}


def health():
    """One SNMP get, cached CACHE_S: the gateway's health probe has 5 s."""
    now = time.time()
    if now - _health["at"] >= CACHE_S:
        try:
            SNMP.get([f"{SYS}.3.0"])
            _health.update(ok=True, error="", at=now)
        except SnmpError as e:
            _health.update(ok=False, error=str(e), at=now)
    return _health["ok"], _health["error"]


# --- HTTP -----------------------------------------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        log.debug(fmt, *args)

    def _json(self, code, obj, headers=None):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _claims(self):
        if self.client_address[0] != "127.0.0.1":
            return None
        return labauth.verify(self.headers.get(labauth.HEADER), KEY, ID)

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        if u.path == "/healthz":
            if not CONF.ready:
                return self._json(200, {"ok": True, "config": False})
            ok, err = health()
            return self._json(200 if ok else 503, {"ok": ok, "config": True, **({"error": err} if err else {})})
        claims = self._claims()
        if not claims:
            return self._json(401, {"error": "lab signature required"})
        if not CONF.ready:
            return self._json(503, {"error": CONF.why()})
        if u.path == "/api/overview":
            q = urllib.parse.parse_qs(u.query)
            d = fetch(force=q.get("fresh") == ["1"])
            if not d["snmp"]["ok"] and not d["ports"]:
                return self._json(502, {"error": d["snmp"]["error"] or "switch unreachable"})
            return self._json(200, d)
        r = sw("GET", u.path, b"", claims)
        if r:
            return self._json(*r)
        return self._json(404, {"error": "not found"})

    def do_POST(self):
        path = urllib.parse.urlsplit(self.path).path
        claims = self._claims()
        if not claims:
            return self._json(401, {"error": "lab signature required"})
        if path == "/api/_validate":
            n = int(self.headers.get("Content-Length") or 0)
            try:
                return self._json(200, validate(labconn.candidate(claims, json.loads(self.rfile.read(n) if 0 < n < 65536 else b"{}"))))
            except PermissionError as e:
                return self._json(403, {"error": str(e)})
            except ValueError as e:
                return self._json(400, {"error": str(e)})
        if not CONF.ready:
            return self._json(503, {"error": CONF.why()})
        n = int(self.headers.get("Content-Length") or 0)
        r = sw("POST", path, self.rfile.read(n) if 0 < n <= 256 * 1024 else b"", claims)
        if r:
            return self._json(*r)
        return self._json(404, {"error": "not found"})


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

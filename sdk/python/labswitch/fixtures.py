"""Record / replay of a device's raw answers, so a driver is tested against what the device really said.

A brand's fixtures live in tests/fixtures/<brand>/, one file per answer, named after the request:

    transport  request                                file
    cli        'show lldp neighbors gi1'              show_lldp_neighbors_gi1.txt     (spaces → _, '/' → -)
    web        GET /ports/ports_config.html           ports_config.html               (the last path segment)
    rest       GET /rest/interface/bridge/host        GET_interface_bridge_host.json  (method + path, '/' → _)
    rest       POST /rest/interface/ethernet/monitor  POST_interface_ethernet_monitor.json
    snmp       every GET / GETBULK                    snmpwalk.txt                    (net-snmp `snmpwalk -On` lines)

Text fixtures may start with '# ' header lines (where they came from; stripped on replay). _meta.json says per
directory what is recorded and what is SYNTHETIC (written from vendor documentation, not from a device):
    {"device": "…", "firmware": "…", "source": "recorded" | "synthetic", "scrubbed": bool, "files": {name: note}}

Replay transports (tests): ReplayRest (RouterOS Rest.call), ReplayWeb (an HPWeb opener), ReplayCli (an sg300 Cli),
ReplaySnmp (get/walk). They answer reads only; anything that would change the device raises ReadOnly.

Recording (tools/record-fixtures): Recorder wraps the REAL transports the same way. Every request is checked by
is_read_only() BEFORE it is sent: GET, RouterOS `print`/`monitor once` POSTs, CLI `show …` lines, SNMP get/walk,
and the 1810G's login/logout (needed to read its pages; never recorded, the password never stored). Anything else
raises ReadOnly and nothing is sent. Scrubber replaces MACs, IPv4 addresses, serials and names consistently
(documentation ranges: 192.0.2.x, 02:00:00:xx:xx:xx), also MACs inside other values (an STP bridge id
'0x1000.<mac>') and inside IPv6 addresses (EUI-64 interface ids). In JSON answers (RouterOS) it also rewrites
comments, VLAN ids and names, bridge names, serial numbers, software ids, time stamps and the time zone. Review
the files before committing them anyway: HTML and CLI answers only get the names the driver parsed.
"""
import datetime
import ipaddress
import json
import os
import re
import urllib.parse

from .engine import DriverError

SNMP_FILE = "snmpwalk.txt"
META_FILE = "_meta.json"


class ReadOnly(DriverError):
    """A request that could change the device: refused before it was sent."""


class Missing(DriverError):
    """No fixture for this request (the device would have said 'no such command' / 404)."""


# --- names ------------------------------------------------------------------------------------------------------
def cli_name(cmd):
    return re.sub(r"\s+", "_", cmd.strip()).replace("/", "-") + ".txt"


def web_name(path):
    u = urllib.parse.urlsplit(path)
    base = u.path.rstrip("/").rsplit("/", 1)[-1] or "index.html"
    if u.query:
        stem, dot, ext = base.rpartition(".")
        q = re.sub(r"[^A-Za-z0-9=_-]+", "_", u.query)
        base = f"{stem}__{q}.{ext}" if dot else f"{base}__{q}"
    return base


def rest_name(method, path):
    p = path.split("?", 1)[0].strip("/")
    if p.startswith("rest/"):
        p = p[5:]
    return f"{method.upper()}_{p.replace('/', '_') or 'root'}.json"


def strip_header(text):
    lines = text.split("\n")
    while lines and lines[0].startswith("# "):
        lines.pop(0)
    return "\n".join(lines)


# --- read-only guard ------------------------------------------------------------------------------------------------
REST_READ_POST = re.compile(r"/(print|monitor|monitor-traffic)$")
CLI_READ = re.compile(r"^\s*(show|terminal datadump|terminal width \d+|terminal length 0|exit)\b")
CLI_NEVER = re.compile(r"[|;]|\b(?:conf(?:ig(?:ure)?)?|copy|write|reload|delete|clear|crypto|username|no|set|erase|boot|debug)\b", re.I)
WEB_SESSION = {"/login.html", "/logout.html"}
# the 1810G's "Download Configuration": a POST that only downloads the config file (never recorded: it holds secrets)
WEB_DOWNLOAD = {"/system/cfgdownload.htm"}


def is_read_only(kind, method="GET", target="", body=None):
    """Whether a request only reads. kind: rest|web|cli|snmp. For cli, `target` is the command line."""
    method = (method or "GET").upper()
    if kind == "snmp":
        return method in ("GET", "WALK", "GETBULK")
    if kind == "rest":
        if method == "GET":
            return True
        if method == "POST" and REST_READ_POST.search(target.split("?", 1)[0].rstrip("/")):
            b = body or {}
            # monitor must be `once` (else it streams); print with no side effects. No other keys than these.
            return isinstance(b, dict) and set(b) <= {"numbers", "once", ".proplist", ".query", "interface", "duration"} \
                and ("monitor" not in target or "once" in b)
        return False
    if kind == "web":
        if method == "GET":
            return True
        path = urllib.parse.urlsplit(target).path
        if method == "POST" and path in WEB_DOWNLOAD:
            return isinstance(body, dict) and body == {"_submit": "Apply"}
        return method == "POST" and path in WEB_SESSION
    if kind == "cli":
        return bool(CLI_READ.match(target or "")) and not CLI_NEVER.search(re.sub(r"^\s*show\s+", "", target or ""))
    return False


def _guard(kind, method, target, body=None):
    if not is_read_only(kind, method, target, body):
        raise ReadOnly(f"refused (read-only): {kind} {method} {target}")


# --- SNMP walk text ------------------------------------------------------------------------------------------------
_WALK = re.compile(r"^\s*\.?([0-9.]+)\s*=\s*(?:([A-Za-z0-9-]+):\s*)?(.*?)\s*$")


def _unquote(s):
    if len(s) >= 2 and s[0] == s[-1] == '"':
        return re.sub(r"\\(.)", r"\1", s[1:-1])
    return s


def parse_snmpwalk(text):
    """net-snmp `snmpwalk -On` output → {oid (no leading dot): value} with the transport's value types."""
    out = {}
    for line in strip_header(text).split("\n"):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = _WALK.match(line)
        if not m:
            raise ValueError(f"unreadable snmpwalk line: {line[:80]!r}")
        oid, typ, v = m.group(1).strip("."), (m.group(2) or "").upper(), m.group(3)
        if typ in ("STRING", ""):
            out[oid] = _unquote(v).encode("latin-1")
        elif typ == "HEX-STRING":
            out[oid] = bytes.fromhex(v.replace(" ", "").replace(":", ""))
        elif typ in ("INTEGER", "COUNTER32", "COUNTER64", "GAUGE32", "UNSIGNED32"):
            n = re.search(r"\((-?\d+)\)\s*$", v) or re.match(r"^(-?\d+)", v)
            out[oid] = int(n.group(1))
        elif typ == "TIMETICKS":
            out[oid] = int(re.match(r"^\(?(\d+)", v).group(1))
        elif typ == "OID":
            out[oid] = v.strip(".")
        elif typ == "IPADDRESS":
            out[oid] = v
        else:
            raise ValueError(f"snmpwalk type {typ} not supported: {line[:80]!r}")
    return out


def oid_key(oid):
    return tuple(int(x) for x in oid.split(".") if x)


def format_snmpwalk(values):
    """{oid: value} (or [(oid, value)]) → `snmpwalk -On` text, sorted by OID. Integers are written as INTEGER (the
    transport doesn't keep Counter vs Gauge; drivers don't need it)."""
    items = values.items() if isinstance(values, dict) else values
    out = []
    for oid, v in sorted(items, key=lambda kv: oid_key(kv[0])):
        if isinstance(v, bool) or v is None:
            continue
        if isinstance(v, int):
            out.append(f".{oid} = INTEGER: {v}")
        elif isinstance(v, (bytes, bytearray)):
            b = bytes(v)
            if all(32 <= c < 127 for c in b):
                s = b.decode("ascii").replace("\\", "\\\\").replace('"', '\\"')
                out.append(f'.{oid} = STRING: "{s}"')
            else:
                out.append(f".{oid} = Hex-STRING: {b.hex(' ').upper()}")
        elif re.match(r"^\d+\.\d+\.\d+\.\d+$", str(v)) and len(str(v).split(".")) == 4 and not str(v).startswith("1.3."):
            out.append(f".{oid} = IpAddress: {v}")
        else:
            out.append(f".{oid} = OID: .{str(v).strip('.')}")
    return "\n".join(out) + "\n"


# --- a fixture directory -------------------------------------------------------------------------------------------
class FixtureDir:
    def __init__(self, path):
        self.path = path

    def file(self, name):
        return os.path.join(self.path, name)

    def has(self, name):
        return os.path.isfile(self.file(name))

    def raw(self, name):
        if not self.has(name):
            raise Missing(f"no fixture {name} in {os.path.basename(self.path)}")
        with open(self.file(name), encoding="latin-1") as f:
            return f.read()

    def text(self, name):
        return strip_header(self.raw(name))

    def json(self, name):
        return json.loads(self.raw(name))

    def meta(self):
        return self.json(META_FILE) if self.has(META_FILE) else {}


# --- replay transports -----------------------------------------------------------------------------------------------
def _filter_rows(obj, query="", body=None):
    """RouterOS semantics for a recorded answer: `.proplist` keeps only those properties, k=v filters rows; for a
    monitor POST, `numbers` keeps the named rows."""
    q = dict(urllib.parse.parse_qsl(query or ""))
    props = q.pop(".proplist", None) or ((body or {}).get(".proplist") if isinstance(body, dict) else None)
    keep = set(props.split(",")) if props else None
    names = set(str((body or {}).get("numbers") or "").split(",")) - {""} if isinstance(body, dict) else set()

    def one(r):
        return {k: v for k, v in r.items() if keep is None or k in keep} if isinstance(r, dict) else r

    if isinstance(obj, list):
        rows = [r for r in obj if isinstance(r, dict) and all(r.get(k) == v for k, v in q.items() if not k.startswith("."))]
        if names:
            rows = [r for r in rows if r.get("name") in names or r.get(".id") in names]
        return [one(r) for r in rows]
    return one(obj)


class ReplayRest:
    """RouterOS REST from fixtures: call(method, path, body=None, query="") like drivers.routeros.Rest."""

    def __init__(self, fixdir):
        self.fx = fixdir if isinstance(fixdir, FixtureDir) else FixtureDir(fixdir)
        self.log = []

    def call(self, method, path, body=None, query=""):
        self.log.append((method, path, body, query))
        _guard("rest", method, path, body)
        name = rest_name(method, path)
        if not self.fx.has(name):
            raise Missing(f"RouterOS {method} {path}: no such command (no fixture {name})")
        return _filter_rows(self.fx.json(name), query, body)


class ReplayWeb:
    """An HPWeb opener (method, path, form) → html from fixtures, with a login session like the 1810G: pages answer
    the login frames until /login.html, and 'Duplicate Administrator' while `person` is True."""
    LOGIN = '<html><head><script>checkFrame(); implementLoginFrames("login.html");</script></head></html>'

    def __init__(self, fixdir, person=False, password=""):
        self.fx = fixdir if isinstance(fixdir, FixtureDir) else FixtureDir(fixdir)
        self.person, self.password, self.logged_in = person, password, False
        self.log, self.logins = [], 0

    def __call__(self, method, path, form):
        self.log.append((method, path))
        _guard("web", method, path, dict(form) if form is not None and urllib.parse.urlsplit(path).path in WEB_DOWNLOAD else None)
        if self.person:
            return "<html><head><title>Duplicate Administrator</title></head><body>managed by another IP Address</body></html>"
        p = urllib.parse.urlsplit(path).path
        if p == "/login.html":
            if dict(form or []).get("password", "") != self.password:
                return '<html><script>var showFailedLogin = "true";</script></html>'
            self.logged_in, self.logins = True, self.logins + 1
            return "<html><frameset cols=\"180,*\"></frameset></html>"
        if p == "/logout.html":
            self.logged_in = False
            return "<html></html>"
        if not self.logged_in:
            return self.LOGIN
        return self.fx.text(web_name(path))


class ReplayCli:
    """An sg300-style CLI from fixtures: run(lines) → a transcript ('host#cmd' then its output) for PREAMBLE, the
    lines and exit. A command without a fixture answers '% Unrecognized command'."""
    PREAMBLE = ("terminal datadump", "terminal width 511")

    def __init__(self, fixdir, host="switch-a"):
        self.fx = fixdir if isinstance(fixdir, FixtureDir) else FixtureDir(fixdir)
        self.host, self.sent = host, []

    def run(self, lines):
        self.sent.append(list(lines))
        out = []
        for line in (*self.PREAMBLE, *lines, "exit"):
            _guard("cli", "RUN", line)
            out.append(f"{self.host}#{line}")
            if line.startswith("show "):
                name = cli_name(line)
                out.append(self.fx.text(name) if self.fx.has(name) else "% Unrecognized command")
        return "\n".join(out) + "\n"


class ReplaySnmp:
    """get(oids) / walk(root) over snmpwalk.txt (or a {oid: value} dict)."""

    def __init__(self, src):
        if isinstance(src, dict):
            self.values = {k.strip("."): v for k, v in src.items()}
        else:
            fx = src if isinstance(src, FixtureDir) else FixtureDir(src)
            self.values = parse_snmpwalk(fx.raw(SNMP_FILE))
        self.order = sorted(self.values, key=oid_key)
        self.log = []

    def get(self, oids):
        self.log.append(("GET", tuple(oids)))
        return {o.strip("."): self.values.get(o.strip(".")) for o in oids}

    def walk(self, root, **_):
        root = root.strip(".")
        self.log.append(("WALK", root))
        return [(o, self.values[o]) for o in self.order if o.startswith(root + ".")]


# --- scrubbing --------------------------------------------------------------------------------------------------------
_MAC_PATTERNS = (
    # a '.' may come before a MAC (RouterOS STP bridge id "0x1000.00:00:5E:00:53:01")
    re.compile(r"(?<![0-9A-Fa-f:-])([0-9A-Fa-f]{2}([:-])[0-9A-Fa-f]{2}(?:\2[0-9A-Fa-f]{2}){4})(?![0-9A-Fa-f:-])"),
    re.compile(r"(?<![0-9A-Fa-f.])([0-9A-Fa-f]{4}\.[0-9A-Fa-f]{4}\.[0-9A-Fa-f]{4})(?![0-9A-Fa-f.])"),
)
_IPV4 = re.compile(r"(?<![\d.])((?:25[0-5]|2[0-4]\d|1?\d?\d)(?:\.(?:25[0-5]|2[0-4]\d|1?\d?\d)){3})(?![\d.])")
_HEX_MAC = re.compile(r"(Hex-STRING: )((?:[0-9A-F]{2} ){5}[0-9A-F]{2})(\s*)$", re.M)
# MACs in SNMP OID indexes (BRIDGE-MIB dot1dTpFdb, Q-BRIDGE dot1qTpFdb): the last six sub-ids
_FDB_OID = re.compile(r"^(\.1\.3\.6\.1\.2\.1\.17\.(?:4\.3\.1\.\d+|7\.1\.2\.2\.1\.\d+\.\d+))((?:\.\d{1,3}){6})( = )", re.M)
# IPv4 management addresses in LLDP-MIB lldpRemManAddrTable indexes (….subtype 1.length 4.a.b.c.d)
_MAN_OID = re.compile(r"^(\.1\.0\.8802\.1\.1\.2\.1\.4\.2\.1\.\d+(?:\.\d+){3}\.1\.4)\.(\d+\.\d+\.\d+\.\d+)( = )", re.M)
_KEEP_IP = re.compile(r"^(0\.|255\.|127\.|224\.|192\.0\.2\.|198\.51\.100\.|203\.0\.113\.|1\.3\.6\.)")
# IPv6 candidates (checked with ipaddress): need '::' or eight groups, so MACs and clock times never match
_IPV6 = re.compile(r"(?<![0-9A-Za-z:.])((?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4})(?![0-9A-Za-z:])")
_DOC6 = ipaddress.IPv6Network("2001:db8::/32")
# JSON answers (RouterOS): comments a device writes itself stay; every other comment is the owner's text
_DEFAULT_COMMENT = re.compile(r"^(|defconf|system default user|added by .*|contains (all|dynamic|no|static) interfaces)$")
_STAMP = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?$")
_CLOCK = re.compile(r"^\d{1,2}:\d{2}:\d{2}$")
_KEEP_STAMP_KEYS = {"build-time"}          # when the firmware was built: public, not about this device
_SERIAL_KEYS = {"serial-number", "serial", "software-id"}
# words that are no one's name (defaults of the devices): never scrubbed from HTML/CLI text
_GENERIC_NAME = re.compile(r"^(default|default_vlan|defconf|management|mgmt|bridge\d*|vlan[-_ ]?\d+|port ?#?\d+|\d+)$", re.I)
# JSON interface names that are device defaults or already neutral ('bridge', 'bridge1', 'vlan10'): kept, because a
# word like 'bridge' also stands in values ("type": "bridge", system caps)
_NEUTRAL_IF = re.compile(r"^(bridge|vlan)[-_]?\d*$", re.I)


def _is_vlan_key(k):
    return k in ("vlan-id", "vlan-ids", "pvid", "vid") or k.endswith("-vlan-id") or k.endswith("-vlan-ids")


def _vlan_tokens(v):
    """'1-2,7' / '10' / 10 → [ints] (ranges expanded up to 64 ids; anything else → [])."""
    out = []
    for tok in str(v).split(","):
        tok = tok.strip()
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", tok)
        if not m:
            continue
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        if 1 <= a <= b <= 4094 and b - a <= 64:
            out += list(range(a, b + 1))
    return out


class Scrubber:
    """Consistent replacement of identifying values in recorded text: every distinct MAC becomes 02:00:00:00:00:NN
    (locally administered), every IPv4 address 192.0.2.N (masks, loopback and documentation ranges are kept), and
    every given word (serials, names) a placeholder. The same value always gets the same replacement, so tables
    still line up across files."""

    def __init__(self, words=None, keep=()):
        self.macs, self.ips, self.words = {}, {}, {}
        self.prefixes6, self.iids6, self.comments, self.vlans = {}, {}, {}, {}
        self.keep = {str(k) for k in keep if k}     # dotted quads that are not addresses (firmware 1.4.11.5)
        for w in words or {}:
            self.add_word(w, (words or {}).get(w) if isinstance(words, dict) else None)

    def add_word(self, word, placeholder=None):
        word = str(word or "").strip()
        if len(word) >= 3 and word not in self.words:
            self.words[word] = placeholder or f"scrubbed{len(self.words) + 1}"

    def mac(self, mac):
        key = re.sub(r"[^0-9a-f]", "", mac.lower())
        if key in ("000000000000", "ffffffffffff"):
            return None
        if key not in self.macs:
            used = {tuple(v) for v in self.macs.values()}
            n = len(self.macs) + 1
            while (2, 0, 0, (n >> 16) & 255, (n >> 8) & 255, n & 255) in used:   # after keep_macs(): skip taken ones
                n += 1
            self.macs[key] = [2, 0, 0, (n >> 16) & 255, (n >> 8) & 255, n & 255]
        return self.macs[key]

    def keep_macs(self, text):
        """Re-scrubbing a file that was scrubbed before: its 02:00:00:xx:xx:xx stand-ins map to themselves."""
        for m in re.finditer(r"(?i)\b02[:-]00[:-]00(?:[:-][0-9a-f]{2}){3}\b", text):
            key = re.sub(r"[^0-9a-f]", "", m.group(0).lower())
            self.macs.setdefault(key, list(bytes.fromhex(key)))

    def _mac_text(self, m):
        s = m.group(1)
        b = self.mac(s)
        if b is None:
            return s
        if "." in s:
            h = "".join(f"{x:02x}" for x in b)
            return f"{h[0:4]}.{h[4:8]}.{h[8:12]}"
        sep = "-" if "-" in s else ":"
        out = sep.join(f"{x:02x}" for x in b)
        return out.upper() if s.isupper() else out

    def ip(self, ip):
        if _KEEP_IP.match(ip) or ip in self.keep:
            return ip
        if ip not in self.ips:
            self.ips[ip] = f"192.0.2.{(len(self.ips) % 254) + 1}"
        return self.ips[ip]

    def _ip_text(self, m):
        before = m.string[max(0, m.start() - 24):m.start()]
        if re.search(r"(version|ver|firmware|software|\bsw|\bhw|boot)\W{0,12}$", before, re.I):
            return m.group(1)          # '"version": "1.4.11.5"', 'SW version    1.4.11.5': not an address
        return self.ip(m.group(1))

    def ip6(self, s):
        """An IPv6 address → a consistent stand-in: an EUI-64 interface id carries a MAC, so it is rebuilt from that MAC's
        replacement; other interface ids are numbered (small ones like ::1 stay); a link-local prefix stays, any other
        /64 becomes 2001:db8:0:N::/64. Unspecified, loopback, multicast and documentation addresses stay."""
        if "::" not in s and s.count(":") != 7:
            return s
        try:
            a = ipaddress.IPv6Address(s)
        except ValueError:
            return s
        if a.is_unspecified or a.is_loopback or a.is_multicast or a in _DOC6:
            return s
        b = a.packed
        prefix, iid = b[:8], b[8:]
        if iid[3:5] == b"\xff\xfe":
            new = self.mac(bytes([iid[0] ^ 2]).hex() + iid[1:3].hex() + iid[5:8].hex())
            if new is not None:
                iid = bytes([new[0] ^ 2, new[1], new[2], 0xFF, 0xFE, new[3], new[4], new[5]])
        elif int.from_bytes(iid, "big") >= 0x10000:
            n = self.iids6.setdefault(iid, len(self.iids6) + 1)
            iid = (0x10000 + n).to_bytes(8, "big")
        if not a.is_link_local:
            n = self.prefixes6.setdefault(prefix, len(self.prefixes6) + 1)
            prefix = bytes.fromhex("20010db8") + n.to_bytes(4, "big")
        return str(ipaddress.IPv6Address(prefix + iid))

    # --- JSON answers ------------------------------------------------------------------------------------------
    def learn(self, obj):
        """Pass 1 over a parsed JSON answer: serials and software ids become words; VLAN ids are collected (all
        files first, so one id map serves every file); VLAN and bridge names become words."""
        rows = []

        def walk(x):
            if isinstance(x, dict):
                rows.append(x)
                for v in x.values():
                    walk(v)
            elif isinstance(x, list):
                for v in x:
                    walk(v)
        walk(obj)
        for r in rows:
            for k, v in r.items():
                if k in _SERIAL_KEYS and isinstance(v, str) and len(v) >= 3:
                    self.add_word(v, ("SOFTWARE-ID-" if k == "software-id" else "SERIAL") + f"{len(self.words) + 1:04d}")
                elif _is_vlan_key(k):
                    for vid in _vlan_tokens(v):
                        self.vlans.setdefault(vid, None)
        return rows

    def _vlan_map(self):
        if any(v is None for v in self.vlans.values()):
            ids = sorted(self.vlans)
            others = [i for i in ids if i != 1]
            self.vlans = {i: (1 if i == 1 else 10 * (others.index(i) + 1)) for i in ids}   # 1 (default) stays
        return self.vlans

    def learn_names(self, rows):
        """Pass 2: VLAN interface names → vlan<new id>, bridge names → bridgeN (words, so every reference follows)."""
        vm = self._vlan_map()
        for r in rows:
            name = r.get("name")
            if not isinstance(name, str) or not name or _NEUTRAL_IF.match(name):
                continue
            if "vlan-id" in r and str(r.get("vlan-id")).isdigit():
                self.add_word(name, f"vlan{vm.get(int(r['vlan-id']), r['vlan-id'])}")
        for r in rows:
            name, typ = r.get("name"), r.get("type")
            if not isinstance(name, str) or not name or name in self.words or _NEUTRAL_IF.match(name):
                continue
            if typ == "bridge" or "protocol-mode" in r:
                self.add_word(name, f"bridge-{sum(1 for p in self.words.values() if p.startswith('bridge-')) + 1}")
            elif typ == "vlan":
                self.add_word(name, f"vlan-if{len(self.words) + 1}")

    def _value(self, k, v):
        if not isinstance(v, (str, int)) or isinstance(v, bool):
            return v
        if k == "comment" and isinstance(v, str):
            if _DEFAULT_COMMENT.match(v):
                return v
            return self.comments.setdefault(v, f"comment {len(self.comments) + 1}")
        if _is_vlan_key(k):
            vm = self._vlan_map()
            if isinstance(v, int):
                return vm.get(v, v)
            toks = [t.strip() for t in v.split(",")]
            if not v or not all(re.fullmatch(r"\d+(?:-\d+)?", t) and _vlan_tokens(t) for t in toks):
                return v
            ids = sorted({vm.get(i, i) for t in toks for i in _vlan_tokens(t)})
            return ",".join(str(i) for i in ids)
        if not isinstance(v, str) or k in _KEEP_STAMP_KEYS:
            return v
        if k == "time-zone-name" and v:
            return "Etc/UTC"
        if k == "gmt-offset" and v:
            return "+00:00"
        if _STAMP.match(v):
            return "2000-01-01" + (" 00:00:00" if " " in v or "T" in v else "")
        if k == "time" and _CLOCK.match(v):
            return "00:00:00"
        return v

    def _rewrite(self, x, key=None):
        if isinstance(x, dict):
            return {k: self._rewrite(v, k) for k, v in x.items()}
        if isinstance(x, list):
            return [self._rewrite(v, key) for v in x]
        return self._value(key, x)

    def files(self, files):
        """{name: text} → scrubbed {name: text}. JSON answers are learned first (all of them), rewritten by key
        (comments, VLAN ids, time stamps, time zone) and written back like the Recorder writes them; then every file
        gets text()."""
        parsed, rows = {}, []
        for name, t in files.items():
            if name.endswith(".json") and name != META_FILE:
                try:
                    parsed[name] = json.loads(t)
                except ValueError:
                    continue
                rows += self.learn(parsed[name])
        self.learn_names(rows)
        out = {}
        for name, t in files.items():
            if name in parsed:
                new = self._rewrite(parsed[name])
                if new != parsed[name]:
                    t = json.dumps(new, indent=1, sort_keys=True) + "\n"
            out[name] = self.text(t)
        return out

    def text(self, s):
        for w in sorted(self.words, key=len, reverse=True):
            # whole words only ('lan' leaves 'vlan' alone), never a JSON key
            s = re.sub(r'(?<![\w-])%s(?![\w-])(?!"\s*:)' % re.escape(w), lambda _m, r=self.words[w]: r, s)
        s = _IPV6.sub(lambda m: self.ip6(m.group(1)), s)
        s = _FDB_OID.sub(lambda m: m.group(1) + "".join(f".{x}" for x in self.mac("".join(
            f"{int(x):02x}" for x in m.group(2).strip(".").split("."))) or [0] * 6) + m.group(3), s)
        s = _MAN_OID.sub(lambda m: f"{m.group(1)}.{self.ip(m.group(2))}{m.group(3)}", s)
        s = _HEX_MAC.sub(lambda m: m.group(1) + " ".join(f"{x:02X}" for x in (self.mac(m.group(2).replace(" ", "")) or bytes.fromhex(m.group(2).replace(" ", "")))) + m.group(3), s)
        for rx in _MAC_PATTERNS:
            s = rx.sub(self._mac_text, s)
        return _IPV4.sub(self._ip_text, s)


def sensitive_words(results):
    """Serials and names from a driver's parsed answers (inventory, neighbors, read) → words to scrub."""
    words = []
    inv = results.get("inventory") or {}
    words.append(inv.get("serial"))
    words += [m.get("serial") for m in inv.get("modules") or []]
    for n in results.get("neighbors") or []:
        words += [n.get("sys_name")] + ([n.get("chassis_id")] if not re.match(r"^[0-9a-f:]{17}$", n.get("chassis_id") or "") else [])
    read = results.get("read") or {}
    dev = read.get("device") or {}
    words += [dev.get("name"), dev.get("serial"), dev.get("location"), dev.get("contact")]
    # the owner's own labels: port descriptions, VLAN names, LLDP names (device defaults like 'default' stay)
    words += [p.get("description") for p in read.get("ports") or []]
    words += [v.get("name") for v in read.get("vlans") or []]
    words += [n.get("name") for n in read.get("lldp") or []]
    return [w for w in words if isinstance(w, str) and len(w.strip()) >= 3 and not _GENERIC_NAME.match(w.strip())]


def keep_values(results):
    """Version strings that look like IPv4 addresses (SG300 '1.4.11.5'): the scrubber leaves them alone."""
    inv = results.get("inventory") or {}
    dev = (results.get("read") or {}).get("device") or {}
    vals = [inv.get("firmware"), inv.get("hw_rev"), dev.get("firmware"), dev.get("hardware"),
            ((dev.get("extra") or {}).get("boot"))]
    return [v for v in vals if isinstance(v, str) and re.match(r"^\d+\.\d+\.\d+\.\d+$", v)]


# --- recording --------------------------------------------------------------------------------------------------------
class Recorder:
    """Wraps real transports, refuses anything but reads, keeps every answer as a fixture file (in memory until
    save())."""

    def __init__(self, brand, header=None):
        self.brand = brand
        self.files = {}
        self.snmp_values = {}
        self.header = header or f"recorded {datetime.date.today().isoformat()} by tools/record-fixtures ({brand})"

    # RouterOS REST: rest.call(method, path, body=None, query="")
    def rest(self, real):
        rec = self

        class _Rest:
            def call(self, method, path, body=None, query=""):
                _guard("rest", method, path, body)
                q = dict(urllib.parse.parse_qsl(query or ""))
                # ask for every property and every row (one file per path), then answer what the driver asked for
                b = {k: v for k, v in (body or {}).items() if k != ".proplist"} if isinstance(body, dict) else body
                ans = real.call(method, path, b, query="") if method == "GET" else real.call(method, path, b)
                if method == "GET":
                    rec.files[rest_name(method, path)] = json.dumps(ans, indent=1, sort_keys=True) + "\n"
                else:   # a monitor/print POST: keep rows from several calls (different `numbers`) in one file
                    name = rest_name(method, path)
                    old = json.loads(rec.files[name]) if name in rec.files else []
                    rows = {r.get("name") or r.get(".id"): r for r in old + (ans if isinstance(ans, list) else [])}
                    rec.files[name] = json.dumps(list(rows.values()) if isinstance(ans, list) else ans, indent=1, sort_keys=True) + "\n"
                return _filter_rows(ans, urllib.parse.urlencode(q), body)
        return _Rest()

    # an HPWeb opener: (method, path, form) → html
    def web(self, real):
        def opener(method, path, form):
            _guard("web", method, path, dict(form) if form is not None and urllib.parse.urlsplit(path).path in WEB_DOWNLOAD else None)
            html = real(method, path, form)
            if method == "GET" and "Duplicate Administrator" not in html and "implementLoginFrames" not in html:
                self.files[web_name(path)] = html
            return html
        return opener

    # an sg300 Cli: run(lines) → transcript
    def cli(self, real, split=None):
        rec = self

        class _Cli:
            def run(self, lines):
                for line in lines:
                    _guard("cli", "RUN", line)
                text = real.run(list(lines))
                try:
                    parts = (split or _split_any)(text, list(lines))
                except DriverError:
                    parts = {}
                for cmd, out in parts.items():
                    if cmd.startswith("show "):
                        rec.files[cli_name(cmd)] = f"# {rec.header}\n{out}\n"
                return text
        return _Cli()

    # SNMP: get(oids), walk(root)
    def snmp(self, real):
        rec = self

        class _Snmp:
            def get(self, oids):
                ans = real.get(oids)
                rec.snmp_values.update({k: v for k, v in ans.items() if v is not None})
                return ans

            def walk(self, root, **kw):
                ans = real.walk(root, **kw)
                rec.snmp_values.update(dict(ans))
                return ans
        return _Snmp()

    def contents(self, scrubber=None):
        files = dict(self.files)
        if self.snmp_values:
            files[SNMP_FILE] = f"# {self.header}\n" + format_snmpwalk(self.snmp_values)
        if scrubber:
            files = scrubber.files(files)
        return files

    def save(self, out_dir, scrubber=None, meta=None):
        os.makedirs(out_dir, exist_ok=True)
        files = self.contents(scrubber)
        for name, text in sorted(files.items()):
            if os.path.basename(name) != name or name.startswith("."):
                raise ValueError(f"bad fixture name {name!r}")
            with open(os.path.join(out_dir, name), "w", encoding="latin-1", errors="replace") as f:
                f.write(text)
        m = {"source": "recorded", "recorded": datetime.date.today().isoformat(), "brand": self.brand,
             "scrubbed": bool(scrubber), **(meta or {}), "files": {k: "recorded" for k in sorted(files)}}
        with open(os.path.join(out_dir, META_FILE), "w", encoding="utf-8") as f:
            json.dump(m, f, indent=1, sort_keys=True)
            f.write("\n")
        return sorted(files)


def rescrub(path, words=(), keep=()):
    """Scrub an existing fixture directory again, in place (after the Scrubber learned more). Stand-ins from an
    earlier scrub stay what they are (02:00:00:… MACs, 192.0.2.x, scrubbedN); _meta.json is left alone.
    → the names of the files that changed."""
    names = sorted(n for n in os.listdir(path) if n != META_FILE and os.path.isfile(os.path.join(path, n)))
    files = {}
    for n in names:
        with open(os.path.join(path, n), encoding="latin-1") as f:
            files[n] = f.read()
    s = Scrubber(list(words), keep=keep)
    for t in files.values():
        s.keep_macs(t)
    out = s.files(files)
    changed = [n for n in names if out[n] != files[n]]
    for n in changed:
        with open(os.path.join(path, n), "w", encoding="latin-1", errors="replace") as f:
            f.write(out[n])
    return changed


def _split_any(text, cmds):
    """Split a CLI transcript at 'prompt#command' echoes (any prompt) → {command: output}."""
    out, cur = {}, None
    for line in text.replace("\r\n", "\n").split("\n"):
        m = re.match(r"^[^\s#]+(?:\([\w-]+\))?#\s?(.*)$", line)
        if m and m.group(1).strip() in cmds + ["exit", "terminal datadump", "terminal width 511"]:
            cur = m.group(1).strip()
            out.setdefault(cur, [])
        elif cur is not None:
            out[cur].append(line)
    return {c: "\n".join(v).strip("\n") for c, v in out.items()}


# --- what a recording run asks the driver ---------------------------------------------------------------------------
READ_METHODS = ("read", "inventory", "neighbors", "macs", "metrics")
# read-only too, but only when asked for (--methods): the config export reads many menus/pages (review the files: a
# raw answer can hold an SNMP community name), firmware() a few. The 1810G's config FILE download is never recorded.
EXTRA_METHODS = ("export_config", "firmware")


def exercise(driver, methods=READ_METHODS):
    """Call every read method once → ({method: result}, {method: error text}). Nothing here writes: the transports
    under the driver are Recorder-wrapped (read-only)."""
    results, errors = {}, {}
    for m in methods:
        fn = getattr(driver, m, None)
        if fn is None:
            continue
        try:
            results[m] = fn()
        except ReadOnly:
            raise
        except (DriverError, NotImplementedError) as e:
            errors[m] = str(e)
    return results, errors

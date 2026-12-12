"""HP ProCurve 1800-24G/-8G "web-managed" switches (J9028A/J9029A, PA/PB.03.x firmware; the lab's module calls them
1810G) through their web UI. Latest firmware: PA.03.10 (HP, Dec 2013; HPE Networking Support Portal, bundle
1800-Software-PA-PB0310.zip) — never flashed by the lab. Web UI changes persist on Apply (no separate save).

The firmware has no API, no CLI and read-only SNMP. Its web UI (frames + form POSTs, no CSRF token; the session is
bound to the client's IP address, password only) is the only way to change it. What the forms offer, mapped on
PA.03.01 (read-only survey 2026-12-11):
    ports/ports_config.html   per port: speed/duplex (S01..: 3 Auto, 4 10HDX, 0 10FDX, 5 100HDX, 1 100FDX, 2 1000FDX)
                              and flow control (F01..: checkbox) + one global jumbo-frames box (R10). One POST
                              carries EVERY port, so the driver re-sends the others exactly as they are and checks
                              afterwards that only the asked-for port changed.
    system/system_name.html   system name / location / contact (nm, location, contact; 24 chars, letters, digits,
                              space . _ -)
    vlans/vlan_mconf.html, vlans/vlan_pconf.html   VLAN create/delete, per-port PVID, frame types, ingress filter:
                              NOT driven here yet (the membership sub-page needs a POST to see; see the docs)
    system/system_pswd.html, system/system_snmp.html   password and SNMP: never driven by the lab
There is NO port enable/disable and NO port description on this firmware, and no PoE.

The web UI allows ONE admin session and a new login silently takes it over. The driver therefore asks for a page
without logging in first: "Duplicate Administrator" means a person is logged in, and the change is refused (busy)
instead of kicking them out. Otherwise: log in, read, POST, read back, log out. Rollback: "connector" (the engine's
timer re-applies the old values; there is no timer on the switch).

Network management reads (optional driver methods) prefer SNMP v2c (read community, `community=`): it needs no web
session, so it can never get in a person's way. Without SNMP they fall back to the web UI where it has the data:
    inventory   SNMP sysDescr (part number, firmware) + sysUpTime + ENTITY-MIB (serial, hw rev) when the agent has
                it; else / for what is missing the web status page status/status_ov.html (one session)
    neighbors   SNMP LLDP-MIB; else the web LLDP table lldp/lldptbl.html (layout NOT verified on PA.03: parsed
                as a header + rows table, see parse_lldp_page)
    macs        SNMP Q-BRIDGE-MIB (with VLAN), else BRIDGE-MIB; no web fallback (None without SNMP)
    metrics     SNMP IF-MIB (64-bit octets, errors, discards, oper status, speed); no PoE, CPU or temperature
    probe       SNMP sysDescr, then a web login + logout (skipped, not failed, when a person is logged in)
Ports are the front ports 1..8: ifDescr "Port #n" (the management "IP Interface" is left out).
"""
import contextlib
import gzip
import re
import threading
import urllib.error
import urllib.parse
import urllib.request

from ..model import SPEEDS, ChangeError, caps
from . import _snmp
from .base import (DEVICE_METRIC_KEYS, PORT_METRIC_KEYS, Driver, DriverError, inventory_shape, neighbor_shape, probe_fail,
                   probe_ok, shaped)

CODE_SPEED = {"3": "auto", "4": "10-half", "0": "10-full", "5": "100-half", "1": "100-full", "2": "1000-full"}
SPEED_CODE = {v: k for k, v in CODE_SPEED.items()}
TEXT_OK = re.compile(r"^[A-Za-z0-9 ._-]{0,24}$")


def _arr(html, name):
    m = re.search(r"var\s+%s\s*=\s*new\s+Array\s*\(([^)]*)\)" % re.escape(name), html)
    return re.findall(r'"([^"]*)"', m.group(1)) if m else []


def _jsvar(html, name):
    m = re.search(r'var\s+%s\s*=\s*"((?:[^"\\]|\\.)*)"' % re.escape(name), html)
    return re.sub(r"\\(.)", r"\1", m.group(1)) if m else None


def parse_ports_config(html):
    """ports/ports_config.html → {"ports": {n: {"code", "fc", "locked", "trunk"}}, "jumbo": bool}."""
    spd, fc, dis, tr = (_arr(html, k) for k in ("spdDupArray", "fcCheckedArray", "fcDisabledArray", "portTrunkArray"))
    if not spd:
        raise DriverError("unexpected ports page (no spdDupArray): firmware not supported")
    ports = {}
    for i, code in enumerate(spd):
        if code not in CODE_SPEED:
            raise DriverError(f"unexpected speed code {code!r} on port {i + 1}")
        ports[i + 1] = {"code": code, "fc": bool((fc[i] if i < len(fc) else "").strip()),
                        "locked": bool((dis[i] if i < len(dis) else "").strip()),
                        "trunk": (tr[i] if i < len(tr) else "").replace("&nbsp;", "").strip()}
    return {"ports": ports, "jumbo": (_jsvar(html, "jumbo_checked") or " ") != " "}


def ports_form(cfg):
    """The POST the page's own form makes for `cfg` (DOM order: _submit, R10, then S/F per port; unchecked or
    disabled controls are not sent)."""
    form = [("_submit", "Apply")]
    if cfg["jumbo"]:
        form.append(("R10", "1"))
    for n in sorted(cfg["ports"]):
        p = cfg["ports"][n]
        if p["locked"]:
            continue
        form.append((f"S{n:02d}", p["code"]))
        if p["fc"]:
            form.append((f"F{n:02d}", "on"))
    return form


def parse_system_name(html):
    name = _jsvar(html, "titleStr")
    if name is None:
        raise DriverError("unexpected system page: firmware not supported")
    return {"name": name, "location": _jsvar(html, "l") or "", "contact": _jsvar(html, "c") or ""}


def system_form(sysd):
    return [("_submit", "Apply"), ("nm", sysd["name"]), ("location", sysd["location"]), ("contact", sysd["contact"])]


# J9028A/J9029A are the ProCurve 1800-24G/-8G (PA/PB.03); the 1810G-8/-24 are J9449A/J9450A (P.x firmware)
MODELS = {"J9028A": "1800-24G", "J9029A": "1800-8G", "J9449A": "1810G-8", "J9450A": "1810G-24"}
SYSDESCR_RE = re.compile(r"^\s*(?:PROCURVE|HP|ProCurve)?\s*(J\d{4}A)\b(?:\s*-\s*(\S+))?", re.I)
PAIR_RE = re.compile(r'<td class="head">([^<]+)</td>\s*<td class="data">([^<]*)</td>')


def parse_sysdescr(descr):
    """'PROCURVE J9029A - PA.03.01' → {"part", "model", "firmware"} (empty strings when it doesn't match)."""
    m = SYSDESCR_RE.match(descr or "")
    part = m.group(1).upper() if m else ""
    return {"part": part, "model": MODELS.get(part, part), "firmware": (m.group(2) if m else "") or ""}


def parse_status_pairs(html):
    """status/status_ov.html → {label: value} of its head/data rows (System Name, Hardware Version, Software
    Version, Serial Number, MAC Address, …). The connector's parse_status reads the same page in full."""
    return {k.strip(): v.strip() for k, v in PAIR_RE.findall(html)}


_TAG = re.compile(r"<[^>]+>")
_LLDP_COLS = (("local_port", r"local\s*port|^port$|^interface$"), ("chassis_id", r"chassis"),
              ("port_id", r"(remote\s*)?port\s*id"), ("port_desc", r"port\s*desc"),
              ("sys_name", r"system\s*name|sys\s*name"), ("sys_desc", r"system\s*desc"),
              ("mgmt_addr", r"management|mgmt"), ("caps", r"capab"))


def _js_list(html, name):
    """var NAME = new Array("a", 1, …) → ["a", "1", …] (quoted or bare items)."""
    m = re.search(r"var\s+" + re.escape(name) + r"\s*=\s*new\s+Array\s*\(([^)]*)\)", html)
    if not m:
        return None
    return [a if a is not None and b is None else (b or "") for a, b in
            ((x.group(1), x.group(2)) for x in re.finditer(r'"([^"]*)"|([^\s,"]+)', m.group(1)))]


def parse_vlan_pconf(html):
    """vlans/vlan_pconf.html (PA.03, recorded) → {vids: [..], ports: [{port, pvid, vlan_aware, ingress_filter,
    frame_types, member_mask}]}. Membership per VLAN is on a page only a POST shows: not read (the config file's hash
    in export_config() still catches a change there)."""
    n = re.search(r"var\s+number_of_ports\s*=\s*(\d+)", html)
    pvid, aware, ftype = _js_list(html, "Pvid"), _js_list(html, "VlanAware"), _js_list(html, "FrameType")
    if not n or pvid is None:
        raise DriverError("unexpected VLAN port page: firmware not supported")
    ingr, masks, vids = _js_list(html, "ingr") or [], _js_list(html, "VidMasks") or [], _js_list(html, "Vids") or []
    ports = []
    for i in range(int(n.group(1))):
        def at(a, i=i):
            return a[i] if a and i < len(a) else ""
        ports.append({"port": str(i + 1), "pvid": at(pvid), "vlan_aware": "yes" if at(aware) == "checked" else "no",
                      "ingress_filter": "yes" if at(ingr) == "checked" else "no",
                      "frame_types": {"0": "all", "1": "tagged-only"}.get(at(ftype), at(ftype)),
                      "member_mask": at(masks)})
    return {"vids": [v for v in vids if v], "ports": ports}


def parse_lldp_arrays(html):
    """The real PA.03 lldp/lldptbl.html (recorded 2026-12-11): parallel JS arrays inUse/port/chassisId/portId/sysName/
    portDescr/sysCapa/mgmtAddr; a row is a neighbour where inUse[i] is not 0. None when the page isn't this layout."""
    use = _js_list(html, "inUse")
    if use is None or _js_list(html, "chassisId") is None:
        return None
    cols = {k: _js_list(html, a) or [] for k, a in (
        ("local_port", "port"), ("chassis_id", "chassisId"), ("port_id", "portId"), ("sys_name", "sysName"),
        ("port_desc", "portDescr"), ("mgmt_addr", "mgmtAddr"))}
    out = []
    for i, u in enumerate(use):
        if u in ("", "0"):
            continue
        v = {k: ((a[i].strip() if i < len(a) else "") or None) for k, a in cols.items()}
        if v.get("mgmt_addr"):
            v["mgmt_addr"] = v["mgmt_addr"].split(" ")[0]
        if v.get("local_port") and re.search(r"\d", v["local_port"]):
            v["local_port"] = re.search(r"\d+", v["local_port"]).group(0)
            out.append(neighbor_shape(**v, proto="lldp"))
    return out


def _cell(s):
    return re.sub(r"\s+", " ", _TAG.sub("", s).replace("&nbsp;", " ")).strip()


def parse_lldp_page(html):
    """lldp/lldptbl.html → neighbors() rows. The PA.03 page has not been recorded yet, so this reads any table whose
    header row names the columns (Local Port, Chassis ID, Port ID, System Name, …; matched by keyword) and, failing
    that, JavaScript arrays named like them (var lldpLocalPort = new Array(…)). Record the real page with
    tools/record-fixtures and pin the parser to it before relying on the web fallback."""
    real = parse_lldp_arrays(html)   # the recorded PA.03 layout first
    if real is not None:
        return real
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S | re.I):
        cells = re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", tr, re.S | re.I)
        if cells:
            rows.append([_cell(c) for c in cells])
    for i, head in enumerate(rows):
        cols = {}
        for j, h in enumerate(head):
            k = next((k for k, rx in _LLDP_COLS if re.search(rx, h, re.I) and k not in cols), None)
            if k:
                cols[k] = j
        if "local_port" in cols and ("chassis_id" in cols or "sys_name" in cols):
            out = []
            for r in rows[i + 1:]:
                if len(r) < len(head) or not re.search(r"\d", r[cols["local_port"]]):
                    continue
                v = {k: (r[j] or None) for k, j in cols.items()}
                v["local_port"] = re.search(r"\d+", v["local_port"]).group(0)
                out.append(neighbor_shape(**v, proto="lldp"))
            return out
    arrays = {k.lower(): re.findall(r'"([^"]*)"', v) for k, v in
              re.findall(r"var\s+(\w+)\s*=\s*new\s+Array\s*\(([^)]*)\)", html)}
    pick = {k: next((a for a in arrays if re.search(rx.replace(r"\s*", ""), a, re.I)), None) for k, rx in _LLDP_COLS}
    if pick["local_port"] and (pick["chassis_id"] or pick["sys_name"]):
        n = len(arrays[pick["local_port"]])
        out = []
        for i in range(n):
            v = {k: ((arrays[a][i].strip() if i < len(arrays[a]) else "") or None) for k, a in pick.items() if a}
            m = re.search(r"\d+", v.get("local_port") or "")
            if m:
                v["local_port"] = m.group(0)
                out.append(neighbor_shape(**v, proto="lldp"))
        return out
    if re.search(r"lldp", html, re.I) and re.search(r"no\s+(neighbo|entr|information)", html, re.I):
        return []
    raise DriverError("unexpected LLDP page: firmware not supported (record it with tools/record-fixtures)")


def port_of_ifdescr(descr):
    """'Port #3' → '3'; anything else (the management 'IP Interface') → None."""
    m = re.search(r"#\s*(\d+)", descr or "")
    return m.group(1) if m else None


class HPWeb:
    """The 1810G web UI: one session at a time, never taken from a person."""
    STATUS = "/status/status_ov.html"

    def __init__(self, url, password="", lock=None, timeout=15, opener=None):
        self.url, self.password, self.timeout = url.rstrip("/"), password or "", timeout
        self.lock = lock or threading.Lock()
        self.opener = opener   # tests: a fake (method, path, form) → html

    def req(self, path, form=None):
        if self.opener:
            return self.opener("POST" if form is not None else "GET", path, form)
        data = urllib.parse.urlencode(form).encode() if form is not None else None
        r = urllib.request.Request(self.url + path, data=data, method="POST" if form is not None else "GET",
                                   headers={"User-Agent": "labradoor-switch"})
        try:
            with urllib.request.urlopen(r, timeout=self.timeout) as resp:
                body = resp.read(1 << 20)
        except urllib.error.HTTPError as e:
            raise DriverError(f"web UI answered {e.code}") from None
        except (OSError, EOFError) as e:
            raise DriverError(f"web UI unreachable ({e.__class__.__name__})") from None
        if body[:2] == b"\x1f\x8b":
            body = gzip.decompress(body)
        return body.decode("latin-1")

    @staticmethod
    def busy(html):
        return "Duplicate Administrator" in html

    @contextlib.contextmanager
    def session(self):
        """Logged in for the `with` block, logged out after. DriverError(busy=True) when a person is logged in."""
        with self.lock:
            first = self.req(self.STATUS)
            if self.busy(first):
                raise DriverError("someone is logged in to the switch's web UI right now: nothing was changed, try "
                                  "again when they have logged out", busy=True)
            ans = self.req("/login.html", {"password": self.password})
            if "<frameset" not in ans:
                raise DriverError("the switch refused the web password" if 'showFailedLogin = "true"' in ans
                                  else "unexpected answer to the web login")
            s = _Session(self)
            try:
                yield s
            finally:
                if not s.lost:
                    try:
                        self.req("/logout.html", {"tmp": "0"})
                    except DriverError:
                        pass


class _Session:
    def __init__(self, web):
        self.web, self.lost = web, False

    def _check(self, html):
        if self.web.busy(html):
            self.lost = True   # a person took the session over: it is theirs now, don't log them out
            raise DriverError("someone logged in to the switch's web UI meanwhile: stopped", busy=True)
        return html

    def get(self, path):
        return self._check(self.web.req(path))

    def post(self, path, form):
        return self._check(self.web.req(path, form))


class HP1810G(Driver):
    name, vendor = "hp1810g", "HP"
    detect = {"sys_object_id": ["1.3.6.1.4.1.11.2.3.7.11"],
              "sys_descr": [r"^\s*(?:PROCURVE|HP|ProCurve)\s*J90(?:28|29)A\b"],
              "lldp_sys_desc": [r"^\s*(?:PROCURVE|HP|ProCurve)\s*J90(?:28|29)A\b"],
              "http": [r"Copyright \(c\) 2005 HP Networks", r"implementLoginFrames\(",
                       r"<title>[^<]*(?:ProCurve|1800-(?:8|24)G|1810G)[^<]*</title>"],   # the title one: not seen yet
              "ssh_banner": [],     # no CLI, no ssh on PA.03
              "verified": ["sys_descr", "http"]}

    def __init__(self, url="", password="", lock=None, status=None, web=None, community="", snmp=None):
        self.web = web or HPWeb(url, password, lock)
        self.status = status   # optional () → {port: {"up", "speed", "duplex"}} from the connector's SNMP cache
        host = urllib.parse.urlsplit(url).hostname if url else ""
        self.snmp = snmp or (_snmp.Snmp(host, community) if host and community else None)
        self.web_enabled = web is not None or bool(url)

    def caps(self):
        return caps(port={"speed": list(SPEEDS), "flowControl": ["on", "off"]}, system=["name", "location", "contact"],
                    rollback="connector", save="auto")

    def _read(self, s):
        cfg = parse_ports_config(s.get("/ports/ports_config.html"))
        sysd = parse_system_name(s.get("/system/system_name.html"))
        return cfg, sysd

    def model(self, cfg, sysd):
        live = {}
        if self.status:
            try:
                live = self.status() or {}
            except Exception:  # noqa: BLE001  (link info is a nice-to-have here)
                live = {}
        ports = []
        for n, p in sorted(cfg["ports"].items()):
            lv = live.get(n) or {}
            ports.append({"id": str(n), "index": n, "speedSetting": CODE_SPEED[p["code"]], "flowControl": "on" if p["fc"] else "off",
                          "up": lv.get("up"), "speed": lv.get("speed"), "duplex": lv.get("duplex"), "enabled": True,
                          "poe": None, "extra": {"trunk": p["trunk"], "locked": p["locked"]}})
        return {"device": {"driver": "hp1810g", "vendor": "HP", "model": "1810G", **sysd}, "ports": ports, "vlans": [],
                "vlanFiltering": None, "extra": {"jumbo": cfg["jumbo"]}}

    def read(self):
        with self.web.session() as s:
            return self.model(*self._read(s))

    def check(self, steps, state):
        for st in steps:
            if st["op"] == "system" and not TEXT_OK.match(st["after"] or ""):
                raise ChangeError(f"system {st['field']}: at most 24 letters, digits, spaces and . _ - on this switch")
            if st["op"] == "port":
                p = next((x for x in state["ports"] if x["id"] == st["target"]), None)
                if p and p["extra"]["locked"]:
                    raise ChangeError(f"port {st['target']} is in a trunk ({p['extra']['trunk']}): change the trunk's ports together on the switch")

    def apply(self, steps, state):
        with self.web.session() as s:
            cfg, sysd = self._read(s)    # the state as it is now, in this session
            want = {n: dict(p) for n, p in cfg["ports"].items()}
            want_sys = dict(sysd)
            for st in steps:
                if st["op"] == "system":
                    want_sys[st["field"]] = st["after"]
                    continue
                n = int(st["target"])
                if st["field"] == "speed":
                    if st["after"] not in SPEED_CODE:
                        raise DriverError(f"speed {st['after']!r} is not a setting of this switch")
                    want[n]["code"] = SPEED_CODE[st["after"]]
                elif st["field"] == "flowControl":
                    want[n]["fc"] = st["after"] == "on"
                else:
                    raise DriverError(f"this switch can't change {st['field']}")
            if want != cfg["ports"]:
                s.post("/ports/ports_config.html", ports_form({"ports": want, "jumbo": cfg["jumbo"]}))
                got = parse_ports_config(s.get("/ports/ports_config.html"))
                if got["ports"] != want or got["jumbo"] != cfg["jumbo"]:
                    off = [str(n) for n in want if got["ports"].get(n) != want[n]]
                    raise DriverError(f"the port settings did not come out as sent (ports {', '.join(off) or 'jumbo'})")
            if want_sys != sysd:
                s.post("/system/system_name.html", system_form(want_sys))
                if parse_system_name(s.get("/system/system_name.html")) != want_sys:
                    raise DriverError("the system name/location/contact did not come out as sent")

    # --- network management reads (never write; SNMP first: it can't get in a person's way) ---------------------
    def _web_page(self, path):
        with self.web.session() as s:
            return s.get(path)

    def _ports_by_if(self):
        """{ifIndex: port id} for the front ports."""
        return {idx: p for idx, d in _snmp.column(self.snmp, _snmp.IF_COLS["descr"]).items()
                if (p := port_of_ifdescr(_snmp.txt(d)))}

    def inventory(self):
        inv, busy = {}, False
        if self.snmp:
            sysd = _snmp.system(self.snmp)
            sd = parse_sysdescr(sysd["descr"])
            chassis = next((e for e in _snmp.entities(self.snmp) if e.get("class") == "chassis"), {})
            inv = {"model": sd["model"] or chassis.get("model") or None, "firmware": sd["firmware"] or chassis.get("sw") or None,
                   "serial": chassis.get("serial") or None, "hw_rev": chassis.get("hw") or None, "uptime_s": sysd["uptime_s"]}
        if self.web_enabled and (not inv.get("serial") or not inv.get("hw_rev")):
            try:
                w = parse_status_pairs(self._web_page("/status/status_ov.html"))
                inv.setdefault("model", None)
                inv.update({k: inv.get(k) or w.get(label) or None for k, label in (
                    ("serial", "Serial Number"), ("hw_rev", "Hardware Version"), ("firmware", "Software Version"))})
                if not inv["model"]:
                    inv["model"] = parse_sysdescr(w.get("Product Name") or w.get("System Description") or "")["model"] or None
            except DriverError as e:
                if not self.snmp:
                    raise
                busy = e.busy   # SNMP had the rest: answer without the web part
        out = inventory_shape(vendor="HP", poe=None, modules=[], **inv)
        if busy:
            out["extra"] = {"web": "busy: a person is logged in, serial/hw rev not read"}
        return out

    def neighbors(self):
        if self.snmp:
            return [neighbor_shape(**n) for n in _snmp.lldp_neighbors(
                self.snmp, lambda local, pid, pdesc: port_of_ifdescr(pdesc) or (pid if pid.isdigit() else local))]
        if self.web_enabled:
            return parse_lldp_page(self._web_page("/lldp/lldptbl.html"))
        return None

    def macs(self):
        if not self.snmp:
            return None
        ports = self._ports_by_if()
        return _snmp.fdb(self.snmp, ports.get)

    def metrics(self):
        if not self.snmp:
            return None
        sysd = _snmp.system(self.snmp)
        rows = _snmp.interfaces(self.snmp)
        ports = []
        for idx, r in rows.items():
            p = port_of_ifdescr(_snmp.txt(r.get("descr")))
            if p:
                ports.append(shaped(PORT_METRIC_KEYS, port=p, poe_w=None, **_snmp.if_metrics(r)))
        ports.sort(key=lambda x: int(x["port"]))
        return {"ports": ports, "device": shaped(DEVICE_METRIC_KEYS, uptime_s=sysd["uptime_s"])}

    CONFIG_FILE = "/system/cfgdownload.htm"   # the web UI's "Download Configuration" (a POST that only downloads)

    def export_config(self):
        """The configuration as text. The firmware's own config file (System → Configuration File Transfer →
        Download) is BINARY and holds the password and SNMP communities in clear, so it is never stored: only its
        size and a SHA-256 over it (with the known secrets masked first) go in, so any change shows. The readable
        part comes from the web pages: system name/location/contact, per-port speed/flow control, jumbo frames, the
        VLAN list and per-port PVID/frame types/ingress filter (one web session; busy when a person is logged in)."""
        import hashlib
        from .. import configs
        with self.web.session() as s:
            cfg, sysd = self._read(s)
            vl = parse_vlan_pconf(s.get("/vlans/vlan_pconf.html"))
            try:
                blob = s.post(self.CONFIG_FILE, {"_submit": "Apply"}).encode("latin-1")
            except DriverError as e:
                if e.busy:
                    raise
                blob = None
        sections = [("/system", [{k: sysd.get(k) or "" for k in ("name", "location", "contact")}]),
                    ("/ports", [{"port": str(n), "speed": CODE_SPEED.get(p["code"], p["code"]),
                                 "flow-control": "on" if p["fc"] else "off", **({"trunk": p["trunk"]} if p.get("trunk") else {})}
                                for n, p in sorted(cfg["ports"].items())] + [{"jumbo-frames": "on" if cfg["jumbo"] else "off"}]),
                    ("/vlans", [{"vlan-ids": ",".join(vl["vids"]) or ""}]),
                    ("/vlans/ports", [{k.replace("_", "-"): v for k, v in p.items()} for p in vl["ports"]])]
        if blob is not None and blob[:4] != b"<htm" and blob[:5].lower() != b"<html":
            masked = blob
            for sec in (self.web.password, getattr(self.snmp, "community", "")):
                if sec and len(sec) >= 3:
                    masked = masked.replace(sec.encode("latin-1", "replace"), b"\0" * len(sec))
            sections.append(("/config-file", [{"size": len(blob), "sha256": hashlib.sha256(masked).hexdigest()}]))
        else:
            sections.append(("/config-file", ["# not read (the download did not answer with a config file)"]))
        return configs.render(f"{sysd.get('name') or 'hp1810g'}: HP ProCurve 1800 (web UI)", sections, notes=(
            "read from the web UI by Labradoor netmgmt; the switch's own config file is binary and holds secrets in "
            "clear: only its size + SHA-256 (known secrets masked) are kept",
            "not in the text: per-VLAN membership (a page only a POST shows), SNMP and password settings"))

    def firmware(self):
        """Read-only: the running firmware (SNMP sysDescr, else the web status page)."""
        inv = self.inventory()
        return {"current": inv.get("firmware"), "model": inv.get("model"), "boot": None, "channel": None,
                "latest_seen_by_device": None, "device_status": None}

    def probe(self):
        detail, info = [], {"vendor": "HP"}
        if self.snmp:
            try:
                sysd = _snmp.system(self.snmp)
            except DriverError as e:
                return probe_fail(e, vendor="HP")
            sd = parse_sysdescr(sysd["descr"])
            if not sd["part"]:
                return probe_fail(f"SNMP answers, but this is not an HP 1800/1810G ({sysd['descr'][:80]!r})")
            info.update(model=sd["model"], firmware=sd["firmware"] or None)
            detail.append(f"SNMP ok: {sysd['descr']}")
        if self.web_enabled:
            try:
                with self.web.session():
                    pass
                detail.append("web login ok")
            except DriverError as e:
                if not e.busy:
                    return probe_fail(f"{'; '.join(detail + [str(e)])}", **info)
                detail.append("web UI in use by a person right now (password not tested)")
                return probe_ok("; ".join(detail), busy=True, **info)
        if not detail:
            return probe_fail("neither SNMP (community) nor the web UI (url) is configured")
        return probe_ok("; ".join(detail), **info)

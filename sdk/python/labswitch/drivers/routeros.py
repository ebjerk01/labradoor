"""MikroTik RouterOS 7 (CRS/CSS3xx in RouterOS mode, hEX, CCR …) over the REST API (/rest, www or www-ssl service).

Read: /interface, /interface/ethernet (+ poe), /interface/bridge (+ port, vlan), /system/identity, /system/resource.
Write (every step is one REST call):
    description     PATCH /interface/ethernet/<id> comment
    enabled         PATCH /interface/ethernet/<id> disabled
    speed           PATCH /interface/ethernet/<id> auto-negotiation (+ speed)
    flowControl     PATCH /interface/ethernet/<id> rx-flow-control, tx-flow-control
    poe             PATCH /interface/ethernet/poe/<id> poe-out auto-on|off  (forced-on is never offered)
    pvid            PATCH /interface/bridge/port/<id> pvid                       } only on a bridge with
    untagged/tagged PATCH /interface/bridge/vlan/<id> untagged/tagged lists      } vlan-filtering=yes
    poe-cycle       POST  /interface/ethernet/poe/power-cycle numbers, duration=5s
    system name     POST  /system/identity/set name

Network management reads (optional driver methods, docs/switches.md):
    inventory   /system/resource, /system/routerboard (serial, model), /system/health (temperature, PoE watts),
                /interface/ethernet/monitor once on sfp* ports (modules)
    neighbors   /ip/neighbor (LLDP, CDP and MNDP in one table; `discovered-by` says which)
    macs        /interface/bridge/host (local entries = the switch's own: left out)
    metrics     /interface (rx/tx-byte, -error, -drop, running), /interface/ethernet/monitor once (rate),
                /interface/ethernet/poe/monitor once (poe-out-power), /system/resource, /system/health
    probe       /system/resource
The two monitor calls are POSTs with once="" that only read (tools/record-fixtures allows exactly those).

Rollback ("device"): RouterOS has safe mode only in an interactive terminal/winbox session, not in REST. So before a
risky change the driver adds a /system/scheduler entry `lab-rollback-<change id>` whose script sets every touched
value back and then removes itself; keeping the change deletes it. If the change cuts the lab off from the switch,
the switch still reverts on its own. The REST user needs the policies read, write, test, api, rest-api (test for
the PoE power-cycle; scheduler scripts run with read,write,test).
"""
import base64
import json
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

from ..model import SPEEDS, ChangeError, caps, port_by_id
from .base import (DEVICE_METRIC_KEYS, PORT_METRIC_KEYS, Driver, DriverError, inventory_shape, neighbor_shape, norm_mac,
                   probe_fail, probe_ok, shaped)

SPEED_RAW = {"10-half": "10M-baseT-half", "10-full": "10M-baseT-full", "100-half": "100M-baseT-half",
             "100-full": "100M-baseT-full", "1000-full": "1G-baseT-full"}
RAW_SPEED = {v: k for k, v in SPEED_RAW.items()}
POE_RAW = {"on": "auto-on", "off": "off", "forced": "forced-on"}
RAW_POE = {v: k for k, v in POE_RAW.items()}
READ_CACHE_S = 3.0

# export_config(): the menus read (GET), and the properties asked for (None = all, minus EXPORT_DROP)
EXPORT_MENUS = (
    ("/system/identity", None),
    ("/system/clock", "time-zone-name,time-zone-autodetect"),
    ("/system/ntp/client", None),
    ("/system/ntp/client/servers", None),
    ("/system/logging", None),
    ("/system/logging/action", None),
    ("/system/scheduler", "name,start-date,start-time,interval,on-event,policy,disabled,comment"),
    ("/system/routerboard/settings", None),
    ("/interface", "name,type,mtu,l2mtu,disabled,comment"),
    ("/interface/ethernet", "name,default-name,mtu,l2mtu,advertise,auto-negotiation,speed,full-duplex,rx-flow-control,"
                            "tx-flow-control,disabled,comment,arp,loop-protect,sfp-shutdown-temperature,bandwidth"),
    ("/interface/ethernet/poe", "name,poe-out,poe-priority,poe-lldp-enabled,power-cycle-ping-enabled,"
                                "power-cycle-ping-address,power-cycle-ping-timeout,power-cycle-interval"),
    ("/interface/ethernet/switch", "name,type,mirror-source,mirror-target,mirror-egress-target,l3-hw-offloading,"
                                   "qos-hw-offloading,cpu-flow-control"),
    ("/interface/bridge", None),
    ("/interface/bridge/settings", None),
    ("/interface/bridge/port", None),
    ("/interface/bridge/vlan", None),
    ("/interface/vlan", None),
    ("/interface/list", None),
    ("/interface/list/member", None),
    ("/ip/address", "address,network,interface,disabled,comment"),
    ("/ip/route", None),
    ("/ip/dns", "servers,allow-remote-requests,cache-size,cache-max-ttl,use-doh-server,verify-doh-cert"),
    ("/ip/dhcp-client", "interface,disabled,add-default-route,default-route-distance,use-peer-dns,use-peer-ntp,comment"),
    ("/ip/service", "name,port,address,disabled,certificate,tls-version,max-sessions"),
    ("/ip/firewall/filter", None),
    ("/ip/firewall/nat", None),
    ("/ip/neighbor/discovery-settings", None),
    ("/snmp", None),
    ("/snmp/community", "name,addresses,read-access,write-access,security,authentication-protocol,"
                        "encryption-protocol,disabled"),
    ("/user", "name,group,address,disabled,comment"),
    ("/user/group", "name,policy,skin,comment"),
    ("/tool/romon", None),
    ("/tool/mac-server", None),
    ("/tool/mac-server/mac-winbox", None),
)
# status, counters and per-boot values: never part of the configuration text
EXPORT_DROP = re.compile(
    r"^(?:\.id|\.nextid|\.about|running|slave|dynamic|invalid|inactive|active|builtin|actual-.*|current-.*|last-.*"
    r"|link-downs|.*-(?:bytes?|packets?|drops?|errors?)|bytes|packets|fp-.*|run-count|next-run|debug-info|hw-offload"
    r"|hw-offload-group|status|uptime|age|immediate-gw|gateway-status|edge-port|edge-port-discovery"
    r"|external-fdb-status|forwarding|learning|role|root-path-cost|sending-rstp|port-number|designated-.*"
    r"|vrf-interface|local-address|hw-offloaded|.*-status|mac-address|fast-path|.*-transitions|connection"
    r"|(?:rx|tx)-(?:bpdu|tc)|topology-changes|point-to-point-port|port-id)$")


def expand(s):
    """'10,20-22' → [10, 20, 21, 22]"""
    out = []
    for x in str(s or "").split(","):
        m = re.match(r"^\s*(\d+)\s*(?:-\s*(\d+))?\s*$", x)
        if m:
            a, b = int(m.group(1)), int(m.group(2) or m.group(1))
            out += list(range(a, min(b, a + 4094) + 1))
    return out


def _list(s):
    return [x for x in str(s or "").split(",") if x]


_DUR = {"w": 604800, "d": 86400, "h": 3600, "m": 60, "s": 1, "ms": 0.001, "us": 0.000001}


def parse_duration(s):
    """RouterOS durations: '1w2d03:04:05', '3d4h5m6s', '5s120ms', '00:01:02' → whole seconds (None when unreadable)."""
    s = str(s or "").strip()
    if not s:
        return None
    total, rest = 0.0, s
    m = re.search(r"(\d+):(\d{1,2}):(\d{1,2})$", rest)
    if m:
        total += int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
        rest = rest[:m.start()]
    parts = re.findall(r"(\d+(?:\.\d+)?)(ms|us|w|d|h|m|s)", rest)
    if re.sub(r"(\d+(?:\.\d+)?)(ms|us|w|d|h|m|s)", "", rest).strip():
        return None
    total += sum(float(n) * _DUR[u] for n, u in parts)
    return int(total)


def parse_rate(s):
    """'1Gbps' / '100Mbps' / '2.5Gbps' / '10M' → Mbit/s (int), None when unreadable."""
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*([GMk]?)(?:bps|b/s|bit/s)?\s*$", str(s or ""), re.I)
    if not m:
        return None
    n = float(m.group(1)) * {"g": 1000, "m": 1, "k": 0.001, "": 0.000001}[m.group(2).lower()]
    return int(round(n))


def _num(v, cast=float):
    try:
        return cast(v)
    except (TypeError, ValueError):
        return None


def _health(rows):
    """/system/health: RouterOS 7 rows [{name, value, type}] or the RouterOS 6 dict → {name: value}."""
    if isinstance(rows, dict):
        return {k: v for k, v in rows.items() if not k.startswith(".")}
    return {r.get("name"): r.get("value") for r in rows or [] if isinstance(r, dict) and r.get("name")}


TEMP_KEYS = ("temperature", "cpu-temperature", "board-temperature1", "switch-temperature", "sfp-temperature")
PROTO_ORDER = ("lldp", "cdp", "mndp")


def rsc(s):
    """A RouterOS script string literal."""
    s = str(s)
    for a, b in (("\\", "\\\\"), ('"', '\\"'), ("$", "\\$"), ("?", "\\?")):
        s = s.replace(a, b)
    return f'"{s}"'


class Rest:
    def __init__(self, url, username, password, verify_tls=True, timeout=15):
        self.base = url.rstrip("/") + "/rest"
        self.auth = "Basic " + base64.b64encode(f"{username}:{password}".encode()).decode()
        self.ctx = None
        if self.base.startswith("https"):
            self.ctx = ssl.create_default_context()
            if not verify_tls:
                self.ctx.check_hostname = False
                self.ctx.verify_mode = ssl.CERT_NONE
        self.timeout = timeout

    def raw(self, method, path, query="", body=None):
        """→ (status, bytes). Never raises for HTTP errors; OSError when unreachable."""
        url = self.base + path + ("?" + query if query else "")
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": self.auth, "Accept": "application/json", "User-Agent": "labradoor-switch",
            **({"Content-Type": "application/json"} if data is not None else {})})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=self.ctx) as r:
                return r.status, r.read(16 << 20)
        except urllib.error.HTTPError as e:
            return e.code, e.read(65536)

    def call(self, method, path, body=None, query=""):
        try:
            code, data = self.raw(method, path, query, body)
        except OSError as e:
            raise DriverError(f"switch unreachable ({e.__class__.__name__})") from None
        if code == 401:
            raise DriverError("the switch refused the login (user/password, or the user's address restriction)")
        try:
            obj = json.loads(data or b"null")
        except ValueError:
            obj = None
        if code >= 400:
            msg = (obj or {}).get("detail") or (obj or {}).get("message") if isinstance(obj, dict) else None
            if msg and "permission" in msg:
                msg += " (the RouterOS user's group lacks a policy for this)"
            raise DriverError(f"RouterOS {method} {path}: {msg or code}")
        return obj


class RouterOS(Driver):
    name, vendor = "routeros", "MikroTik"
    detect = {"sys_object_id": ["1.3.6.1.4.1.14988"],
              "sys_descr": [r"^RouterOS\b"],
              "lldp_sys_desc": [r"^MikroTik RouterOS\b"],
              "http": [r"<title>\s*RouterOS router configuration page\s*</title>", r"\bwebfig\b"],
              "ssh_banner": [r"^SSH-2\.0-ROSSSH\b"],
              "rest": "GET /rest/system/resource answers JSON with board-name and version",
              "verified": ["lldp_sys_desc", "rest"]}

    def __init__(self, url="", username="", password="", verify_tls=True, rest=None, clock=time.monotonic):
        self.rest = rest or Rest(url, username, password, verify_tls)
        self.clock = clock
        self._cache = (0.0, None)
        self._vf = False

    # --- read -----------------------------------------------------------------------------------------------
    def caps(self):
        return caps(port={"enabled": True, "description": 64, "speed": list(SPEEDS), "flowControl": ["on", "off", "auto"],
                          "poe": ["on", "off"], "pvid": self._vf, "vlans": self._vf},
                    poeCycle=True, system=["name"], rollback="device", save="auto")

    def _get(self, path, props, soft=False):
        try:
            return self.rest.call("GET", path, query=urllib.parse.urlencode({".proplist": props})) or []
        except DriverError:
            if soft:
                return []
            raise

    def read(self, fresh=True):
        at, cached = self._cache
        if cached is not None and not fresh and self.clock() - at < READ_CACHE_S:
            return cached
        g = self._get
        ident = self.rest.call("GET", "/system/identity") or {}
        res = self.rest.call("GET", "/system/resource") or {}
        ifs = g("/interface", ".id,name,type,running,disabled,comment")
        eth = g("/interface/ethernet", ".id,name,auto-negotiation,speed,rx-flow-control,tx-flow-control")
        poe = g("/interface/ethernet/poe", ".id,name,poe-out", soft=True)
        brs = g("/interface/bridge", ".id,name,vlan-filtering")
        bps = g("/interface/bridge/port", ".id,interface,bridge,pvid,disabled")
        bvs = g("/interface/bridge/vlan", ".id,bridge,vlan-ids,tagged,untagged,dynamic,disabled,comment")
        st = self.model(ident, res, ifs, eth, poe, brs, bps, bvs)
        self._vf = bool(st["vlanFiltering"])
        self._cache = (self.clock(), st)
        return st

    @staticmethod
    def model(ident, res, ifs, eth, poe, brs, bps, bvs):
        E = {x.get("name"): x for x in eth}
        P = {x.get("name"): x for x in poe}
        BP = {x.get("interface"): x for x in bps if x.get("disabled") != "true"}
        VF = {x.get("name"): x.get("vlan-filtering") == "true" for x in brs}
        entries = [{"id": v[".id"], "bridge": v.get("bridge"), "ids": expand(v.get("vlan-ids")), "tagged": _list(v.get("tagged")),
                    "untagged": _list(v.get("untagged")), "comment": v.get("comment") or ""}
                   for v in bvs if v.get("dynamic") != "true" and v.get("disabled") != "true" and v.get(".id")]
        ports = []
        for i, x in enumerate(i for i in ifs if i.get("type") == "ether" and i.get("name") in E):
            n, e = x["name"], E[x["name"]]
            bp = BP.get(n)
            vf = bool(bp) and VF.get(bp.get("bridge"), False)
            rx, tx = e.get("rx-flow-control"), e.get("tx-flow-control")
            p = P.get(n)
            ports.append({
                "id": n, "index": i, "description": x.get("comment") or "", "enabled": x.get("disabled") != "true",
                "up": x.get("running") == "true",
                "speedSetting": "auto" if e.get("auto-negotiation") != "false" else RAW_SPEED.get(e.get("speed"), e.get("speed") or ""),
                "flowControl": rx if rx == tx else f"{rx}/{tx}",
                "pvid": int(bp["pvid"]) if vf and str(bp.get("pvid") or "").isdigit() else None,
                "untagged": sorted({i for v in entries if v["bridge"] == bp.get("bridge") and n in v["untagged"] for i in v["ids"]}) if vf else [],
                "tagged": sorted({i for v in entries if v["bridge"] == bp.get("bridge") and n in v["tagged"] for i in v["ids"]}) if vf else [],
                "poe": {"setting": RAW_POE.get(p.get("poe-out"), p.get("poe-out"))} if p else None,
                "extra": {"ethId": e.get(".id"), "poeId": p.get(".id") if p else None, "bridge": bp.get("bridge") if bp else None,
                          "bportId": bp.get(".id") if bp else None, "vlanFiltering": vf},
            })
        vlans = {}
        for v in entries:
            for i in v["ids"]:
                r = vlans.setdefault((v["bridge"], i), {"id": i, "bridge": v["bridge"], "name": v["comment"], "untagged": set(), "tagged": set()})
                r["untagged"].update(v["untagged"])
                r["tagged"].update(v["tagged"])
        return {
            "device": {"driver": "routeros", "vendor": "MikroTik", "model": res.get("board-name") or "",
                       "firmware": str(res.get("version") or "").replace(" (stable)", ""), "name": ident.get("name") or "",
                       "cpu": int(res["cpu-load"]) if str(res.get("cpu-load", "")).isdigit() else None},
            "ports": ports,
            "vlans": [{**r, "untagged": sorted(r["untagged"]), "tagged": sorted(r["tagged"])} for r in sorted(vlans.values(), key=lambda r: (r["bridge"], r["id"]))],
            "vlanFiltering": any(VF.get((BP.get(p["id"]) or {}).get("bridge"), False) for p in ports),
            "extra": {"bridgeVlans": entries},
        }

    # --- VLAN membership: per-port VLAN lists → bridge VLAN entry edits -----------------------------------
    @staticmethod
    def vlan_edits(state, port_id, field, want, entries=None):
        """→ [(entry id, field, new member list)] that make `port_id`'s `field` (untagged/tagged) VLANs exactly `want`.
        Raises ChangeError when an entry groups several VLANs and only some are wanted, or a VLAN has no entry."""
        p = port_by_id(state, port_id)
        br = (p or {}).get("extra", {}).get("bridge")
        if not p or not br or not p["extra"].get("vlanFiltering"):
            raise ChangeError(f"{port_id} is not on a bridge with VLAN filtering")
        want = set(want)
        entries = entries if entries is not None else state["extra"]["bridgeVlans"]
        mine = [v for v in entries if v["bridge"] == br]
        missing = want - {i for v in mine for i in v["ids"]}
        if missing:
            raise ChangeError(f"VLAN {', '.join(map(str, sorted(missing)))} has no bridge VLAN entry on {br}: add it on the switch first")
        out = []
        for v in mine:
            ids = set(v["ids"])
            if ids & want and not ids <= want:
                raise ChangeError(f"VLANs {','.join(map(str, sorted(ids)))} share one bridge entry ({v['id']}): change them together")
            has, should = port_id in v[field], ids <= want
            if has != should:
                members = [x for x in v[field] if x != port_id] + ([port_id] if should else [])
                out.append((v["id"], field, members))
        return out

    def _vlan_plan(self, steps, state):
        """All bridge-entry edits for the VLAN steps, applied to a working copy in order → [(entry id, field, list)]."""
        entries = [dict(v, tagged=list(v["tagged"]), untagged=list(v["untagged"])) for v in state["extra"]["bridgeVlans"]]
        by_id = {v["id"]: v for v in entries}
        out = []
        for s in steps:
            if s["field"] in ("untagged", "tagged") and s["op"] == "port":
                for eid, f, members in self.vlan_edits(state, s["target"], s["field"], s["after"], entries):
                    by_id[eid][f] = members
                    out.append((eid, f, members))
        return out, entries

    def check(self, steps, state):
        self._vlan_plan(steps, state)
        for s in steps:
            p = port_by_id(state, s["target"])
            if s["field"] == "pvid" and not (p and p["extra"].get("bportId") and p["extra"].get("vlanFiltering")):
                raise ChangeError(f"{s['target']} is not on a bridge with VLAN filtering")
            if s["field"] in ("poe",) and not (p and p["extra"].get("poeId")):
                raise ChangeError(f"{s['target']} has no PoE")

    # --- write ------------------------------------------------------------------------------------------------
    @staticmethod
    def _eth_body(field, v):
        if field == "description":
            return {"comment": v}
        if field == "enabled":
            return {"disabled": "false" if v else "true"}
        if field == "speed":
            return {"auto-negotiation": "true"} if v == "auto" else {"auto-negotiation": "false", "speed": SPEED_RAW.get(v, v)}
        if field == "flowControl":
            rx, _, tx = str(v).partition("/")
            return {"rx-flow-control": rx, "tx-flow-control": tx or rx}
        raise ChangeError(f"unknown field {field}")

    def apply(self, steps, state):
        vlan_edits, _ = self._vlan_plan(steps, state)
        vlan_done = False
        for s in steps:
            f, v = s["field"], s["after"]
            if s["op"] == "system":
                self.rest.call("POST", "/system/identity/set", {"name": v})
                continue
            p = port_by_id(state, s["target"])
            x = p["extra"]
            if s["op"] == "poe-cycle":
                self.rest.call("POST", "/interface/ethernet/poe/power-cycle", {"numbers": p["id"], "duration": "5s"})
            elif f in ("description", "enabled", "speed", "flowControl"):
                self.rest.call("PATCH", f"/interface/ethernet/{x['ethId']}", self._eth_body(f, v))
            elif f == "poe":
                self.rest.call("PATCH", f"/interface/ethernet/poe/{x['poeId']}", {"poe-out": POE_RAW.get(v, v)})
            elif f == "pvid":
                self.rest.call("PATCH", f"/interface/bridge/port/{x['bportId']}", {"pvid": str(v)})
            elif f in ("untagged", "tagged"):
                if not vlan_done:   # all VLAN steps at once, in the order computed
                    for eid, ef, members in vlan_edits:
                        self.rest.call("PATCH", f"/interface/bridge/vlan/{eid}", {ef: ",".join(members)})
                    vlan_done = True
            else:
                raise DriverError(f"unknown field {f}")
        self._cache = (0.0, None)

    # --- rollback timer on the switch ---------------------------------------------------------------------
    @staticmethod
    def sched_name(cid):
        return f"lab-rollback-{cid}"

    def undo_script(self, cid, undo, state):
        """RouterOS script that sets every value in `undo` back (as it is in `state`, before the change), then
        removes its own scheduler entry."""
        lines = []
        forward = [{**s, "before": s["after"], "after": s["before"]} for s in reversed(undo)]
        vlan_entries = {eid for eid, _, _ in self._vlan_plan(forward, state)[0]}
        for v in state["extra"]["bridgeVlans"]:
            if v["id"] in vlan_entries:
                lines.append(f"/interface bridge vlan set {v['id']} tagged={rsc(','.join(v['tagged']))} untagged={rsc(','.join(v['untagged']))}")
        for s in undo:
            f, v, t = s["field"], s["after"], s["target"]
            if s["op"] == "system":
                lines.append(f"/system identity set name={rsc(v)}")
            elif f in ("description", "enabled", "speed", "flowControl"):
                body = self._eth_body(f, v)
                body = {k: ({"true": "yes", "false": "no"}.get(b, b) if k in ("disabled", "auto-negotiation") else b) for k, b in body.items()}
                lines.append(f"/interface ethernet set [find name={rsc(t)}] " + " ".join(f"{k}={rsc(b)}" for k, b in body.items()))
            elif f == "poe":
                lines.append(f"/interface ethernet poe set [find name={rsc(t)}] poe-out={POE_RAW.get(v, v)}")
            elif f == "pvid":
                br = port_by_id(state, t)["extra"]["bridge"]
                lines.append(f"/interface bridge port set [find interface={rsc(t)} and bridge={rsc(br)}] pvid={int(v)}")
        lines.append(f"/system scheduler remove [find name={rsc(self.sched_name(cid))}]")
        return "\n".join(lines)

    def arm(self, cid, undo, state, seconds):
        script = self.undo_script(cid, undo, state)
        self.rest.call("PUT", "/system/scheduler", {
            "name": self.sched_name(cid), "interval": f"{int(seconds)}s", "on-event": script,
            "policy": "read,write,test", "comment": f"labradoor: undoes change {cid} unless it is kept"})
        got = self.rest.call("GET", "/system/scheduler", query=urllib.parse.urlencode({"name": self.sched_name(cid)})) or []
        if not got:
            raise DriverError("the rollback scheduler entry did not appear")
        return f"scheduler {self.sched_name(cid)} (next run {got[0].get('next-run') or '?'})"

    def disarm(self, cid):
        got = self.rest.call("GET", "/system/scheduler", query=urllib.parse.urlencode({"name": self.sched_name(cid)})) or []
        for x in got:
            self.rest.call("DELETE", f"/system/scheduler/{x['.id']}")

    def export_config(self):
        """The configuration as text, from REST GETs only (REST has no /export: `POST /rest/export` answers [] on
        7.19, and `/export file=` would write a file on the switch). Every menu in EXPORT_MENUS is read, status and
        counters are left out, dynamic rows skipped, secret-named values redacted (labswitch.configs)."""
        from .. import configs
        res = self.rest.call("GET", "/system/resource") or {}
        ident = self.rest.call("GET", "/system/identity") or {}
        sections = []
        for menu, props in EXPORT_MENUS:
            try:
                q = urllib.parse.urlencode({".proplist": props + ",dynamic,connection"}) if props else ""
                got = self.rest.call("GET", menu, query=q)
            except DriverError as e:
                if getattr(e, "busy", False):
                    raise
                continue   # not on this model / version / package: left out
            rows = got if isinstance(got, list) else [got] if isinstance(got, dict) else []
            keep = []
            for r in rows:
                if not isinstance(r, dict) or "true" in (str(r.get("dynamic")), str(r.get("builtin")), str(r.get("connection"))):
                    continue
                keep.append(configs.redact_row({k: v for k, v in r.items() if not EXPORT_DROP.match(k)}))
            sections.append((menu, keep))
        title = (f"{ident.get('name') or 'routeros'}: {res.get('board-name') or 'RouterOS'}, RouterOS "
                 f"{str(res.get('version') or '?').split(' ')[0]}")
        return configs.render(title, sections, notes=(
            "configuration read over the REST API (GET only) by Labradoor netmgmt; not a RouterOS /export script",
            "status and counters left out, dynamic entries skipped, secrets <redacted>"))

    def firmware(self):
        """Read-only: what runs and what RouterOS itself says about updates (it never checks or installs here)."""
        res = self.rest.call("GET", "/system/resource") or {}
        rb = self._soft("GET", "/system/routerboard") or {}
        pk = self._soft("GET", "/system/package/update") or {}
        cur = str(res.get("version") or "")
        m = re.search(r"\((\w+)\)", cur)
        return {"current": cur.split(" ")[0] or None, "channel": (pk.get("channel") or (m.group(1) if m else None)),
                "boot": rb.get("current-firmware") or None, "boot_upgrade": rb.get("upgrade-firmware") or None,
                "latest_seen_by_device": pk.get("latest-version") or None,
                "device_status": pk.get("status") or None, "arch": res.get("architecture-name") or None,
                "model": res.get("board-name") or None}

    # --- network management reads (never write) ----------------------------------------------------------------
    def _soft(self, method, path, body=None, query=""):
        """A read that may not exist on this model or version (no PoE, no routerboard): None instead of an error."""
        try:
            return self.rest.call(method, path, body, query=query)
        except DriverError:
            return None

    def _monitor(self, path, names):
        """`monitor once` for these ports → {name: row}. A POST that only reads."""
        if not names:
            return {}
        rows = self._soft("POST", path, {"numbers": ",".join(names), "once": ""}) or []
        return {r.get("name"): r for r in rows if isinstance(r, dict)}

    def _ethers(self):
        rows = self._get("/interface", "name,type,running,disabled,comment,rx-byte,tx-byte,rx-error,tx-error,rx-drop,tx-drop")
        return [r for r in rows if r.get("type") == "ether" and r.get("name")]

    def inventory(self):
        res = self.rest.call("GET", "/system/resource") or {}
        rb = self._soft("GET", "/system/routerboard") or {}
        health = _health(self._soft("GET", "/system/health"))
        names = [r["name"] for r in self._ethers()]
        sfp = [n for n in names if re.match(r"^(q?sfp|combo)", n)]
        modules = []
        for n, m in sorted(self._monitor("/interface/ethernet/monitor", sfp).items()):
            if m.get("sfp-module-present") == "true":
                modules.append({"slot": n, "kind": "sfp", "vendor": m.get("sfp-vendor-name") or None,
                                "model": m.get("sfp-vendor-part-number") or None, "serial": m.get("sfp-vendor-serial") or None})
        poe = None
        poe_ports = self._soft("GET", "/interface/ethernet/poe", query=urllib.parse.urlencode({".proplist": "name"}))
        if poe_ports:
            used = _num(health.get("poe-out-consumption"))
            if used is None:
                mon = self._monitor("/interface/ethernet/poe/monitor", [p["name"] for p in poe_ports if p.get("name")])
                used = round(sum(_num(m.get("poe-out-power")) or 0.0 for m in mon.values()), 1) if mon else None
            poe = {"budget_w": None, "used_w": used}   # RouterOS has no budget property: the model's datasheet has it
        return inventory_shape(
            vendor="MikroTik", model=rb.get("model") or res.get("board-name") or None, serial=rb.get("serial-number") or None,
            firmware=str(res.get("version") or "").replace(" (stable)", "").split(" ")[0] or None,
            hw_rev=rb.get("revision") or None, uptime_s=parse_duration(res.get("uptime")), poe=poe, modules=modules)

    def neighbors(self):
        rows = self.rest.call("GET", "/ip/neighbor") or []
        ether = {r["name"] for r in self._ethers()}
        out = []
        for r in rows:
            ifs = _list(r.get("interface"))
            local = next((i for i in ifs if i in ether), ifs[0] if ifs else None)
            by = _list(r.get("discovered-by"))
            proto = next((p for p in PROTO_ORDER if p in by), "mndp")
            desc = r.get("system-description") or " ".join(x for x in (r.get("platform"), r.get("version"), r.get("board")) if x)
            out.append(neighbor_shape(
                local_port=local, chassis_id=r.get("mac-address") or r.get("identity") or None,
                port_id=r.get("interface-name") or None, port_desc=None, sys_name=r.get("identity") or None,
                sys_desc=desc or None, mgmt_addr=r.get("address4") or r.get("address") or r.get("address6") or None,
                caps=r.get("system-caps-enabled") or r.get("system-caps") or "", proto=proto))
        return out

    def macs(self):
        rows = self._get("/interface/bridge/host", "mac-address,on-interface,vid,dynamic,local,invalid,disabled")
        out = []
        for r in rows:
            mac = norm_mac(r.get("mac-address"))
            if not mac or r.get("local") == "true" or r.get("invalid") == "true" or r.get("disabled") == "true":
                continue
            out.append({"mac": mac, "vlan": _num(r.get("vid"), int), "port": r.get("on-interface") or None,
                        "dynamic": r.get("dynamic") == "true" if r.get("dynamic") is not None else None})
        out.sort(key=lambda m: (m["port"] or "", m["vlan"] or 0, m["mac"]))
        return out

    def metrics(self):
        res = self.rest.call("GET", "/system/resource") or {}
        health = _health(self._soft("GET", "/system/health"))
        ifs = self._ethers()
        names = [r["name"] for r in ifs]
        mon = self._monitor("/interface/ethernet/monitor", [r["name"] for r in ifs if r.get("running") == "true"])
        poe_ports = self._soft("GET", "/interface/ethernet/poe", query=urllib.parse.urlencode({".proplist": "name"})) or []
        poe = self._monitor("/interface/ethernet/poe/monitor", [p["name"] for p in poe_ports if p.get("name") in names])
        ports = []
        for r in ifs:
            n, up = r["name"], r.get("running") == "true"
            pm = poe.get(n)
            ports.append(shaped(PORT_METRIC_KEYS, port=n, up=up, rx_bytes=_num(r.get("rx-byte"), int),
                                tx_bytes=_num(r.get("tx-byte"), int), rx_err=_num(r.get("rx-error"), int),
                                tx_err=_num(r.get("tx-error"), int), rx_disc=_num(r.get("rx-drop"), int),
                                tx_disc=_num(r.get("tx-drop"), int),
                                speed_mbps=(parse_rate((mon.get(n) or {}).get("rate")) if up else 0),
                                poe_w=(_num(pm.get("poe-out-power")) or 0.0) if pm else None))
        temp = next((_num(health[k]) for k in TEMP_KEYS if _num(health.get(k)) is not None), None)
        total, free = _num(res.get("total-memory"), int), _num(res.get("free-memory"), int)
        return {"ports": ports, "device": shaped(
            DEVICE_METRIC_KEYS, cpu_pct=_num(res.get("cpu-load")), mem_total=total,
            mem_used=total - free if total is not None and free is not None else None, temp_c=temp,
            uptime_s=parse_duration(res.get("uptime")))}

    def probe(self):
        try:
            res = self.rest.call("GET", "/system/resource") or {}
        except DriverError as e:
            return probe_fail(e)
        if not isinstance(res, dict) or not res.get("version"):
            return probe_fail("the answer is not RouterOS's /system/resource (REST off, or not a RouterOS device?)")
        fw = str(res.get("version")).replace(" (stable)", "")
        return probe_ok(f"RouterOS {fw} on {res.get('board-name') or '?'}", vendor="MikroTik",
                        model=res.get("board-name") or None, firmware=fw.split(" ")[0])

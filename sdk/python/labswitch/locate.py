""""Where is X?" for a MAC, an IP address or a host name → switch ports (pure, stdlib only), plus a small in-memory
history of MAC-table samples.

    hist = MacHistory()
    hist.add("core", core.macs(), at=time.time())          # every poll
    where = locate("pve1", {"core": core.macs(), "desk": desk.macs()}, clients=unifi_clients, history=hist)
    → [{"device", "port", "vlan", "mac", "ip", "hostname", "last_seen", "via": mac-table|unifi|history,
        "edge": bool, "macs_on_port": n}]   best first (an edge port before an uplink, the fewest MACs first)

mac_tables: {device id: [macs() rows]} or {device id: {"at": ts, "macs": [rows]}}. clients: UniFi clients
[{"mac", "ip", "hostname"/"name", "ap", "switch", "port", "last_seen"}]; arp: [{"mac", "ip", "hostname"?}] (a router's
ARP/DHCP table). uplinks: {device id: {port ids}} (discovery's "uplink" ports): rows there are marked edge=False;
without it a port with more than `max_edge_macs` MACs counts as an uplink.
"""
import collections
import re
import time

from .drivers.base import norm_mac

_IPV4 = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")


def classify(q):
    """→ ("mac", aa:bb:…) | ("ip", addr) | ("name", lower-case name) | (None, None)."""
    q = str(q or "").strip()
    if not q:
        return None, None
    mac = norm_mac(q)
    if mac:
        return "mac", mac
    if _IPV4.match(q) or (":" in q and re.match(r"^[0-9a-fA-F:]+$", q)):
        return "ip", q.lower()
    return "name", q.lower()


def _name_match(q, name):
    n = str(name or "").strip().lower()
    return bool(n) and (n == q or n.split(".")[0] == q or q.split(".")[0] == n)


def _tables(mac_tables, now):
    out = {}
    for dev, t in (mac_tables or {}).items():
        if isinstance(t, dict):
            out[dev] = (t.get("at", now), t.get("macs") or [])
        else:
            out[dev] = (now, t or [])
    return out


def macs_for(q, clients=None, arp=None):
    """The MACs (with what is known about them) a query means → {mac: {"ip", "hostname"}}."""
    kind, v = classify(q)
    known = {}
    for row in list(arp or []) + list(clients or []):
        mac = norm_mac(row.get("mac"))
        if mac:
            k = known.setdefault(mac, {"ip": None, "hostname": None})
            k["ip"] = k["ip"] or row.get("ip")
            k["hostname"] = k["hostname"] or row.get("hostname") or row.get("name")
    if kind == "mac":
        return {v: known.get(v) or {"ip": None, "hostname": None}}
    if kind == "ip":
        return {m: k for m, k in known.items() if str(k["ip"] or "").lower() == v}
    if kind == "name":
        return {m: k for m, k in known.items() if _name_match(v, k["hostname"])}
    return {}


def locate(q, mac_tables, clients=None, arp=None, history=None, uplinks=None, now=None, max_edge_macs=3):
    now = time.time() if now is None else now
    want = macs_for(q, clients, arp)
    tables = _tables(mac_tables, now)
    counts = {(dev, str(r.get("port"))): 0 for dev, (_, rows) in tables.items() for r in rows}
    for dev, (_, rows) in tables.items():
        for r in rows:
            counts[(dev, str(r.get("port")))] += 1
    up = {d: {str(p) for p in ps} for d, ps in (uplinks or {}).items()}
    for (dev, port), n in counts.items():
        if dev not in (uplinks or {}) and n > max_edge_macs:
            up.setdefault(dev, set()).add(port)
    out = []
    for mac, info in want.items():
        found = False
        for dev, (at, rows) in tables.items():
            for r in rows:
                if norm_mac(r.get("mac")) != mac:
                    continue
                port = str(r.get("port"))
                found = True
                out.append({"device": dev, "port": port, "vlan": r.get("vlan"), "mac": mac, "ip": info["ip"],
                            "hostname": info["hostname"], "last_seen": at, "via": "mac-table",
                            "edge": port not in up.get(dev, set()), "macs_on_port": counts.get((dev, port))})
        for c in clients or []:
            if norm_mac(c.get("mac")) == mac and (c.get("switch") or c.get("ap")):
                out.append({"device": c.get("switch") or c.get("ap"), "port": c.get("port"), "vlan": c.get("vlan"), "mac": mac,
                            "ip": info["ip"] or c.get("ip"), "hostname": info["hostname"], "last_seen": c.get("last_seen"),
                            "via": "unifi", "edge": True, "macs_on_port": None})
        if not found and history is not None:
            for h in history.where(mac)[:1]:
                out.append({"device": h["device"], "port": h["port"], "vlan": h["vlan"], "mac": mac, "ip": info["ip"],
                            "hostname": info["hostname"], "last_seen": h["last_seen"], "via": "history",
                            "edge": h["port"] not in up.get(h["device"], set()), "macs_on_port": None})
    rank = {"mac-table": 0, "unifi": 1, "history": 2}
    out.sort(key=lambda r: (not r["edge"], rank[r["via"]], r["macs_on_port"] if r["macs_on_port"] is not None else 1 << 30,
                            str(r["device"]), str(r["port"])))
    return out


class MacHistory:
    """A ring buffer of MAC-table samples per device (the last `per_device` polls each), in memory only.
    where(mac) → [{"device", "port", "vlan", "first_seen", "last_seen"}] newest first; moves(mac) → the port changes."""

    def __init__(self, per_device=288):
        self.per_device = per_device
        self.samples = {}     # device → deque[(at, {mac: (port, vlan)})]

    def add(self, device, macs, at=None):
        at = time.time() if at is None else at
        snap = {}
        for r in macs or []:
            mac = norm_mac(r.get("mac"))
            if mac:
                snap[mac] = (str(r.get("port")), r.get("vlan"))
        self.samples.setdefault(device, collections.deque(maxlen=self.per_device)).append((at, snap))

    def where(self, mac):
        mac = norm_mac(mac)
        seen = {}
        for dev, dq in self.samples.items():
            for at, snap in dq:
                if mac in snap:
                    port, vlan = snap[mac]
                    s = seen.setdefault((dev, port, vlan), {"device": dev, "port": port, "vlan": vlan, "first_seen": at,
                                                            "last_seen": at})
                    s["first_seen"], s["last_seen"] = min(s["first_seen"], at), max(s["last_seen"], at)
        return sorted(seen.values(), key=lambda s: -s["last_seen"])

    def moves(self, mac):
        """Time-ordered port changes of a MAC across all devices' samples → [{"at", "device", "port", "vlan"}]."""
        mac = norm_mac(mac)
        events = sorted((at, dev, snap[mac]) for dev, dq in self.samples.items() for at, snap in dq if mac in snap)
        out, last = [], None
        for at, dev, (port, vlan) in events:
            if (dev, port, vlan) != last:
                out.append({"at": at, "device": dev, "port": port, "vlan": vlan})
                last = (dev, port, vlan)
        return out

    def __len__(self):
        return sum(len(dq) for dq in self.samples.values())

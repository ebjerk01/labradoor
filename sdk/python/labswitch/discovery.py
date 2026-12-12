"""L2 discovery: a topology OVERLAY from what the devices see, compared with the hand-made map (pure, stdlib only).

    overlay = build_overlay(devices, topology=json.load(open("deploy/topology.json")), clients=unifi_clients)

Inputs
  devices   [{"id" (device id), "node" (its map node id; default id), "name" (sysName/identity), "macs_self" ([its own
             MACs: chassis/bridge]), "ip", "ports" ([port ids], optional), "uplinks" ([port ids], optional),
             "neighbors" (driver.neighbors() or None), "macs" (driver.macs() or None)}]
  topology  deploy/topology.json: {"nodes": [{"id", "label", …}], "links": [{"from", "to", "label", …}]}. Never changed.
  clients   optional UniFi client list [{"mac", "ip", "hostname" (or "name"), "ap" (AP MAC or name), "switch" (switch
             MAC or name), "port" (switch port), "wired" (bool)}]
  hosts     optional hints {mac | ip | name: map node id} (e.g. the owner's own notes)

Output (JSON-ready)
  {"edges": [{"id", "from", "to", "from_ports", "to_ports", "label", "kind": wired|wireless,
              "evidence": [{"via": lldp|cdp|mndp|mac-table|unifi, "device", "port", "mac"?, "vlan"?}],
              "status": confirmed|new|conflict, "conflict"?: {"why", "links": [hand-made links]}}],
   "nodes": [{"id", "label", "kind": switch|router|ap|host, "mac", "ip", "discovered": true}]   (not on the map),
   "ports": [{"device", "port", "role": uplink|crowded, "macs": n, "why"}],
   "summary": {"confirmed", "new", "conflict", "edges", "nodes"}}

Rules
  * LLDP/CDP/MNDP: a neighbour row is an edge from the device's port to whatever the neighbour resolves to.
  * A port is an UPLINK (its MACs belong behind the neighbour, never to the port) when it has a network neighbour
    (caps bridge/router/wlan-ap/repeater, CDP/MNDP, or another managed device), when one of its MACs is another
    managed device's own MAC, or when the device record lists it in "uplinks".
  * A port with more than `max_edge_macs` distinct MACs (default 3: a host and a couple of VMs) is CROWDED (an
    unmanaged switch or AP behind it): no host is attributed to it.
  * A MAC seen on edge ports of several devices goes to the port with the fewest MACs (the most specific).
  * Status: the same two map nodes are linked on the hand-made map → "confirmed", unless the link's label names a
    port of the device and the discovered port is not it (→ "conflict"). Not on the map → "new", or "conflict" when
    the far end is on the map hanging off another managed device (or the evidence is link-local LLDP/CDP/MNDP and it
    hangs off something else). Hand-made edges win: the overlay only reports.
"""
import re

from .drivers.base import norm_mac

INFRA_CAPS = {"bridge", "router", "wlan-ap", "repeater", "tpmr", "cvlan", "svlan"}
LINK_LOCAL = {"lldp", "cdp", "mndp"}
_IP = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$|:")


def short(name):
    """'PVE1.lan' → 'pve1'; IPs and MACs stay as they are (lower-case)."""
    s = str(name or "").strip().lower()
    if not s or _IP.search(s) or norm_mac(s):
        return s
    return s.split(".")[0]


def _kind(caps):
    caps = set(caps or [])
    if "wlan-ap" in caps:
        return "ap"
    if "router" in caps and "bridge" not in caps:
        return "router"
    if caps & {"bridge", "repeater"}:
        return "switch"
    return "host"


class Resolver:
    """Who is this (name / MAC / IP)? → a map node id (managed device, hint, map node) or a discovered node."""

    def __init__(self, devices, topology, clients, hosts):
        self.dev_node, self.by_key = {}, {}
        self.topo = {n["id"]: n for n in (topology or {}).get("nodes") or [] if n.get("id")}
        self.topo_name = {}
        for nid, n in self.topo.items():
            for k in (nid, n.get("label")):
                if k:
                    self.topo_name.setdefault(short(k), nid)
        self.hints = {}
        for k, v in (hosts or {}).items():
            self.hints[norm_mac(k) or short(k)] = v
        self.managed = set()
        for d in devices:
            node = d.get("node") or d["id"]
            self.managed.add(node)
            self.dev_node[d["id"]] = node
            for k in [d["id"], node, d.get("name"), d.get("ip")] + list(d.get("macs_self") or []):
                if k:
                    self.by_key[norm_mac(k) or short(k)] = node
        self.mac_name, self.mac_ip, self.extra = {}, {}, {}
        for c in clients or []:
            mac = norm_mac(c.get("mac"))
            if mac:
                if c.get("hostname") or c.get("name"):
                    self.mac_name.setdefault(mac, c.get("hostname") or c.get("name"))
                if c.get("ip"):
                    self.mac_ip.setdefault(mac, c["ip"])

    def learn(self, mac, name=None, ip=None):
        mac = norm_mac(mac)
        if mac and name:
            self.mac_name.setdefault(mac, name)
        if mac and ip:
            self.mac_ip.setdefault(mac, ip)

    def managed_node(self, *keys):
        for k in keys:
            if k:
                n = self.by_key.get(norm_mac(k) or short(k))
                if n:
                    return n
        return None

    def resolve(self, name=None, mac=None, ip=None, caps=None):
        """→ (node id, discovered-node dict or None)."""
        mac = norm_mac(mac)
        name = name or (self.mac_name.get(mac) if mac else None)
        ip = ip or (self.mac_ip.get(mac) if mac else None)
        n = self.managed_node(mac, name, ip)
        if n:
            return n, None
        for k in (mac, ip, short(name) if name else None):
            if k and k in self.hints:
                return self.hints[k], None
        if name and short(name) in self.topo_name:
            return self.topo_name[short(name)], None
        nid = f"host:{short(name)}" if name else f"mac:{mac}" if mac else f"ip:{ip}" if ip else None
        if nid is None:
            return None, None
        node = self.extra.setdefault(nid, {"id": nid, "label": name or ip or mac, "kind": _kind(caps), "mac": mac, "ip": ip,
                                           "discovered": True})
        if caps and node["kind"] == "host":
            node["kind"] = _kind(caps)
        node["mac"], node["ip"] = node["mac"] or mac, node["ip"] or ip
        return nid, node


def label_ports(label, ports):
    """The ports of a device that a hand-made link label names: words shaped like its port ids ('ether22' when it has
    ether1…; seen or not), and 'port N' when N is one of them (or the device's ports are plain numbers)."""
    label = str(label or "")
    ports = {str(p) for p in ports or []}
    out = set()
    prefixes = {re.sub(r"\d+$", "", p) for p in ports if re.search(r"\D\d+$", p)}
    for pre in prefixes:
        for m in re.finditer(r"(?<![\w-])(%s\d+)(?![\w-])" % re.escape(pre), label, re.I):
            out.add(next((p for p in ports if p.lower() == m.group(1).lower()), m.group(1)))
    for p in ports:
        if not p.isdigit() and re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(p), label, re.I):
            out.add(p)
    numeric = bool(ports) and all(p.isdigit() for p in ports)
    for n in re.findall(r"\bport\s*(\d+)\b", label, re.I):
        if n in ports or numeric:
            out.add(n)
    return out


def build_overlay(devices, topology=None, clients=None, hosts=None, max_edge_macs=3, wireless=True):
    devices = [d for d in devices or [] if d.get("id")]
    R = Resolver(devices, topology, clients, hosts)
    node_of = {d["id"]: d.get("node") or d["id"] for d in devices}
    own_macs = {}
    for d in devices:
        for m in d.get("macs_self") or []:
            if norm_mac(m):
                own_macs[norm_mac(m)] = d["id"]
    for d in devices:   # what LLDP says a MAC is called
        for nb in d.get("neighbors") or []:
            R.learn(nb.get("chassis_id"), nb.get("sys_name"), nb.get("mgmt_addr"))

    edges, ports_out = {}, []

    def add(a, a_port, b, b_port, ev, kind="wired"):
        if not a or not b or a == b:
            return
        key = tuple(sorted((a, b)))
        e = edges.get(key)
        if e is None:
            e = edges[key] = {"from": a, "to": b, "from_ports": [], "to_ports": [], "evidence": [], "kind": kind}
        if e["from"] != a:
            a_port, b_port = b_port, a_port
        for side, p in (("from_ports", a_port), ("to_ports", b_port)):
            if p and str(p) not in e[side]:
                e[side].append(str(p))
        if ev not in e["evidence"]:
            e["evidence"].append(ev)
        if kind == "wired":
            e["kind"] = "wired"

    # --- neighbours -------------------------------------------------------------------------------------------
    uplinks = {d["id"]: set(map(str, d.get("uplinks") or [])) for d in devices}
    why = {}
    for d in devices:
        me = node_of[d["id"]]
        for nb in d.get("neighbors") or []:
            caps = nb.get("caps") or (["bridge"] if nb.get("proto") in ("cdp", "mndp") else None)   # network gear
            node, _ = R.resolve(nb.get("sys_name"), nb.get("chassis_id"), nb.get("mgmt_addr"), caps)
            port = str(nb.get("local_port") or "")
            infra = bool(set(nb.get("caps") or []) & INFRA_CAPS) or nb.get("proto") in ("cdp", "mndp") or node in R.managed
            if infra and port:
                uplinks[d["id"]].add(port)
                why.setdefault((d["id"], port), f"{nb.get('proto') or 'lldp'} neighbour {nb.get('sys_name') or nb.get('chassis_id')}")
            add(me, port or None, node, nb.get("port_id") or nb.get("port_desc"),
                {"via": nb.get("proto") or "lldp", "device": d["id"], "port": port or None})

    # --- MAC tables -------------------------------------------------------------------------------------------
    per_port = {}
    for d in devices:
        for m in d.get("macs") or []:
            mac = norm_mac(m.get("mac"))
            if mac and m.get("port") is not None:
                per_port.setdefault((d["id"], str(m["port"])), {}).setdefault(mac, m.get("vlan"))
    for (dev, port), macs in per_port.items():
        other = sorted({own_macs[m] for m in macs if own_macs.get(m) and own_macs[m] != dev})
        if other:
            uplinks[dev].add(port)
            why.setdefault((dev, port), f"MAC of {', '.join(other)} seen here")
            for o in other:   # no LLDP between them, but the MAC table says they are linked this way
                add(node_of[dev], port, node_of[o], None, {"via": "mac-table", "device": dev, "port": port,
                                                            "mac": next(m for m in macs if own_macs.get(m) == o)})
    candidates = {}
    for (dev, port), macs in sorted(per_port.items()):
        if port in uplinks[dev]:
            ports_out.append({"device": dev, "port": port, "role": "uplink", "macs": len(macs), "why": why.get((dev, port))})
            continue
        if len(macs) > max_edge_macs:
            ports_out.append({"device": dev, "port": port, "role": "crowded", "macs": len(macs),
                              "why": f"{len(macs)} MACs: an unmanaged switch or AP behind it?"})
            continue
        for mac, vlan in macs.items():
            if own_macs.get(mac):
                continue
            candidates.setdefault(mac, []).append((len(macs), dev, port, vlan))
    for mac, cands in sorted(candidates.items()):
        n, dev, port, vlan = min(cands)
        node, _ = R.resolve(mac=mac)
        add(node_of[dev], port, node, None, {"via": "mac-table", "device": dev, "port": port, "mac": mac, "vlan": vlan})

    # --- UniFi clients ----------------------------------------------------------------------------------------
    for c in clients or []:
        mac = norm_mac(c.get("mac"))
        if not mac:
            continue
        host, _ = R.resolve(c.get("hostname") or c.get("name"), mac, c.get("ip"))
        if c.get("switch"):
            sw, _ = R.resolve(None if norm_mac(c["switch"]) else c["switch"], norm_mac(c["switch"]), caps=["bridge"])
            add(sw, c.get("port"), host, None, {"via": "unifi", "device": c["switch"], "port": c.get("port"), "mac": mac})
        elif c.get("ap") and wireless and not c.get("wired"):
            ap, _ = R.resolve(None if norm_mac(c["ap"]) else c["ap"], norm_mac(c["ap"]), caps=["wlan-ap"])
            add(ap, None, host, None, {"via": "unifi", "device": c["ap"], "port": None, "mac": mac}, kind="wireless")

    # --- compare with the hand-made map -----------------------------------------------------------------------
    links = [l for l in (topology or {}).get("links") or [] if l.get("from") and l.get("to")]
    hand = {}
    adj = {}
    for l in links:
        hand.setdefault(tuple(sorted((l["from"], l["to"]))), l)
        adj.setdefault(l["from"], []).append(l)
        adj.setdefault(l["to"], []).append(l)
    dev_by_node = {node_of[d["id"]]: d for d in devices}
    seen_ports = {}
    for (dev, port) in per_port:
        seen_ports.setdefault(dev, set()).add(port)
    for d in devices:
        seen_ports.setdefault(d["id"], set()).update(str(nb.get("local_port")) for nb in d.get("neighbors") or [] if nb.get("local_port"))
        if d.get("ports"):
            seen_ports[d["id"]] = {str(p) for p in d["ports"]}
    out = []
    for key, e in sorted(edges.items()):
        a, b = e["from"], e["to"]
        link = hand.get(key)
        status, conflict = "new", None
        if link:
            status = "confirmed"
            for node, found in ((a, e["from_ports"]), (b, e["to_ports"])):
                d = dev_by_node.get(node)
                if not d or not found:
                    continue
                named = label_ports(link.get("label"), seen_ports.get(d["id"]))
                if named and not named & set(found):
                    status, conflict = "conflict", {"why": f"the map says {node} {', '.join(sorted(named))}; seen on "
                                                           f"{', '.join(found)}", "links": [link]}
        else:
            vias = {ev["via"] for ev in e["evidence"]}
            for me, far in ((a, b), (b, a)):
                if me not in R.managed or far in R.managed or far not in R.topo:
                    continue
                other = [l for l in adj.get(far, []) if me not in (l["from"], l["to"])]
                strong = [l for l in other if ({l["from"], l["to"]} - {far}) & R.managed]
                if strong or (other and vias & LINK_LOCAL):
                    status = "conflict"
                    conflict = {"why": f"the map puts {far} on {', '.join(sorted({x for l in (strong or other) for x in (l['from'], l['to'])} - {far}))}"
                                       f"; seen on {me} {', '.join((e['from_ports'] if me == a else e['to_ports']) or ['?'])}",
                                "links": strong or other}
                    break
        ports_label = " · ".join(x for x in (",".join(e["from_ports"]), ",".join(e["to_ports"])) if x)
        item = {"id": f"{a}|{b}", **e, "label": ports_label, "status": status}
        if conflict:
            item["conflict"] = conflict
        out.append(item)
    used = {x for e in out for x in (e["from"], e["to"])}
    nodes = [n for nid, n in sorted(R.extra.items()) if nid in used]
    summary = {s: sum(1 for e in out if e["status"] == s) for s in ("confirmed", "new", "conflict")}
    summary.update(edges=len(out), nodes=len(nodes))
    ports_out.sort(key=lambda p: (p["device"], p["port"]))
    return {"edges": out, "nodes": nodes, "ports": ports_out, "summary": summary}


def device_input(device_id, driver=None, node=None, name=None, macs_self=(), ip=None, ports=None, uplinks=None,
                 neighbors=None, macs=None):
    """Convenience: one build_overlay() device entry, calling the driver's neighbors()/macs() when not given."""
    if driver is not None:
        neighbors = driver.neighbors() if neighbors is None else neighbors
        macs = driver.macs() if macs is None else macs
    return {"id": device_id, "node": node or device_id, "name": name, "macs_self": list(macs_self or []), "ip": ip,
            "ports": ports, "uplinks": uplinks, "neighbors": neighbors, "macs": macs}

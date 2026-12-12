"""The driver contract. A new brand = one file here + recorded fixtures + tests; nothing else changes.
The full contract (shapes, fixture workflow, checklist) is docs/switches.md, "Adding a brand".

    class MyBrand(Driver):
        name, vendor = "mybrand", "MyBrand"
        def caps(self): return caps(port={"enabled": True, "description": 32}, rollback="connector")
        def read(self): return {"device": {...}, "ports": [...], "vlans": [...]}     # labswitch/model.py
        def apply(self, steps, state): ...      # make every step's `after` true; raise DriverError when it can't

Required: caps(), read(), apply(steps, state).

Optional writes: check (refuse at preview time), arm/disarm (a rollback timer kept ON the device, caps
rollback="device"), save (explicit running → startup), export_config (the running config as text), firmware.

Optional reads (network management, phase 2). Every one has a default here that derives what it can from read(),
so a driver that only implements read() still answers; None means "this driver can't tell" (unknown), [] means
"none". Shapes (every key always present, unknown = None; a driver may add an "extra" dict with brand-specific notes):

    inventory() → {"vendor", "model", "serial", "firmware", "hw_rev", "uptime_s" (int),
                   "poe": {"budget_w", "used_w"} | None,      (None = no PoE on this device)
                   "modules": [{"slot", "kind" (sfp/psu/fan/…), "vendor", "model", "serial"}]}
    neighbors() → [{"local_port" (a port id of read()), "chassis_id" (lower-case aa:bb:… when it is a MAC),
                    "port_id", "port_desc", "sys_name", "sys_desc", "mgmt_addr", "caps" ([CAPS…]),
                    "proto": lldp|cdp|mndp}] | None
    macs()      → [{"mac" (lower-case aa:bb:cc:dd:ee:ff), "vlan" (int|None), "port" (port id), "dynamic" (bool|None)}]
                  | None; the device's own (local/self/CPU) entries are left out
    metrics()   → {"ports": [{"port", "rx_bytes", "tx_bytes", "rx_err", "tx_err", "rx_disc", "tx_disc" (counters),
                              "up" (bool), "speed_mbps" (0 = no link), "poe_w" (float)}],
                   "device": {"cpu_pct", "mem_used", "mem_total" (bytes), "temp_c", "uptime_s"}} | None
    probe()     → {"ok": bool, "detail": str, "error": str|None, "busy": bool, "vendor", "model", "firmware"}
                  a cheap reachability + credential check (the add-device "Test" button). Never raises DriverError.

Rules for drivers:
  * read() returns the COMMON model; anything brand-specific goes under device["extra"] or port["extra"].
  * apply() gets the steps (op/target/field/before/after) and the state they were planned against; it may batch
    steps (one form POST for several ports). It never changes anything that isn't a step.
  * the optional reads NEVER change anything on the device (tools/record-fixtures enforces read-only transports).
  * a device that allows one admin session at a time must never take it from a human: raise DriverError(busy=True).
  * no credentials in errors, logs or answers.
"""
import re

from ..engine import DriverError  # noqa: F401  (drivers import it from here)
from ..model import caps

INVENTORY_KEYS = ("vendor", "model", "serial", "firmware", "hw_rev", "uptime_s", "poe", "modules")
MODULE_KEYS = ("slot", "kind", "vendor", "model", "serial")
NEIGHBOR_KEYS = ("local_port", "chassis_id", "port_id", "port_desc", "sys_name", "sys_desc", "mgmt_addr", "caps", "proto")
MAC_KEYS = ("mac", "vlan", "port", "dynamic")
PORT_METRIC_KEYS = ("port", "rx_bytes", "tx_bytes", "rx_err", "tx_err", "rx_disc", "tx_disc", "up", "speed_mbps", "poe_w")
DEVICE_METRIC_KEYS = ("cpu_pct", "mem_used", "mem_total", "temp_c", "uptime_s")
PROBE_KEYS = ("ok", "detail", "error", "busy", "vendor", "model", "firmware")
# the capability words neighbors() uses (LLDP's system capabilities, lower-case; CDP/MNDP mapped onto them)
CAPS = ("other", "repeater", "bridge", "wlan-ap", "router", "phone", "docsis", "station", "cvlan", "svlan", "tpmr")
_CAP_ALIAS = {"wlan": "wlan-ap", "wlan-access-point": "wlan-ap", "w": "wlan-ap", "ap": "wlan-ap", "access-point": "wlan-ap",
              "b": "bridge", "switch": "bridge", "s": "bridge", "r": "router", "t": "phone", "telephone": "phone",
              "c": "docsis", "docsis-cable-device": "docsis", "h": "station", "host": "station", "station-only": "station",
              "p": "repeater", "o": "other", "d": "docsis", "trans-bridge": "bridge", "source-route-bridge": "bridge",
              "igmp": "other", "i": "other"}
_MAC_HEX = re.compile(r"[0-9a-fA-F]")


def norm_mac(s):
    """'AA-BB-CC-DD-EE-FF' / 'aabb.ccdd.eeff' / 'aa:bb:…' / b'\\xaa…' (6 bytes) → 'aa:bb:cc:dd:ee:ff', else None."""
    if isinstance(s, (bytes, bytearray)):
        return ":".join(f"{b:02x}" for b in s) if len(s) == 6 else None
    t = str(s or "").strip()
    parts = re.split(r"[:\-. ]", t)
    if len(parts) == 6 and all(1 <= len(p) <= 2 for p in parts):
        h = "".join(p.zfill(2) for p in parts)
    elif len(parts) in (1, 3):
        h = "".join(parts)
    else:
        return None
    if len(h) != 12 or len(_MAC_HEX.findall(h)) != 12:
        return None
    h = h.lower()
    return ":".join(h[i:i + 2] for i in range(0, 12, 2))


def norm_caps(v):
    """A capability list ('bridge,router', ['B', 'W'], 'Bridge, Router') → sorted CAPS words."""
    items = v if isinstance(v, (list, tuple, set)) else re.split(r"[,\s/]+", str(v or ""))
    out = set()
    for x in items:
        k = str(x).strip().lower().replace(" ", "-").replace("_", "-")
        if not k:
            continue
        k = _CAP_ALIAS.get(k, k)
        if k in CAPS:
            out.add(k)
    return sorted(out)


def shaped(keys, **kv):
    """A dict with every key of `keys` (unknown = None), plus what was given."""
    return {**{k: None for k in keys}, **kv}


def inventory_shape(**kv):
    out = shaped(INVENTORY_KEYS, **kv)
    out["modules"] = [shaped(MODULE_KEYS, **m) for m in (out["modules"] or [])]
    return out


def neighbor_shape(**kv):
    out = shaped(NEIGHBOR_KEYS, **kv)
    out["caps"] = norm_caps(out["caps"])
    mac = norm_mac(out["chassis_id"])
    if mac:
        out["chassis_id"] = mac
    return out


def probe_ok(detail, **kv):
    return {**shaped(PROBE_KEYS), "ok": True, "busy": False, "detail": detail, **kv}


def probe_fail(err, **kv):
    return {**shaped(PROBE_KEYS), "ok": False, "busy": False, "detail": "", "error": str(err), **kv}


class Driver:
    name = "base"
    vendor = ""
    # detection hints for the add-device flow (labswitch/registry.py reads them; regexes are Python syntax, matched
    # with re.search, case-insensitive): sys_object_id = SNMP sysObjectID prefixes; sys_descr / lldp_sys_desc = the
    # SNMP sysDescr / LLDP system description; http = the web UI's <title> or page text; ssh_banner = the SSH
    # server's identification string. "verified" says which ones were seen on a real unit.
    detect = {}

    def caps(self):
        return caps()

    def read(self):
        raise NotImplementedError

    def apply(self, steps, state):
        raise NotImplementedError

    def check(self, steps, state):
        """Refuse (raise ChangeError) at preview time what apply() would fail on. Default: nothing to add."""
        return None

    def arm(self, cid, undo_steps, state, seconds):
        """Arm a timer on the device that applies `undo_steps` after `seconds` unless disarm(cid) comes first.
        → a short description (truthy) or None when the device has no such thing."""
        return None

    def disarm(self, cid):
        return None

    def export_config(self):
        raise NotImplementedError("config export is not supported by this driver yet")

    def firmware(self):
        return None

    # --- optional reads (phase 2); defaults derive from read() ------------------------------------------------
    def inventory(self):
        d = (self.read() or {}).get("device") or {}
        poe = None
        if d.get("poeBudgetW") is not None or d.get("poeUsedW") is not None:
            poe = {"budget_w": d.get("poeBudgetW"), "used_w": d.get("poeUsedW")}
        return inventory_shape(vendor=d.get("vendor") or self.vendor or None, model=d.get("model") or None,
                               serial=d.get("serial") or None, firmware=d.get("firmware") or None,
                               hw_rev=d.get("hardware") or None, uptime_s=d.get("uptime"), poe=poe, modules=[])

    def neighbors(self):
        lldp = (self.read() or {}).get("lldp")
        if lldp is None:
            return None
        return [neighbor_shape(local_port=x.get("port"), chassis_id=x.get("chassis"), port_id=x.get("portId"),
                               sys_name=x.get("name"), proto="lldp") for x in lldp]

    def macs(self):
        macs = (self.read() or {}).get("macs")
        if macs is None:
            return None
        out = []
        for m in macs:
            mac = norm_mac(m.get("mac"))
            if mac:
                vlan = m.get("vlan")
                out.append({"mac": mac, "vlan": int(vlan) if str(vlan or "").isdigit() else None, "port": m.get("port"),
                            "dynamic": m.get("dynamic")})
        return out

    def metrics(self):
        st = self.read() or {}
        d = st.get("device") or {}
        ports = []
        for p in st.get("ports") or []:
            poe = p.get("poe") or {}
            ports.append(shaped(PORT_METRIC_KEYS, port=p.get("id"), up=p.get("up"),
                                speed_mbps=(p.get("speed") or 0) if p.get("up") else (0 if p.get("up") is False else None),
                                poe_w=poe.get("watts")))
        return {"ports": ports, "device": shaped(DEVICE_METRIC_KEYS, cpu_pct=d.get("cpu"), temp_c=d.get("temp"),
                                                 uptime_s=d.get("uptime"))}

    def probe(self):
        try:
            d = (self.read() or {}).get("device") or {}
        except DriverError as e:
            return probe_fail(e, busy=bool(getattr(e, "busy", False)))
        what = " ".join(x for x in (d.get("vendor") or self.vendor, d.get("model"), d.get("firmware")) if x)
        return probe_ok(f"read ok: {what}".strip(), vendor=d.get("vendor") or self.vendor or None,
                        model=d.get("model") or None, firmware=d.get("firmware") or None)

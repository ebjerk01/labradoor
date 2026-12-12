"""The common switch model and the change vocabulary (pure functions, unit-tested in tests/test_labswitch.py).

STATE (what a driver's read() returns; every field optional unless noted, unknown = None):
    {"device": {"id", "driver", "vendor", "model", "serial", "firmware", "hardware", "name", "location", "contact",
                "mac", "ip", "uptime" (s), "cpu" (%), "memPct", "temp" (°C), "poeBudgetW", "poeUsedW"},
     "ports": [{"id" (str, required: the device's own name: "ether3", "4", "gi1"), "index" (int, sort order),
                "description" (stored on the device), "enabled" (admin state), "up" (link), "speed" (Mbit/s, 0 = no link),
                "duplex" ("full"/"half"), "speedSetting" (one of SPEEDS or a raw device value), "flowControl"
                ("on"/"off"/"auto"), "pvid" (int), "untagged" ([vlan ids]), "tagged" ([vlan ids]), "mode"
                ("access"/"trunk"/"hybrid"), "poe" ({"setting": "on"/"off"/"forced", "status", "watts"} | None)}],
     "vlans": [{"id" (int), "name", "untagged" ([port ids]), "tagged" ([port ids])}],
     "vlanFiltering": True/False/None,  "macs": [{"mac", "port", "vlan"}],  "lldp": [{"port", "chassis", "portId", "name"}]}

CHANGES (what a client asks for; a list):
    {"op": "port", "port": "ether5", "set": {"enabled": false, "description": "AP", "speed": "100-full",
                                              "flowControl": "off", "poe": "off", "pvid": 10,
                                              "untagged": [10], "tagged": [20, 30]}}
    {"op": "poe-cycle", "port": "ether5"}
    {"op": "system", "set": {"name": "sw-1", "location": "rack", "contact": "me"}}

STEPS (what the engine previews and applies; one per field that really changes):
    {"op", "target" (port id or "system"), "field", "before", "after"}

CAPABILITIES (a driver declares what it can change; the UI shows only that, the engine refuses the rest):
    {"port": {"enabled": bool, "description": int (max length, 0 = no), "speed": [SPEEDS…], "flowControl": [values],
              "poe": [values], "pvid": bool, "vlans": bool},
     "poeCycle": bool, "system": [fields], "rollback": "device" | "connector" | "none", "save": "auto" | "explicit"}
"""
import copy

SPEEDS = ("auto", "10-half", "10-full", "100-half", "100-full", "1000-full")
CAPS_DEFAULT = {"port": {"enabled": False, "description": 0, "speed": [], "flowControl": [], "poe": [], "pvid": False,
                         "vlans": False},
                "poeCycle": False, "system": [], "rollback": "none", "save": "auto"}
# fields whose change can cut traffic: armed with a rollback timer when the driver has one
RISKY = {"enabled", "speed", "flowControl", "pvid", "untagged", "tagged", "poe"}
VLAN_FIELDS = {"pvid", "untagged", "tagged"}
MAX_CHANGES = 64


class ChangeError(ValueError):
    """A change the device can't make, or that makes no sense: the client sees the message (HTTP 400)."""


def caps(**over):
    """CAPS_DEFAULT with the driver's own values on top (port dict merged)."""
    out = copy.deepcopy(CAPS_DEFAULT)
    for k, v in over.items():
        if k == "port":
            out["port"].update(v)
        else:
            out[k] = v
    return out


def port_by_id(state, pid):
    pid = str(pid)
    return next((p for p in (state or {}).get("ports") or [] if str(p.get("id")) == pid), None)


def _vl(v):
    return sorted({int(x) for x in v or []})


def current(state, op, target, field):
    """The value a step's field has in `state` (the same shape as step before/after)."""
    if op == "system":
        return ((state or {}).get("device") or {}).get(field)
    p = port_by_id(state, target)
    if p is None:
        return None
    if field == "poe":
        return (p.get("poe") or {}).get("setting")
    if field == "speed":
        return p.get("speedSetting")
    if field in ("untagged", "tagged"):
        return _vl(p.get(field))
    return p.get(field)


def _clean_text(v, maxlen, what):
    if not isinstance(v, str):
        raise ChangeError(f"{what} must be text")
    v = v.strip()
    if len(v) > maxlen:
        raise ChangeError(f"{what} is longer than {maxlen} characters")
    if any(ord(c) < 32 or ord(c) == 127 for c in v):
        raise ChangeError(f"{what} has control characters")
    return v


def _vlan_id(v, what):
    if isinstance(v, bool) or not isinstance(v, (int, str)) or not str(v).isdigit() or not 1 <= int(v) <= 4094:
        raise ChangeError(f"{what}: VLAN ids are 1-4094")
    return int(v)


def _port_value(field, v, pc, port):
    """One requested port field → its clean value, or ChangeError when the device can't do it."""
    if field == "enabled":
        if not pc.get("enabled"):
            raise ChangeError("this switch can't enable/disable ports")
        if not isinstance(v, bool):
            raise ChangeError("enabled must be true/false")
        return v
    if field == "description":
        if not pc.get("description"):
            raise ChangeError("this switch can't store port descriptions")
        return _clean_text(v, int(pc["description"]), "description")
    if field in ("speed", "flowControl", "poe"):
        allowed = pc.get(field) or []
        if not allowed:
            raise ChangeError(f"this switch can't change {field} here")
        if field == "poe" and port.get("poe") is None:
            raise ChangeError(f"port {port['id']} has no PoE")
        if v not in allowed:
            raise ChangeError(f"{field} must be one of {', '.join(allowed)}")
        return v
    if field == "pvid":
        if not pc.get("pvid"):
            raise ChangeError("this switch can't change the PVID here")
        return _vlan_id(v, "pvid")
    if field in ("untagged", "tagged"):
        if not pc.get("vlans"):
            raise ChangeError("this switch can't change VLAN membership here")
        if not isinstance(v, list) or len(v) > 512:
            raise ChangeError(f"{field} must be a list of VLAN ids")
        return sorted({_vlan_id(x, field) for x in v})
    raise ChangeError(f"unknown port field {field!r}")


def normalize_changes(changes, cap, state):
    """The client's list → [(op, target, {field: value})] checked against the capabilities and the ports that exist."""
    if not isinstance(changes, list) or not changes:
        raise ChangeError("changes must be a non-empty list")
    if len(changes) > MAX_CHANGES:
        raise ChangeError(f"at most {MAX_CHANGES} changes at a time")
    out = []
    for c in changes:
        if not isinstance(c, dict):
            raise ChangeError("each change must be an object")
        op = c.get("op")
        if op in ("port", "poe-cycle"):
            port = port_by_id(state, c.get("port"))
            if port is None:
                raise ChangeError(f"no port {c.get('port')!r} on this switch")
            if op == "poe-cycle":
                if not cap.get("poeCycle"):
                    raise ChangeError("this switch can't power-cycle PoE")
                if (port.get("poe") or {}).get("setting") in (None, "off"):
                    raise ChangeError(f"port {port['id']} has no PoE output on")
                out.append(("poe-cycle", port["id"], {"poe": "cycle"}))
                continue
            st = c.get("set")
            if not isinstance(st, dict) or not st:
                raise ChangeError("a port change needs a non-empty 'set'")
            vals = {k: _port_value(k, v, cap["port"], port) for k, v in st.items()}
            if set(vals.get("untagged", [])) & set(vals.get("tagged", [])):
                raise ChangeError("a VLAN can't be both untagged and tagged on one port")
            out.append(("port", port["id"], vals))
        elif op == "system":
            st = c.get("set")
            if not isinstance(st, dict) or not st:
                raise ChangeError("a system change needs a non-empty 'set'")
            vals = {}
            for k, v in st.items():
                if k not in (cap.get("system") or []):
                    raise ChangeError(f"this switch can't change system {k!r} here")
                vals[k] = _clean_text(v, 64, k)
                if k == "name" and not vals[k]:
                    raise ChangeError("the system name can't be empty")
            out.append(("system", "system", vals))
        else:
            raise ChangeError(f"unknown change op {op!r}")
    return out


def plan_steps(state, ops):
    """→ the steps that really change something (a field already at its value is left out), in request order."""
    steps, seen = [], set()
    for op, target, vals in ops:
        for field, after in vals.items():
            key = (op, target, field)
            if key in seen:
                raise ChangeError(f"{target} {field} is changed twice in one request")
            seen.add(key)
            if op == "poe-cycle":
                steps.append({"op": op, "target": target, "field": "poe", "before": None, "after": "cycle"})
                continue
            before = current(state, op, target, field)
            if before == after:
                continue
            steps.append({"op": op, "target": target, "field": field, "before": before, "after": after})
    return steps


def _show(v):
    if v is None:
        return "–"
    if isinstance(v, bool):
        return "on" if v else "off"
    if isinstance(v, list):
        return ",".join(map(str, v)) or "none"
    return f'"{v}"' if isinstance(v, str) and v == "" else str(v)


def step_text(s):
    """One line for the audit log and the preview: 'ether5 description "" → "AP"'."""
    if s["op"] == "poe-cycle":
        return f"{s['target']} PoE power-cycle"
    field = "enabled" if s["field"] == "enabled" else s["field"]
    return f"{s['target']} {field} {_show(s['before'])} → {_show(s['after'])}"


def inverse(steps):
    """The steps that undo `steps` (reverse order; a power-cycle has no undo)."""
    return [{**s, "before": s["after"], "after": s["before"]} for s in reversed(steps) if s["op"] != "poe-cycle"]

"""Port templates (netmgmt phase 4): a named set of port settings applied to many ports across switches as ONE change
set, previewed per device with the engine's own plan (labswitch.engine: critical ports, VLAN guard, rollback).

    BUILTIN                                   the templates every installation has
    parse(setting)                            the module setting `port_templates` (JSON list) + BUILTIN → {name: tpl}
    expand(tpl, ports, caps)                  → (changes for Engine.plan, skipped [(field, why)])
    changeset_id(template, targets)           a short id that links the per-device journal entries

LIVE APPLY IS OFF BY DEFAULT (module setting `templates_live_apply`, default false). The owner decided on 2026-12-11
to leave network separation (VLAN/port changes) out for now: the connector previews only, and its apply answers 403
while the setting is off. Tests exercise the apply path against fakes and fixtures only.
"""
import hashlib
import json
import re

FIELDS = ("enabled", "description", "speed", "flowControl", "poe", "pvid", "untagged", "tagged")
VLAN = {"pvid", "untagged", "tagged"}
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")

BUILTIN = {
    "ap": {"label": "Access point", "description": "PoE on, link on, autonegotiation",
           "set": {"enabled": True, "poe": "on", "speed": "auto"}},
    "server": {"label": "Server / NAS", "description": "link on, no PoE, autonegotiation",
               "set": {"enabled": True, "poe": "off", "speed": "auto"}},
    "unused": {"label": "Unused (shut)", "description": "link off, no PoE",
               "set": {"enabled": False, "poe": "off"}},
}


class TemplateError(ValueError):
    pass


def _check(name, t):
    if not NAME.match(name):
        raise TemplateError(f"template name {name!r}: a-z, 0-9, _ and -, at most 32")
    if not isinstance(t, dict) or not isinstance(t.get("set"), dict) or not t["set"]:
        raise TemplateError(f"template {name}: needs a non-empty \"set\"")
    bad = sorted(set(t["set"]) - set(FIELDS))
    if bad:
        raise TemplateError(f"template {name}: unknown field(s) {', '.join(bad)} (known: {', '.join(FIELDS)})")
    s = t["set"]
    if "enabled" in s and not isinstance(s["enabled"], bool):
        raise TemplateError(f"template {name}: enabled is true/false")
    if "pvid" in s and not (isinstance(s["pvid"], int) and 1 <= s["pvid"] <= 4094):
        raise TemplateError(f"template {name}: pvid 1-4094")
    for k in ("untagged", "tagged"):
        if k in s and not (isinstance(s[k], list) and all(isinstance(v, int) and 1 <= v <= 4094 for v in s[k])):
            raise TemplateError(f"template {name}: {k} is a list of VLAN ids")
    return {"name": name, "label": str(t.get("label") or name)[:60], "description": str(t.get("description") or "")[:200],
            "set": dict(s), "vlan": bool(VLAN & set(s)), "builtin": name in BUILTIN and t is BUILTIN.get(name)}


def parse(setting):
    """BUILTIN + the owner's templates (setting `port_templates`: a JSON list of {name, label, description, set}, or
    a list of such JSON strings). An owner template with a built-in's name replaces it."""
    out = {k: _check(k, v) for k, v in BUILTIN.items()}
    items = setting
    if isinstance(setting, str):
        items = json.loads(setting) if setting.strip() else []
    for it in items or []:
        if isinstance(it, str):
            it = json.loads(it)
        if not isinstance(it, dict):
            raise TemplateError("port_templates: a list of {name, label, description, set}")
        out[str(it.get("name") or "")] = _check(str(it.get("name") or ""), it)
    return out


def expand(tpl, ports, caps):
    """One template over some ports of ONE device → (changes, skipped). A field the device can't change (its caps) is
    skipped with the reason, not refused: the HP has no port on/off and no PoE, for example."""
    pc = (caps or {}).get("port") or {}
    keep, skipped = {}, []
    for k, v in tpl["set"].items():
        can = pc.get("vlans") if k in ("untagged", "tagged") else pc.get(k)
        if k == "description":
            can = bool(can)
        elif isinstance(can, list):
            can = v in can
        if can:
            keep[k] = v
        else:
            skipped.append((k, "this switch can't change it" if not pc.get(k) and k not in ("untagged", "tagged")
                            else f"not one of this switch's values for {k}"))
    changes = [{"op": "port", "port": str(p), "set": dict(keep)} for p in ports] if keep else []
    return changes, skipped


def changeset_id(template, targets):
    raw = json.dumps([template, sorted((t["device"], sorted(map(str, t["ports"]))) for t in targets)], sort_keys=True)
    return "cs-" + hashlib.sha256(raw.encode()).hexdigest()[:10]


def targets_of(body, max_ports=64):
    """The request's targets [{device, ports}] checked: device ids, port ids, at most `max_ports` ports in all."""
    ts = body.get("targets") if isinstance(body, dict) else None
    if not isinstance(ts, list) or not ts:
        raise TemplateError("targets: [{device, ports: [...]}]")
    out, n = [], 0
    for t in ts:
        if not isinstance(t, dict) or not re.match(r"^[A-Za-z0-9_.-]{1,64}$", str(t.get("device") or "")):
            raise TemplateError("targets: each {device, ports}")
        ports = [str(p) for p in t.get("ports") or []]
        if not ports or not all(re.match(r"^[A-Za-z0-9/_.:+-]{1,32}$", p) for p in ports):
            raise TemplateError(f"targets: ports of {t['device']}")
        n += len(ports)
        out.append({"device": t["device"], "ports": sorted(set(ports), key=lambda x: (len(x), x))})
    if n > max_ports:
        raise TemplateError(f"at most {max_ports} ports in one change set")
    return out

"""The driver registry: every switch brand the lab can manage, in one table.

Adding a brand = a driver file (labswitch/drivers/<name>.py, docs/switches.md "Adding a brand") + ONE entry in DRIVERS
below. The entry says:
  * label, vendor: what the owner sees when picking a driver;
  * module, cls: where the driver class is (imported only when a device uses it: a brand's dependencies never load
    for the others);
  * fields: what the driver needs besides the address. Keys are fields of the netmgmt module's `devices` collection
    (modules/netmgmt/manifest.json; a new kind of credential = one new field there too). Per driver: label, help,
    required, default. The add-device form shows exactly these; tests/test_netmgmt.py checks they exist;
  * kwargs(values, files): the constructor arguments from a device record. `files(name, text)` writes a secret into a
    private runtime file and returns its path (ssh keys, known_hosts). Arguments the driver's constructor doesn't take
    are dropped (so a driver may add an optional `community=` later without a registry change);
  * poll_s: how often the inventory (+ neighbours and MAC table) reads the device by default (a device with ONE admin
    session, the HP 1800, is read rarely), metrics_s: how often its metrics() are read for /metrics (only drivers
    that implement metrics() themselves; HP: SNMP only, never its web UI), single_session: True when a read logs in
    to a one-session web UI (the UI then reads its config only when asked).

The detection hints for POST /api/devices/_detect are NOT here: they are the driver class's own `detect` attribute
(labswitch/drivers/base.py, docs/switches.md), read by hints() when a detect runs (the import stays lazy: nothing is
imported until a device uses the driver or the owner asks for a detect). Heuristics, shown with their evidence; the
owner confirms the pick.
"""
import importlib
import inspect
import ipaddress
import re

HOST_RE = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*\.?$")

# fields every device has, whatever the driver (the rest come from the driver's entry)
COMMON_FIELDS = ("name", "site", "driver", "address", "critical_ports", "port_labels", "map_node", "community")


def check_address(a):
    """A host name or an IP address (no scheme, port, path or credentials) → the clean text, or ValueError."""
    a = str(a or "").strip()
    if a.startswith("[") and a.endswith("]"):
        a = a[1:-1]
    try:
        return str(ipaddress.ip_address(a))
    except ValueError:
        pass
    if not HOST_RE.match(a) or a.replace(".", "").isdigit():
        raise ValueError("address: a host name or an IP address (no http://, port or path)")
    return a.rstrip(".").lower()


def host_part(address):
    """An address for a URL: IPv6 in brackets."""
    return f"[{address}]" if ":" in address else address


def http_url(v, https=True, port=None):
    scheme = "https" if https else "http"
    p = v.get("http_port") or port
    return f"{scheme}://{host_part(check_address(v.get('address')))}" + (f":{int(p)}" if p else "")


def _txt(v, k):
    x = v.get(k)
    return "" if x is None else str(x).strip()


# --- the drivers ----------------------------------------------------------------------------------------------------
# kwargs(values, files) → exactly the constructor's arguments (tests/test_labswitch_registry.py checks them against the
# real signatures; build() would drop an unknown one, but a silently dropped credential is a bug)
def _routeros(v, files):
    https = v.get("use_https", True) is not False
    return {"url": http_url(v, https), "username": _txt(v, "username"), "password": v.get("password") or "",
            "verify_tls": v.get("verify_tls", True) is not False}


def _hp1810g(v, files):
    # community → the driver reads inventory, neighbours, MAC table and counters over SNMP (no web session)
    return {"url": http_url(v, False), "password": v.get("password") or "", "community": _txt(v, "community")}


def _sg300(v, files):
    key = v.get("ssh_key") or ""
    kh = v.get("known_hosts") or ""
    return {"host": check_address(v.get("address")), "user": _txt(v, "username"),
            "identity": files("id", key.rstrip("\n") + "\n") if key else "",
            "known_hosts": files("known_hosts", kh.rstrip("\n") + "\n") if kh else "",
            "port": int(v.get("ssh_port") or 22)}


DRIVERS = {
    "routeros": {
        "label": "MikroTik RouterOS 7 (REST API)", "vendor": "MikroTik",
        "module": "labswitch.drivers.routeros", "cls": "RouterOS", "kwargs": _routeros,
        "fields": [
            {"key": "username", "required": True, "help": "a RouterOS user with the policies read, write, test, api, rest-api"},
            {"key": "password", "required": True},
            {"key": "use_https", "default": True, "label": "HTTPS (www-ssl)",
             "help": "off = plain http (the www service): the password then crosses the network readable"},
            {"key": "verify_tls", "default": True},
            {"key": "http_port", "help": "blank = 443 (https) / 80 (http)"},
        ],
        "poll_s": 60, "metrics_s": 60, "single_session": False,
    },
    "hp1810g": {
        "label": "HP ProCurve 1800-8G/-24G (J9029A/J9028A, web UI)", "vendor": "HP",
        "module": "labswitch.drivers.hp1810g", "cls": "HP1810G", "kwargs": _hp1810g,
        "fields": [
            {"key": "password", "label": "Web UI password", "help": "blank = the factory default (no password)"},
            {"key": "community", "help": "SNMP read community (System → SNMP; factory: public): link state, counters, uptime"},
        ],
        # ONE web admin session, bound to the client's IP: never taken from a person (the driver checks first), and
        # read rarely. Don't let the old hp1810g module read the same switch's web UI meanwhile (docs/netmgmt.md).
        "poll_s": 900, "metrics_s": 60, "single_session": True,
    },
    "sg300": {
        "label": "Cisco SG300 / Sx300 (CLI over ssh, untested)", "vendor": "Cisco",
        "module": "labswitch.drivers.sg300", "cls": "SG300", "kwargs": _sg300,
        "fields": [
            {"key": "username", "required": True, "help": "the ssh user whose key is under crypto key pubkey-chain ssh"},
            {"key": "ssh_key", "required": True, "help": "the private key (OpenSSH format); key auth only"},
            {"key": "known_hosts", "required": True,
             "help": "the switch's host key line(s) (ssh-keyscan, checked by hand): the connection is pinned to it"},
            {"key": "ssh_port", "help": "blank = 22"},
        ],
        "poll_s": 300, "metrics_s": 300, "single_session": False,     # one ssh session per read: not too often
    },
}


def names():
    return sorted(DRIVERS)


def entry(name):
    e = DRIVERS.get(name)
    if not e:
        raise KeyError(f"no driver {name!r} (known: {', '.join(names())})")
    return e


def driver_class(name):
    """The driver's class, imported now (lazily: only the brands in use are ever imported)."""
    e = entry(name)
    return getattr(importlib.import_module(e["module"]), e["cls"])


def _accepts(cls, kwargs):
    try:
        params = inspect.signature(cls.__init__).parameters
    except (TypeError, ValueError):
        return kwargs
    if any(p.kind == p.VAR_KEYWORD for p in params.values()):
        return kwargs
    return {k: v for k, v in kwargs.items() if k in params}


def build(name, values, files=None, cls=None):
    """A driver instance for one device record (`values`: the collection item's values, secrets opened).
    ValueError when the record can't make one (bad address, missing field)."""
    e = entry(name)
    for f in e["fields"]:
        if f.get("required") and values.get(f["key"]) in (None, ""):
            raise ValueError(f"{f['key']} is needed for {e['label']}")
    files = files or (lambda n, text: (_ for _ in ()).throw(ValueError(f"{n}: no place for key files")))
    cls = cls or driver_class(name)
    return cls(**_accepts(cls, e["kwargs"](values, files)))


def public(manifest_fields=None):
    """The registry for the UI (GET /api/drivers): per driver its label and the form fields, each merged with the
    collection field of the same key from the manifest (type, label, help, multiline), the driver's own words first."""
    mf = {f["key"]: f for f in manifest_fields or []}
    out = []
    for n in names():
        e = DRIVERS[n]
        fields = []
        for f in e["fields"]:
            base = {k: mf.get(f["key"], {}).get(k) for k in ("type", "label", "help", "multiline", "placeholder", "min", "max")
                    if mf.get(f["key"], {}).get(k) is not None}
            fields.append({**base, **{k: v for k, v in f.items()}, "type": base.get("type", "text")})
        try:
            detect = hints(n)
        except (ImportError, AttributeError):
            detect = {}
        out.append({"name": n, "label": e["label"], "vendor": e["vendor"], "fields": fields, "pollS": e["poll_s"],
                    "metricsS": e.get("metrics_s"), "singleSession": e["single_session"], "detect": detect})
    return out


# --- detection --------------------------------------------------------------------------------------------------
# the driver `detect` keys the matcher reads, and what each scores (a vendor OID is near-certain, a page text a hint)
HINT_KEYS = ("sys_object_id", "sys_descr", "lldp_sys_desc", "http", "ssh_banner")
SCORES = {"sys_object_id": 5, "sys_descr": 3, "lldp_sys_desc": 3, "http": 2, "ssh_banner": 2}


def hints(name):
    """The driver's detection hints: its class's `detect` attribute (the one source of truth; the class is imported
    now, lazily). Only the lists the matcher uses + "verified"; anything else there is a note for people."""
    d = getattr(driver_class(name), "detect", None) or {}
    return {k: [str(x) for x in d[k]] for k in HINT_KEYS + ("verified",) if isinstance(d.get(k), (list, tuple))}


def _oid_under(oid, prefix):
    prefix = prefix.strip(".")
    return oid == prefix or oid.startswith(prefix + ".")


def _rx(patterns, text):
    for rx in patterns:
        try:
            if re.search(rx, text, re.I | re.M):
                return True
        except re.error:
            continue
    return False


def match(evidence, hints_of=None):
    """evidence = {"snmp": {"sysObjectID", "sysDescr"} | None, "http": [{"title", "server", "url", "text"?}], "ssh":
    {"banner"} | None, "lldp_sys_desc"?: text} → [{"driver", "label", "score", "why": [text]}] best first (score > 0
    only). The hints are each driver class's `detect` (hints_of(name) stands in for hints() in tests). A page's `text`
    is the start of its HTML (labswitch.probe.http_peek); without it the title is matched as "<title>…</title>"."""
    hints_of = hints_of or hints
    snmp = evidence.get("snmp") or {}
    pages = evidence.get("http") or []
    ssh = evidence.get("ssh") or {}
    out = []
    for n in names():
        try:
            d = hints_of(n)
        except (ImportError, AttributeError):
            continue
        score, why = 0, []
        oid = str(snmp.get("sysObjectID") or "").strip(".")
        if oid and any(_oid_under(oid, p) for p in d.get("sys_object_id", [])):
            score += SCORES["sys_object_id"]
            why.append(f"SNMP sysObjectID {oid}")
        descr = str(snmp.get("sysDescr") or "")
        if descr and _rx(d.get("sys_descr", []), descr):
            score += SCORES["sys_descr"]
            why.append(f"SNMP sysDescr \"{descr[:80]}\"")
        lldp = str(evidence.get("lldp_sys_desc") or "")
        if lldp and _rx(d.get("lldp_sys_desc", []), lldp):
            score += SCORES["lldp_sys_desc"]
            why.append(f"LLDP system description \"{lldp[:80]}\"")
        for h in pages:
            t = str(h.get("title") or "")
            text = str(h.get("text") or "") or (f"<title>{t}</title>" if t else "")
            if text and _rx(d.get("http", []), text):
                score += SCORES["http"]
                why.append(f"{h.get('url', 'web')} " + (f"title \"{t[:80]}\"" if t else "page text"))
        b = str(ssh.get("banner") or "")
        if b and _rx(d.get("ssh_banner", []), b):
            score += SCORES["ssh_banner"]
            why.append(f"ssh banner \"{b[:60]}\"")
        if score:
            out.append({"driver": n, "label": DRIVERS[n]["label"], "score": score, "why": why})
    return sorted(out, key=lambda x: (-x["score"], x["driver"]))

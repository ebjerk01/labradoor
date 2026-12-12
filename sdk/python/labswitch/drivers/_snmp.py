"""SNMP v2c for drivers (stdlib only): a tiny GET/GETBULK client and pure readers of the standard MIBs over any
transport with `get(oids) → {oid: value|None}` and `walk(root) → [(oid, value)]` (the client below, or
labswitch.fixtures.ReplaySnmp in tests). Values: int (INTEGER, Counter, Gauge, TimeTicks), bytes (OCTET STRING), str
(OBJECT IDENTIFIER without a leading dot, IpAddress dotted). OIDs never carry a leading dot.

Not a driver (the leading underscore keeps it out of driver lists). The BER code is the same as
connectors/hp1810g/connector.py's (which predates this module and keeps its own copy).

MIBs read here: SNMPv2-MIB system, IF-MIB ifTable/ifXTable, BRIDGE-MIB dot1dBasePortIfIndex/dot1dTpFdbPort,
Q-BRIDGE-MIB dot1qTpFdbPort/Status (MAC table with the VLAN), LLDP-MIB (lldpLocPortTable, lldpRemTable,
lldpRemManAddrTable), ENTITY-MIB entPhysicalTable.
"""
import random
import socket
import time

from .base import DriverError, norm_caps, norm_mac

SYS = "1.3.6.1.2.1.1"
SYS_DESCR, SYS_OBJECT_ID, SYS_UPTIME, SYS_CONTACT, SYS_NAME, SYS_LOCATION = (f"{SYS}.{i}.0" for i in (1, 2, 3, 4, 5, 6))
IF = "1.3.6.1.2.1.2.2.1"
IFX = "1.3.6.1.2.1.31.1.1.1"
IF_COLS = {"descr": IF + ".2", "speed": IF + ".5", "admin": IF + ".7", "oper": IF + ".8", "inOct32": IF + ".10",
           "inDisc": IF + ".13", "inErr": IF + ".14", "outOct32": IF + ".16", "outDisc": IF + ".19", "outErr": IF + ".20",
           "name": IFX + ".1", "inOct": IFX + ".6", "outOct": IFX + ".10", "highSpeed": IFX + ".15", "alias": IFX + ".18"}
BASE_PORT_IF = "1.3.6.1.2.1.17.1.4.1.2"
FDB_PORT = "1.3.6.1.2.1.17.4.3.1.2"
QFDB_PORT = "1.3.6.1.2.1.17.7.1.2.2.1.2"
QFDB_STATUS = "1.3.6.1.2.1.17.7.1.2.2.1.3"
LLDP = "1.0.8802.1.1.2.1"
LLDP_LOC_PORT_ID, LLDP_LOC_PORT_DESC = LLDP + ".3.7.1.3", LLDP + ".3.7.1.4"
LLDP_REM = LLDP + ".4.1.1"      # .4 chassis subtype .5 chassis id .6 port subtype .7 port id .8 port desc .9 name .10 desc .12 caps enabled
LLDP_REM_MAN = LLDP + ".4.2.1"  # index: timeMark.localPort.remIndex.addrSubtype.addrLen.addr… ; .3 = ifSubtype
ENT = "1.3.6.1.2.1.47.1.1.1.1"
ENT_COLS = {"descr": ENT + ".2", "class": ENT + ".5", "name": ENT + ".7", "hw": ENT + ".8", "fw": ENT + ".9", "sw": ENT + ".10",
            "serial": ENT + ".11", "mfg": ENT + ".12", "model": ENT + ".13"}
ENT_CLASS = {3: "chassis", 4: "backplane", 5: "container", 6: "psu", 7: "fan", 8: "sensor", 9: "module", 10: "port", 11: "stack"}
LLDP_CAP_BITS = ("other", "repeater", "bridge", "wlan-ap", "router", "phone", "docsis", "station", "cvlan", "svlan", "tpmr")


# --- BER (just enough for GET / GETBULK) ----------------------------------------------------------------------
class SnmpError(DriverError):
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
    if tag in (0x41, 0x42, 0x43, 0x46):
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
    """SNMP v2c over UDP: get(oids) and walk(root). Read-only by construction (there is no SET)."""

    def __init__(self, host="", community="", port=161, timeout=2.0, retries=1, chunk=40):
        self.host, self.community, self.port = host, community, port
        self.timeout, self.retries, self.chunk = timeout, retries, chunk

    def _ask(self, pdu_tag, oids, non_rep=0, max_rep=0):
        if not self.host or not self.community:
            raise SnmpError("SNMP not configured")
        last = None
        for _ in range(self.retries + 1):
            rid = random.randint(1, 2**31 - 1)
            s = socket.socket(socket.AF_INET6 if ":" in self.host else socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.settimeout(self.timeout)
                s.connect((self.host, self.port))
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
                raise SnmpError(f"SNMP: {e.__class__.__name__}") from None
            finally:
                s.close()
        raise SnmpError("SNMP: no answer (wrong community, SNMP off, or unreachable)") from last

    def get(self, oids):
        oids, out = [o.strip(".") for o in oids], {}
        for i in range(0, len(oids), self.chunk):
            out.update({o: (None if v is END else v) for o, v in self._ask(0xA0, oids[i:i + self.chunk])})
        return out

    def walk(self, root, max_rep=16, limit=10000):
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


# --- pure readers ---------------------------------------------------------------------------------------------
def txt(v):
    if isinstance(v, (bytes, bytearray)):
        return bytes(v).decode("latin-1").rstrip("\x00").strip()
    return "" if v is None else str(v)


def column(snmp, root):
    """A table column → {index suffix (str): value}; {} when the agent doesn't have it."""
    n = len(root.strip(".")) + 1
    try:
        return {o[n:]: v for o, v in snmp.walk(root)}
    except SnmpError:
        raise
    except DriverError:
        return {}


def system(snmp):
    """→ {descr, object_id, uptime_s, contact, name, location}."""
    g = snmp.get([SYS_DESCR, SYS_OBJECT_ID, SYS_UPTIME, SYS_CONTACT, SYS_NAME, SYS_LOCATION])
    up = g.get(SYS_UPTIME)
    return {"descr": txt(g.get(SYS_DESCR)), "object_id": txt(g.get(SYS_OBJECT_ID)).strip("."),
            "uptime_s": up // 100 if isinstance(up, int) else None, "contact": txt(g.get(SYS_CONTACT)),
            "name": txt(g.get(SYS_NAME)), "location": txt(g.get(SYS_LOCATION))}


def interfaces(snmp, cols=("descr", "name", "oper", "admin", "speed", "highSpeed", "inOct", "outOct", "inOct32", "outOct32",
                           "inErr", "outErr", "inDisc", "outDisc")):
    """→ {ifIndex (str): {col: value}} for the asked IF-MIB columns."""
    out = {}
    for k in cols:
        for idx, v in column(snmp, IF_COLS[k]).items():
            out.setdefault(idx, {})[k] = v
    return out


def if_metrics(row):
    """One interfaces() row → the metrics() port fields (64-bit counters when the agent has them)."""
    up = row.get("oper") == 1 if row.get("oper") is not None else None
    hs = row.get("highSpeed")
    sp = hs if isinstance(hs, int) and hs else (row["speed"] // 1000000 if isinstance(row.get("speed"), int) else None)
    pick = lambda a, b: row.get(a) if row.get(a) is not None else row.get(b)  # noqa: E731
    return {"rx_bytes": pick("inOct", "inOct32"), "tx_bytes": pick("outOct", "outOct32"), "rx_err": row.get("inErr"),
            "tx_err": row.get("outErr"), "rx_disc": row.get("inDisc"), "tx_disc": row.get("outDisc"), "up": up,
            "speed_mbps": (sp or 0) if up else (0 if up is False else None)}


def _mac_from_index(parts):
    if len(parts) != 6 or not all(p.isdigit() and int(p) < 256 for p in parts):
        return None
    return ":".join(f"{int(p):02x}" for p in parts)


def fdb(snmp, port_of_if):
    """The learned MAC table → [{mac, vlan, port, dynamic}]. Q-BRIDGE (with VLAN; status learned=3 → dynamic,
    self=4 left out) when the agent has it, else BRIDGE-MIB (VLAN None). `port_of_if` maps an ifIndex (str) to the
    driver's port id (None = not a front port: left out). Group addresses are left out."""
    base = {k: str(v) for k, v in column(snmp, BASE_PORT_IF).items()}
    out = []
    q = column(snmp, QFDB_PORT)
    if q:
        status = column(snmp, QFDB_STATUS)
        for idx, bport in q.items():
            parts = idx.split(".")
            mac = _mac_from_index(parts[1:])
            st = status.get(idx)
            port = port_of_if(base.get(str(bport), ""))
            if not mac or not port or st == 4 or int(mac[:2], 16) & 1:
                continue
            out.append({"mac": mac, "vlan": int(parts[0]) if parts[0].isdigit() and parts[0] != "0" else None, "port": port,
                        "dynamic": (st == 3) if st is not None else None})
    else:
        for idx, bport in column(snmp, FDB_PORT).items():
            mac = _mac_from_index(idx.split("."))
            port = port_of_if(base.get(str(bport), ""))
            if not mac or not port or int(mac[:2], 16) & 1:
                continue
            out.append({"mac": mac, "vlan": None, "port": port, "dynamic": None})
    out.sort(key=lambda m: (str(m["port"]), m["vlan"] or 0, m["mac"]))
    return out


def _lldp_id(subtype, v):
    """LLDP chassis/port id by subtype: MAC addresses (chassis 4, port 3) as aa:bb:…, network addresses dotted,
    the rest as text."""
    if isinstance(v, (bytes, bytearray)):
        if len(v) == 6 and subtype in ("mac",):
            return norm_mac(v)
        if subtype == "addr" and len(v) == 5 and v[0] == 1:
            return ".".join(str(b) for b in v[1:])
        s = txt(v)
        return s if s.isprintable() else (norm_mac(v) or bytes(v).hex())
    return txt(v)


def _caps_bits(v):
    """LLDP's system-capabilities BITS (first octet: bit 0 = other … MSB first) → CAPS words."""
    if not isinstance(v, (bytes, bytearray)) or not v:
        return []
    n = int.from_bytes(bytes(v[:2]).ljust(2, b"\x00"), "big")
    return norm_caps([w for i, w in enumerate(LLDP_CAP_BITS) if n & (0x8000 >> i)])


def lldp_neighbors(snmp, port_of_local):
    """LLDP-MIB remote table → neighbors() rows. `port_of_local(localPortNum (str), loc_port_id, loc_port_desc)` →
    the driver's port id."""
    cols = {k: column(snmp, f"{LLDP_REM}.{c}") for k, c in
            (("csub", 4), ("cid", 5), ("psub", 6), ("pid", 7), ("pdesc", 8), ("name", 9), ("desc", 10), ("caps", 12))}
    loc_id, loc_desc = column(snmp, LLDP_LOC_PORT_ID), column(snmp, LLDP_LOC_PORT_DESC)
    man = {}
    for idx in column(snmp, f"{LLDP_REM_MAN}.3"):     # lldpRemManAddrIfSubtype: the address is in the index
        p = idx.split(".")
        if len(p) >= 9 and p[3] == "1" and p[4] == "4":    # IPv4
            man.setdefault(".".join(p[:3]), ".".join(p[5:9]))
    out = []
    for idx in sorted(cols["cid"], key=lambda s: [int(x) for x in s.split(".") if x.isdigit()]):
        p = idx.split(".")
        if len(p) < 3:
            continue
        local = p[1]
        csub, psub = cols["csub"].get(idx), cols["psub"].get(idx)
        pid = _lldp_id({3: "mac", 4: "addr"}.get(psub, "text"), cols["pid"].get(idx))
        out.append({"local_port": port_of_local(local, txt(loc_id.get(local)), txt(loc_desc.get(local))),
                    "chassis_id": _lldp_id({4: "mac", 5: "addr"}.get(csub, "text"), cols["cid"].get(idx)),
                    "port_id": pid or txt(cols["pdesc"].get(idx)) or None,
                    "port_desc": txt(cols["pdesc"].get(idx)) or None,
                    "sys_name": txt(cols["name"].get(idx)) or None, "sys_desc": txt(cols["desc"].get(idx)) or None,
                    "mgmt_addr": man.get(idx), "caps": _caps_bits(cols["caps"].get(idx)), "proto": "lldp"})
    return out


def entities(snmp):
    """ENTITY-MIB entPhysicalTable → [{index, class, descr, name, hw, fw, sw, serial, mfg, model}] ([] when absent)."""
    rows = {}
    for k, root in ENT_COLS.items():
        for idx, v in column(snmp, root).items():
            rows.setdefault(idx, {"index": idx})[k] = ENT_CLASS.get(v, "other") if k == "class" else txt(v)
    return [rows[k] for k in sorted(rows, key=lambda s: int(s) if s.isdigit() else 0)]

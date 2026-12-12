"""Read-only probes for "what is at this address?" (netmgmt's POST /api/devices/_detect). Nothing here logs in:

  * SNMP v2c GET of sysDescr + sysObjectID, only with a community the owner typed (none = no SNMP probe);
  * HTTP(S) GET / without credentials: the page title and the Server header (no redirects followed, TLS not
    verified: this only reads what the device shows anyone);
  * TCP 22: the SSH banner the server sends first (the client sends nothing).

Short timeouts; the probes run in parallel. labswitch.registry.match() turns the evidence into suggested drivers.
"""
import http.client
import ipaddress
import random
import re
import socket
import ssl
import threading

SYS_DESCR, SYS_OID = "1.3.6.1.2.1.1.1.0", "1.3.6.1.2.1.1.2.0"
TITLE_RE = re.compile(rb"<title[^>]*>(.*?)</title>", re.I | re.S)


class ProbeError(Exception):
    pass


# --- SNMP v2c GET (just enough BER) -------------------------------------------------------------------------------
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
        raise ProbeError("truncated SNMP answer")
    tag, n = buf[i], buf[i + 1]
    i += 2
    if n & 0x80:
        k = n & 0x7F
        if not 0 < k <= 4 or i + k > len(buf):
            raise ProbeError("bad BER length")
        n = int.from_bytes(buf[i:i + k], "big")
        i += k
    if i + n > len(buf):
        raise ProbeError("truncated SNMP answer")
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


def snmp_request(community, rid, oids):
    vbl = b"".join(_tlv(0x30, _oid(o) + b"\x05\x00") for o in oids)
    pdu = _tlv(0xA0, _int(rid) + _int(0) + _int(0) + _tlv(0x30, vbl))
    return _tlv(0x30, _int(1) + _tlv(0x04, community.encode()) + pdu)


def snmp_response(data):
    """→ (request id, {oid: str value}) of a GET answer (octet strings as text, OIDs dotted)."""
    _, msg, _ = _read(data, 0)
    _, _v, i = _read(msg, 0)
    _, _c, i = _read(msg, i)
    tag, pdu, _ = _read(msg, i)
    if tag != 0xA2:
        raise ProbeError("not an SNMP response")
    _, rid, j = _read(pdu, 0)
    _, est, j = _read(pdu, j)
    _, _e, j = _read(pdu, j)
    _, vbl, _ = _read(pdu, j)
    if int.from_bytes(est, "big"):
        raise ProbeError("SNMP error status")
    out, k = {}, 0
    while k < len(vbl):
        _, vb, k = _read(vbl, k)
        _, o, m = _read(vb, 0)
        t, v, _ = _read(vb, m)
        out[_oid_str(o)] = _oid_str(v) if t == 0x06 else bytes(v).decode("latin-1").strip() if t == 0x04 else None
    return int.from_bytes(rid, "big", signed=True), out


def snmp_get(host, community, oids=(SYS_DESCR, SYS_OID), timeout=2.0, port=161):
    rid = random.randint(1, 2**31 - 1)
    fam = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(fam, socket.SOCK_DGRAM) as s:
        s.settimeout(timeout)
        try:
            s.connect((host, port))
            s.send(snmp_request(community, rid, list(oids)))
            while True:
                got, vals = snmp_response(s.recv(65535))
                if got == rid:
                    return vals
        except (socket.timeout, TimeoutError):
            raise ProbeError("no SNMP answer (wrong community, SNMP off, or unreachable)") from None
        except OSError as e:
            raise ProbeError(f"SNMP: {e.__class__.__name__}") from None


# --- HTTP and SSH ---------------------------------------------------------------------------------------------------
def http_peek(host, https, timeout=3.0, port=None):
    """GET / without credentials → {url, status, title, server, location, text (the page's first 16 KB)}."""
    h = f"[{host}]" if ":" in host else host
    if https:
        ctx = ssl.create_default_context()
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE   # only reading the public page
        c = http.client.HTTPSConnection(host, port or 443, timeout=timeout, context=ctx)
    else:
        c = http.client.HTTPConnection(host, port or 80, timeout=timeout)
    url = f"{'https' if https else 'http'}://{h}/"
    try:
        c.request("GET", "/", headers={"User-Agent": "labradoor-detect", "Accept": "text/html"})
        r = c.getresponse()
        body = r.read(65536)
    except (OSError, http.client.HTTPException) as e:
        raise ProbeError(f"{url}: {e.__class__.__name__}") from None
    finally:
        c.close()
    m = TITLE_RE.search(body)
    title = re.sub(r"\s+", " ", m.group(1).decode("latin-1")).strip()[:200] if m else ""
    # text: the start of the page for the drivers' `detect` regexes (registry.match); the connector doesn't pass it on
    return {"url": url, "status": r.status, "title": title, "server": (r.getheader("Server") or "").strip()[:120],
            "location": (r.getheader("Location") or "")[:200], "text": body[:16384].decode("latin-1")}


def ssh_banner(host, port=22, timeout=2.5):
    try:
        with socket.create_connection((host, port), timeout=timeout) as s:
            s.settimeout(timeout)
            buf = b""
            while b"\n" not in buf and len(buf) < 512:
                chunk = s.recv(256)
                if not chunk:
                    break
                buf += chunk
    except (OSError, socket.timeout) as e:
        raise ProbeError(f"ssh: {e.__class__.__name__}") from None
    line = buf.split(b"\n")[0].decode("latin-1").strip()
    if not line.startswith("SSH-"):
        raise ProbeError("port 22 answers, but not with an SSH banner")
    return {"banner": line[:120]}


# --- the address and all probes together --------------------------------------------------------------------------
def resolve(address):
    """The address → an IP to probe. Refuses this host and non-unicast addresses (a detect never probes the lab host
    itself, multicast or link-local)."""
    try:
        infos = socket.getaddrinfo(address, None, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise ProbeError(f"{address}: name not found") from None
    ip = ipaddress.ip_address(infos[0][4][0])
    if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        raise ProbeError(f"{address}: not a device address ({ip})")
    return str(ip)


def detect(address, community="", timeout=3.0, probes=None):
    """Every probe at once → {"ip", "snmp", "http": [..], "ssh", "errors": {probe: text}}. `probes` replaces the real
    probe functions (tests)."""
    fns = probes or {"snmp": lambda ip: snmp_get(ip, community, timeout=min(timeout, 2.0)) if community else None,
                     "http": lambda ip: http_peek(ip, False, timeout), "https": lambda ip: http_peek(ip, True, timeout),
                     "ssh": lambda ip: ssh_banner(ip, timeout=min(timeout, 2.5))}
    ip = resolve(address) if not probes else address
    got, errors = {}, {}

    def run(k):
        try:
            got[k] = fns[k](ip)
        except ProbeError as e:
            errors[k] = str(e)
        except Exception as e:  # noqa: BLE001  (one odd answer must not fail the others)
            errors[k] = f"{e.__class__.__name__}"
    ts = [threading.Thread(target=run, args=(k,), daemon=True) for k in fns]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout + 1.0)
    snmp = got.get("snmp")
    if not community and not probes:
        errors["snmp"] = "no community given: SNMP not asked"
    return {"ip": ip,
            "snmp": {"sysDescr": snmp.get(SYS_DESCR) or "", "sysObjectID": snmp.get(SYS_OID) or ""} if snmp else None,
            "http": [x for x in (got.get("http"), got.get("https")) if x],
            "ssh": got.get("ssh"), "errors": errors}

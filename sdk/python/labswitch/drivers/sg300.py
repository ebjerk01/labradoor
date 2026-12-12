"""Cisco Small Business SG300 (Sx300 family, firmware 1.4.x; written for the SG300-10PP) over its CLI through ssh.

UNTESTED AGAINST HARDWARE. Every parser is unit-tested against REPRESENTATIVE output (tests/fixtures/sg300/), laid out
after Cisco's Sx300 CLI guide for 1.4, not recorded from the owner's unit. Record the real output and check each parser
before the first write (docs/sg300-bringup.md, "What is untested").

Transport: the OpenSSH client (subprocess), key auth only: BatchMode=yes, a pinned known_hosts file, an identity file
from the config. One ssh session per read/apply; SSHCli waits for the prompt before each line (a small expect loop),
so nothing depends on the switch keeping type-ahead. The session starts with `terminal datadump` (no --More-- paging)
and the transcript is split at the echoed prompts. On the switch: `ip ssh server`, `ip ssh pubkey-auth auto-login`
(without auto-login it asks for a CLI login after the key), and the key under `crypto key pubkey-chain ssh` /
`user-key <user> rsa`. Password-only SSH would need an interactive client that answers the login prompts with a
password (pexpect/paramiko): stdlib can't do that, so this driver doesn't. Firmware 1.4 offers only old algorithms
(sha1 key exchange, ssh-rsa); LEGACY_SSH re-enables them for this one connection, nowhere else.

Read (one session): show version / system / inventory; show interfaces configuration (admin state, negotiation, set
speed/duplex) + status (link); show interfaces description; show vlan (ids, names); show interfaces switchport giN
(mode, PVID, membership: one per port, so VLAN members never come from show vlan's wrapped range lists); show power
inline (budget + per port); show mac address-table.
Write (config mode, one session; commands_for):
    enabled               shutdown | no shutdown
    description           description "…" | no description
    speed                 negotiation | speed 10|100 + duplex half|full + no negotiation  (no forced 1000: 1000BASE-T
                          needs autonegotiation)
    poe                   power inline auto | power inline never
    pvid/untagged/tagged  switchport mode access|trunk|general (the simplest mode that can hold the result) + its
                          access vlan / trunk native+allowed / general pvid+allowed commands
    poe-cycle             power inline never, POE_OFF_S seconds, power inline auto (two sessions)
    system name           hostname
The CLI goes on after a refused command: any "%" error fails the apply, and the engine's read-back puts back what the
earlier lines did. Changes live in the running config until save() (caps save="explicit"). Rollback: "connector" (the
firmware has no commit-confirm timer). The switch takes several SSH sessions at once: no busy case like the 1810G.

Network management reads (optional driver methods; show commands only, parsers against REPRESENTATIVE output too):
    inventory   show version / system / inventory (chassis + SFP modules) / power inline (budget, used)
    neighbors   show lldp neighbors (the table), then show lldp neighbors giN per port that has one (system
                description, management address, port description) in a second session. LLDP only (no CDP).
    macs        show mac address-table
    metrics     show interfaces counters giN per port (octets, error counters), show interfaces status (link,
                speed), show power inline consumption (W per port), show cpu utilization, show system (uptime,
                temperature)
    probe       show version (one session: the key, the pinned host key and auto-login all work)
"""
import os
import re
import select
import subprocess
import time

from ..model import SPEEDS, VLAN_FIELDS, ChangeError, caps, port_by_id
from .base import (DEVICE_METRIC_KEYS, PORT_METRIC_KEYS, Driver, DriverError, inventory_shape, neighbor_shape, norm_mac,
                   probe_fail, probe_ok, shaped)

SG_SPEEDS = [s for s in SPEEDS if s != "1000-full"]
DESC_MAX = 64                       # Sx300 guide: description up to 64 characters
DESC_BAD = set('"?\\')              # '"' ends the quoted string, '?' opens CLI help even inside quotes
HOST_OK = re.compile(r"^[A-Za-z](?:[A-Za-z0-9-]{0,56}[A-Za-z0-9])?$")   # RFC 1123 label, as the hostname command wants
MODES = {"access": "access", "trunk": "trunk", "general": "hybrid"}       # SG300 mode → model mode
SG_MODE = {v: k for k, v in MODES.items()}
POE_OFF_S = 5
# what a 1.4.11.5 unit was seen to offer (dh group-exchange/group1 sha1, ssh-rsa host key; aes-ctr needs no override)
LEGACY_SSH = ("-o", "KexAlgorithms=+diffie-hellman-group-exchange-sha1,diffie-hellman-group14-sha1,diffie-hellman-group1-sha1",
              "-o", "HostKeyAlgorithms=+ssh-rsa", "-o", "PubkeyAcceptedAlgorithms=+ssh-rsa")
PREAMBLE = ("terminal datadump", "terminal width 511")   # no paging; no wrapped lines (errors here are ignored)
READ_CMDS = ("show version", "show system", "show inventory", "show interfaces configuration", "show interfaces status",
             "show interfaces description", "show vlan", "show power inline", "show mac address-table")
OPTIONAL = {"show inventory", "show power inline", "show mac address-table"}   # absent on some models: read without
_PROMPT = re.compile(r"^[^\s#]+(?:\([\w-]+\))?#\s?(.*)$")
# a prompt, or the save question: '(Y/N)[N] ?' in the guide, '? [yes/press any key for no]....' in a 1.4 capture
_PROMPT_END = re.compile(r"(?:^|\n)[^\s#]+(?:\([\w-]+\))?#\s*$|\(Y/N\)\s*\[[YN]\]\s*\?\s*$|\[yes/press any key for no\]\.*\s*$",
                         re.I)
STATIC_KINDS = {"", "s", "d", "static", "system", "default"}   # membership set by config (the rest: GVRP, voice, guest…)
_SYSLOG = re.compile(r"%[A-Z0-9_]+-[A-Z]-")    # %LINK-W-Down, %COPY-I-FILECPY: messages, not answers to a command
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b[()][A-Z0-9]|[\x00-\x08\x0b\x0c\x0e-\x1f]")


def clean(text):
    """Strip the terminal noise a pty session carries (ANSI codes, CR, backspaces)."""
    return _ANSI.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))


# --- transport ------------------------------------------------------------------------------------------------
class Cli:
    """run(lines) → the transcript of one session that sent PREAMBLE, `lines`, then `exit`: each line echoed after
    its prompt ('switch-a#show vlan', 'switch-a(config-if)#shutdown'), then its output. Tests use a fake."""

    def run(self, lines):
        raise NotImplementedError


class SSHCli(Cli):
    def __init__(self, host, user, identity, known_hosts, port=22, timeout=90, extra_opts=LEGACY_SSH, ssh="ssh"):
        for v, what in ((host, "host"), (user, "user")):
            if not v or str(v).startswith("-") or any(c.isspace() for c in str(v)):
                raise DriverError(f"bad ssh {what} in the switch config")   # never let a value become an ssh option
        if not identity or not known_hosts:
            raise DriverError("the switch config needs an identity file and a known_hosts file")
        self.host, self.user, self.identity, self.known_hosts = host, user, identity, known_hosts
        self.port, self.timeout, self.extra_opts = int(port), timeout, tuple(extra_opts)
        self.ssh = [ssh] if isinstance(ssh, str) else list(ssh)

    def argv(self):
        # -tt: the Sx300 shell is interactive only (prompts, echo); -F /dev/null: the connector user's ssh config
        # can't change what is pinned here
        return [*self.ssh, "-tt", "-F", "/dev/null", "-p", str(self.port), "-i", self.identity,
                "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "StrictHostKeyChecking=yes",
                "-o", f"UserKnownHostsFile={self.known_hosts}", "-o", "GlobalKnownHostsFile=/dev/null",
                "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=10", "-o", "LogLevel=ERROR",
                *self.extra_opts, "-l", self.user, "--", self.host]

    def run(self, lines):
        try:
            p = subprocess.Popen(self.argv(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except OSError as e:
            raise DriverError(f"cannot start the ssh client ({e.__class__.__name__})") from None
        buf, mark, end = b"", 0, time.monotonic() + self.timeout
        try:
            for line in (*PREAMBLE, *lines, "exit"):
                buf = self._wait(p, buf, mark, end)
                mark = len(buf)
                try:
                    p.stdin.write(line.encode("ascii", "replace") + b"\n")
                    p.stdin.flush()
                except BrokenPipeError:
                    raise self._gone(p, "the switch closed the session") from None
            out, _ = p.communicate(timeout=max(1.0, end - time.monotonic()))
            return clean((buf + (out or b"")).decode("latin-1"))
        except subprocess.TimeoutExpired:
            raise DriverError("the switch's CLI did not finish in time") from None
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()

    def _wait(self, p, buf, mark, end):
        """Read until what came after `mark` ends in a prompt (or the Y/N question). → the longer buffer."""
        fd = p.stdout.fileno()
        while not _PROMPT_END.search(clean(buf[mark:].decode("latin-1"))):
            left = end - time.monotonic()
            if left <= 0 or not select.select([fd], [], [], left)[0]:
                raise DriverError("no prompt from the switch in time (auto-login off, or a login menu?)")
            chunk = os.read(fd, 65536)   # the raw fd: a buffered read could hold data select() no longer sees
            if not chunk:
                raise self._gone(p, "the switch closed the session")
            buf += chunk
        return buf

    @staticmethod
    def _gone(p, what):
        try:
            _, err = p.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            err = b""
        tail = [x.strip() for x in (err or b"").decode("latin-1").splitlines() if x.strip()]
        return DriverError(f"{what}: {tail[-1][:200]}" if tail else what)   # ssh's own last word: no secrets in it


def split_transcript(text, cmds):
    """A session transcript → {command: its output}. The switch echoes every command after its prompt
    ('switch-a#show vlan'); the prompt is learned from the `terminal datadump` echo, so output text with a '#' in it
    (a description) can't pass for one."""
    lines = clean(text).split("\n")
    host = None
    for line in lines:
        m = re.search(r"([^\s#]+?)#\s*terminal datadump\s*$", line)
        if m:
            host = m.group(1)
            break
    if host is None:
        raise DriverError("no CLI prompt in the switch's answer (is ssh auto-login on?)")
    prompt = re.compile(r"^%s(?:\([\w-]+\))?#\s?(.*)$" % re.escape(host))
    out, cur = {}, None
    for line in lines:
        m = prompt.match(line)
        if m:
            cur = m.group(1).strip()
            out.setdefault(cur, [])
        elif cur is not None:
            out[cur].append(line)
    missing = [c for c in cmds if c not in out]
    if missing:
        raise DriverError(f"no answer to {missing[0]!r} in the CLI session")
    return {c: "\n".join(out[c]).strip("\n") for c in cmds}


def cli_errors(text, ignore=PREAMBLE):
    """The refusals in a transcript or section: lines starting with '%' ('% bad parameter value', '% Unrecognized
    command'), each with the command it answered when the transcript has the echo. Syslog messages (%LINK-W-Down after
    a shutdown, %COPY-I-FILECPY) are not answers and don't count; what didn't take is caught by the read-back. Answers
    to `ignore` (the session preamble: a firmware without `terminal width` is fine) don't count either."""
    errs, last = [], None
    for line in clean(text).split("\n"):
        m = _PROMPT.match(line)
        if m:
            last = m.group(1).strip()
            continue
        s = line.strip()
        if s.startswith("%") and not _SYSLOG.match(s) and last not in ignore:
            errs.append(f"{last}: {s}" if last else s)
    return errs


# --- parsers (pure) ---------------------------------------------------------------------------------------------
def _num(port):
    return int(re.sub(r"\D", "", port) or 0)


def _gi_rows(text):
    """→ [(gi port, rest of line)] for the table rows of physical ports."""
    out = []
    for line in clean(text).split("\n"):
        m = re.match(r"^(gi\d+)(?:\s+(.*?))?\s*$", line.strip())
        if m:
            out.append((m.group(1), m.group(2) or ""))
    return out


def _port_table(text, what):
    """show interfaces status/configuration: Port Type Duplex Speed Neg Flow-ctrl State(Link|Admin) BackPressure Mdix.
    Every column has a token ('--' when there is no value), so a whitespace split is enough."""
    out = {}
    for port, rest in _gi_rows(text):
        t = rest.split()
        if len(t) < 6:
            raise DriverError(f"unexpected row in {what}: {port} {rest}")
        out[port] = {"type": t[0], "duplex": t[1], "speed": t[2], "neg": t[3], "fc": t[4], "state": t[5]}
    if not out:
        raise DriverError(f"no ports in {what}: firmware not supported?")
    return out


def parse_interfaces_status(text):
    return _port_table(text, "show interfaces status")


def parse_interfaces_configuration(text):
    return _port_table(text, "show interfaces configuration")


def parse_interfaces_description(text):
    return {p: rest for p, rest in _gi_rows(text)}


def parse_switchport(text):
    """show interfaces switchport giN → {"mode": access|trunk|general|…, "pvid", "untagged", "tagged", "dynamic"}.
    Accepts both spellings seen for 1.4: a 1.4.11.5 capture ('Port Mode:', 'Ingress UnTagged VLAN ( NATIVE ):',
    'Port is member in:', last column 'Added by' S/D/G/V…) and the guide's general-mode example ('Port mode:', 'PVID:',
    'Port gi1 is member in:', last column 'Type', maybe empty)."""
    text = clean(text)
    mode = re.search(r"Port Mode:\s*(\w+)", text, re.I)
    pvid = re.search(r"(?:Ingress UnTagged VLAN[^:\n]*|^\s*PVID):\s*(\d+)", text, re.I | re.M)
    if not mode:
        raise DriverError("unexpected 'show interfaces switchport' output (no Port Mode)")
    parts = re.split(r"is member in:", text, maxsplit=1)
    sect = parts[1] if len(parts) > 1 else ""
    sect = re.split(r"Forbidden VLANS|Classification rules", sect, flags=re.I)[0]
    out = {"mode": mode.group(1).lower(), "pvid": int(pvid.group(1)) if pvid else None, "untagged": [], "tagged": [],
           "dynamic": []}
    for vid, rule, kind in re.findall(r"^\s*(\d{1,4})\s+.*?\s(Untagged|Tagged)(?:\s+(\S+))?\s*$", sect, re.M | re.I):
        out[rule.lower()].append(int(vid))
        if kind.lower() not in STATIC_KINDS:
            out["dynamic"].append(int(vid))   # GVRP/guest/voice: not the lab's to change
    for k in ("untagged", "tagged", "dynamic"):
        out[k] = sorted(set(out[k]))
    return out


def parse_vlans(text):
    """show vlan → [{"id", "name", "createdBy"}]. Names are cut by column position (they may hold spaces); the member
    lists are NOT used (long range lists wrap onto extra lines), membership comes from switchport."""
    lines = clean(text).split("\n")
    di = next((i for i, x in enumerate(lines) if re.match(r"^\s*-{2,}(?:\s+-{2,}){2,}\s*$", x)), None)
    if di is None:
        raise DriverError("unexpected 'show vlan' output (no table)")
    spans = [m.start() for m in re.finditer(r"-+", lines[di])]
    out = []
    for line in lines[di + 1:]:
        m = re.match(r"^\s*(\d{1,4})\s", line)
        if not m:
            continue
        name = line[spans[1]:spans[2]].strip() if len(spans) > 2 else (line.split() + [""])[1]
        out.append({"id": int(m.group(1)), "name": name, "createdBy": line.split()[-1]})
    return out


def parse_power_inline(text):
    """show power inline → ({"budget", "used"} W or None, {port: {"admin": auto|never, "status", "priority", "class",
    "device"}}). The unit row carries 'Nominal Power' and 'Consumed Power' as 'N Watts'."""
    text = clean(text)
    unit = {"budget": None, "used": None}
    for line in text.split("\n"):
        w = re.findall(r"(\d+(?:\.\d+)?)\s*Watts", line, re.I)
        if len(w) >= 2:
            unit = {"budget": float(w[0]), "used": float(w[1])}
            break
    ports = {}
    for line in text.split("\n"):
        m = re.match(r"^(gi\d+)\s+(.*)\s(Auto|Never)\s+(.+?)\s+(Critical|High|Low)\s+(\S+)\s*$", line.strip(), re.I)
        if m:
            ports[m.group(1)] = {"admin": m.group(3).lower(), "status": m.group(4).strip().lower(),
                                 "priority": m.group(5).lower(), "class": m.group(6).lower(), "device": m.group(2).strip()}
    return unit, ports


def parse_system(text):
    """show system → name/location/contact/mac/uptime(s)/description/model."""
    text = clean(text)
    kv = {}
    for line in text.split("\n"):
        m = re.match(r"^System ([A-Za-z ]+?)(?:\s*\([^)]*\))?:\s*(.*?)\s*$", line.strip())
        if m:
            kv[m.group(1).lower()] = m.group(2)
    up = None
    m = re.match(r"^(\d+),(\d+):(\d+):(\d+)$", kv.get("up time", ""))
    if m:
        d, h, mi, s = map(int, m.groups())
        up = ((d * 24 + h) * 60 + mi) * 60 + s
    unit = re.search(r"^\s*1\s+(S[A-Z]\d{3}\S*)\s*$", text, re.M)
    desc = kv.get("description", "")
    return {"name": kv.get("name", ""), "location": kv.get("location", ""), "contact": kv.get("contact", ""),
            "mac": kv.get("mac address", "").lower() or None, "uptime": up, "description": desc,
            "model": unit.group(1) if unit else (desc.split() or [""])[0]}


def parse_version(text):
    text = clean(text)
    g = {k: re.search(rf"^\s*{k} version\s+(\S+)", text, re.M | re.I) for k in ("SW", "Boot", "HW")}
    return {k: m.group(1) if m else None for k, m in g.items()}


def parse_inventory(text):
    text = clean(text)
    m = {k: re.search(rf"\b{k}:\s*(\S+)", text) for k in ("PID", "VID", "SN")}
    return {k: v.group(1) if v else None for k, v in m.items()}


def parse_mac_table(text):
    """show mac address-table → [{"mac", "port", "vlan", "type"}] for the physical ports (self/CPU entries left out)."""
    out = []
    for vid, mac, port, kind in re.findall(r"^\s*(\d{1,4})\s+([0-9a-f]{2}(?:[:.-][0-9a-f]{2}){5})\s+(gi\d+)\s+(\S+)",
                                           clean(text), re.M | re.I):
        out.append({"mac": re.sub(r"[.-]", ":", mac.lower()), "port": port, "vlan": int(vid), "type": kind.lower()})
    return out


def model(out):
    """{command: output} of one read → the common model (labswitch/model.py)."""
    conf = parse_interfaces_configuration(out["show interfaces configuration"])
    stat = parse_interfaces_status(out["show interfaces status"])
    desc = parse_interfaces_description(out["show interfaces description"])
    budget, poe = parse_power_inline(out.get("show power inline") or "")
    sysd, ver = parse_system(out["show system"]), parse_version(out["show version"])
    inv = parse_inventory(out.get("show inventory") or "")
    ports = []
    for n in sorted(conf, key=_num):
        c, s = conf[n], stat.get(n) or {}
        sp = parse_switchport(out[f"show interfaces switchport {n}"])
        link = (s.get("state") or "").lower() == "up"
        neg = c["neg"].lower() == "enabled"
        pe = poe.get(n)
        ports.append({
            "id": n, "index": _num(n), "description": desc.get(n, ""), "enabled": c["state"].lower() == "up", "up": link,
            "speed": int(s["speed"]) if link and str(s.get("speed")).isdigit() else 0,
            "duplex": s["duplex"].lower() if link and s.get("duplex") not in (None, "--") else None,
            "speedSetting": "auto" if neg else f"{c['speed']}-{c['duplex'].lower()}",
            "flowControl": c["fc"].lower(), "pvid": sp["pvid"], "untagged": sp["untagged"], "tagged": sp["tagged"],
            "mode": MODES.get(sp["mode"], sp["mode"]),
            "poe": {"setting": "on" if pe["admin"] == "auto" else "off", "status": pe["status"], "watts": None} if pe else None,
            "extra": {"type": c["type"], "swMode": sp["mode"], "dynamicVlans": sp["dynamic"],
                      **({"poeClass": pe["class"], "poePriority": pe["priority"]} if pe else {})},
        })
    vlans = [{"id": v["id"], "name": v["name"], "untagged": [p["id"] for p in ports if v["id"] in p["untagged"]],
              "tagged": [p["id"] for p in ports if v["id"] in p["tagged"]], "extra": {"createdBy": v["createdBy"]}}
             for v in parse_vlans(out["show vlan"])]
    return {
        "device": {"driver": "sg300", "vendor": "Cisco", "model": inv["PID"] or sysd["model"], "serial": inv["SN"],
                   "firmware": ver["SW"], "hardware": ver["HW"] or inv["VID"], "name": sysd["name"],
                   "location": sysd["location"], "contact": sysd["contact"], "mac": sysd["mac"], "uptime": sysd["uptime"],
                   "poeBudgetW": budget["budget"], "poeUsedW": budget["used"],
                   "extra": {"description": sysd["description"], "boot": ver["Boot"]}},
        "ports": ports, "vlans": vlans, "vlanFiltering": True,   # 802.1Q is always on: there is no off switch
        "macs": [{"mac": m["mac"], "port": m["port"], "vlan": m["vlan"]} for m in parse_mac_table(out.get("show mac address-table") or "")],
    }


# --- network management parsers (pure) -----------------------------------------------------------------------------
def _dash_table(text):
    """A table under a '---- ----' rule → [[cell, …]] cut at the rule's column spans (cells may hold spaces)."""
    lines = clean(text).split("\n")
    di = next((i for i, x in enumerate(lines) if re.match(r"^\s*-{2,}(?:\s+-{2,})+\s*$", x)), None)
    if di is None:
        return []
    spans = [(m.start(), m.end()) for m in re.finditer(r"-+", lines[di])]
    rows = []
    for line in lines[di + 1:]:
        if not line.strip():
            break
        cells = []
        for k, (a, _) in enumerate(spans):
            b = spans[k + 1][0] if k + 1 < len(spans) else len(line)
            cells.append(line[a:b].strip())
        rows.append(cells)
    return rows


def parse_lldp_neighbors(text):
    """show lldp neighbors → [{"port", "device_id", "port_id", "name", "caps" ([letters]), "ttl"}]. The letters are
    the legend's: R Router, B Bridge, T Telephone, C DOCSIS, W WLAN AP, P Repeater, S Station, O Other."""
    out = []
    for r in _dash_table(text):
        if len(r) < 5 or not re.match(r"^gi\d+$", r[0]):
            continue
        caps = re.findall(r"[A-Z]", r[4] if len(r) > 5 else "")
        out.append({"port": r[0], "device_id": r[1], "port_id": r[2], "name": r[3], "caps": caps,
                    "ttl": int(r[-1]) if r[-1].isdigit() else None})
    return out


LLDP_LETTER = {"R": "router", "B": "bridge", "T": "phone", "C": "docsis", "W": "wlan-ap", "P": "repeater", "S": "station",
               "O": "other"}


def parse_lldp_detail(text):
    """show lldp neighbors giN → {lower-case key: value} of its 'Key: value' lines (the first of each)."""
    out = {}
    for line in clean(text).split("\n"):
        m = re.match(r"^\s*([A-Za-z][A-Za-z0-9 ./-]*?)\s*:\s*(.*?)\s*$", line)
        if m:
            out.setdefault(m.group(1).lower(), m.group(2))
    return out


def parse_inventory_all(text):
    """show inventory → [{"name", "descr", "PID", "VID", "SN"}] for every entry (unit 1 first, then SFPs)."""
    out, cur = [], None
    for line in clean(text).split("\n"):
        m = re.search(r'NAME:\s*"([^"]*)"\s*,?\s*DESCR:\s*"([^"]*)"', line)
        if m:
            cur = {"name": m.group(1), "descr": m.group(2), "PID": None, "VID": None, "SN": None}
            out.append(cur)
            continue
        if cur is not None:
            for k in ("PID", "VID", "SN"):
                v = re.search(rf"\b{k}:\s*(\S+)", line)
                if v and cur[k] is None:
                    cur[k] = v.group(1).rstrip(",")
    return out


def parse_cpu(text):
    """show cpu utilization → the one-minute load in % (the five-second one when that's all), None when the
    service is off."""
    t = clean(text)
    for k in ("one minute", "five seconds"):
        m = re.search(rf"{k}\s*:\s*(\d+(?:\.\d+)?)\s*%", t, re.I)
        if m:
            return float(m.group(1))
    return None


def parse_temperature(text):
    """show system (or show env) → °C of unit 1 from its 'Temperature (Celsius)' table or a 'Temperature: N' line."""
    t = clean(text)
    m = re.search(r"Temperature\s*\(Celsius\)[^\n]*\n\s*-[-\s]*\n\s*1\s+(\d+(?:\.\d+)?)", t, re.I)
    if not m:
        m = re.search(r"Temperature[^:\n]*:\s*(\d+(?:\.\d+)?)", t, re.I)
    return float(m.group(1)) if m else None


RX_ERRS = ("alignment errors", "fcs errors", "oversize packets", "internal mac rx errors", "symbol errors")
TX_ERRS = ("late collisions", "excessive collisions", "carrier sense errors", "internal mac tx errors", "sqe test errors")


def parse_counters(text):
    """show interfaces counters [giN] → {port: {"rx_bytes", "tx_bytes", "rx_err", "tx_err"}}. The In/Out tables give
    the octets; the 'Name: N' error lines (only in the per-port form) are summed into rx_err/tx_err (None without)."""
    t = clean(text)
    out, which = {}, None
    for line in t.split("\n"):
        s = line.strip()
        if re.match(r"^Port\s+In", s):
            which = "rx_bytes"
        elif re.match(r"^Port\s+Out", s):
            which = "tx_bytes"
        m = re.match(r"^(gi\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*$", s)
        if m and which:
            out.setdefault(m.group(1), {"rx_bytes": None, "tx_bytes": None, "rx_err": None, "tx_err": None})[which] = int(m.group(5))
    errs = {k.lower(): int(v) for k, v in re.findall(r"^\s*([A-Za-z][A-Za-z ]+?)\s*:\s*(\d+)\s*$", t, re.M)}
    if len(out) == 1 and errs:
        p = next(iter(out.values()))
        if any(k in errs for k in RX_ERRS):
            p["rx_err"] = sum(errs.get(k, 0) for k in RX_ERRS)
        if any(k in errs for k in TX_ERRS):
            p["tx_err"] = sum(errs.get(k, 0) for k in TX_ERRS)
    return out


def parse_power_consumption(text):
    """show power inline consumption → {port: watts} (Port, Power Limit (W), Power (W), Voltage (V), Current (mA))."""
    out = {}
    for port, rest in _gi_rows(text):
        nums = re.findall(r"\d+(?:\.\d+)?", rest)
        if len(nums) >= 2:
            out[port] = float(nums[1])
    return out


# --- commands (pure) ---------------------------------------------------------------------------------------------
def vlan_list(ids):
    """[10, 20, 21, 22] → '10,20-22' (the CLI's VLAN list)."""
    ids, out, i = sorted(set(ids)), [], 0
    while i < len(ids):
        j = i
        while j + 1 < len(ids) and ids[j + 1] == ids[j] + 1:
            j += 1
        out.append(str(ids[i]) if i == j else f"{ids[i]}-{ids[j]}")
        i = j + 1
    return ",".join(out)


def _fits(mode, pvid, untagged, tagged):
    if mode == "access":       # one untagged VLAN, which is also the PVID
        return not tagged and untagged == [pvid]
    if mode == "trunk":        # the native VLAN is the PVID and the only untagged one
        return untagged == [pvid]
    return mode == "hybrid"    # general: anything


def vlan_commands(port, pvid, untagged, tagged):
    """The switchport lines that give `port` this PVID and membership. Keeps the port's mode when it can hold the
    result, else takes the simplest that can (access, trunk, general). A mode change starts from VLAN 1 untagged =
    PVID (assumed for all three modes on 1.4: UNTESTED, the read-back catches it if not)."""
    if pvid is None:
        raise ChangeError(f"{port['id']}: the PVID is unknown")
    untagged, tagged = sorted(set(untagged)), sorted(set(tagged))
    cur = port.get("mode")
    cp, cu, ct = port.get("pvid"), sorted(port.get("untagged") or []), sorted(port.get("tagged") or [])
    if (set(cu) | set(ct)) & set((port.get("extra") or {}).get("dynamicVlans") or []):
        raise ChangeError(f"{port['id']} has dynamic (GVRP/guest/voice) VLAN membership: change it on the switch")
    mode = cur if cur in SG_MODE and _fits(cur, pvid, untagged, tagged) else \
        next(m for m in ("access", "trunk", "hybrid") if _fits(m, pvid, untagged, tagged))
    lines = []
    if mode != cur:
        lines.append(f"switchport mode {SG_MODE[mode]}")
        cp, cu, ct = 1, [1], []
    if mode == "access":
        if pvid != cp:
            lines.append(f"switchport access vlan {pvid}")
    elif mode == "trunk":
        rm, add = sorted(set(ct) - set(tagged)), sorted(set(tagged) - set(ct))
        if rm:                 # first, so a VLAN that becomes the native one isn't tagged at the same time
            lines.append(f"switchport trunk allowed vlan remove {vlan_list(rm)}")
        if pvid != cp:
            lines.append(f"switchport trunk native vlan {pvid}")
        if add:
            lines.append(f"switchport trunk allowed vlan add {vlan_list(add)}")
    else:
        have = {**{v: "untagged" for v in cu}, **{v: "tagged" for v in ct}}
        want = {**{v: "untagged" for v in untagged}, **{v: "tagged" for v in tagged}}
        rm = sorted(v for v in have if want.get(v) != have[v])   # gone, or switching tagged ↔ untagged
        if rm:
            lines.append(f"switchport general allowed vlan remove {vlan_list(rm)}")
        for rule in ("untagged", "tagged"):
            add = sorted(v for v, r in want.items() if r == rule and have.get(v) != r)
            if add:
                lines.append(f"switchport general allowed vlan add {vlan_list(add)} {rule}")
        if pvid != cp:
            lines.append(f"switchport general pvid {pvid}")
    return lines


def _speed_lines(v):
    if v == "auto":
        return ["negotiation"]
    sp, _, dx = str(v).partition("-")
    if sp not in ("10", "100") or dx not in ("half", "full"):
        raise ChangeError(f"speed {v!r} can't be forced on this switch (1000 needs autonegotiation)")
    return [f"speed {sp}", f"duplex {dx}", "no negotiation"]   # speed/duplex first: never a forced 1000 in between


def commands_for(steps, state):
    """The config-mode lines that make every step's `after` true, grouped per port in request order ([] when nothing
    to do). poe-cycle steps are not here: see poe_cycle_commands. Raises ChangeError for what the CLI can't express."""
    by = {}
    for s in steps:
        if s["op"] != "poe-cycle":
            by.setdefault(s["target"], []).append(s)
    body = []
    for target, ss in by.items():
        if ss[0]["op"] == "system":
            for s in ss:
                if s["field"] != "name":
                    raise ChangeError(f"this driver can't change system {s['field']}")
                body.append(f"hostname {s['after']}")
            continue
        port = port_by_id(state, target)
        if port is None:
            raise ChangeError(f"no port {target!r} on this switch")
        lines, vl = [], {}
        for s in ss:
            f, v = s["field"], s["after"]
            if f == "enabled":
                lines.append("no shutdown" if v else "shutdown")
            elif f == "description":
                lines.append(f'description "{v}"' if v else "no description")
            elif f == "speed":
                lines += _speed_lines(v)
            elif f == "poe":
                if v not in ("on", "off"):
                    raise ChangeError(f"poe {v!r} is not a setting of this switch")
                lines.append("power inline auto" if v == "on" else "power inline never")
            elif f in VLAN_FIELDS:
                vl[f] = v
            else:
                raise ChangeError(f"this driver can't change {f}")
        if vl:
            lines += vlan_commands(port, vl.get("pvid", port.get("pvid")), vl.get("untagged", port.get("untagged") or []),
                                   vl.get("tagged", port.get("tagged") or []))
        if lines:
            body += [f"interface {target}", *lines, "exit"]
    return ["configure", *body, "end"] if body else []


def poe_cycle_commands(port):
    """→ (off, on): two sessions with POE_OFF_S seconds between, so the powered device really loses power."""
    return (["configure", f"interface {port}", "power inline never", "end"],
            ["configure", f"interface {port}", "power inline auto", "end"])


# --- the driver -------------------------------------------------------------------------------------------------
class SG300(Driver):
    name, vendor = "sg300", "Cisco"
    detect = {"sys_object_id": ["1.3.6.1.4.1.9.6.1.83"],      # Cisco Small Business Sx300 (SG300-10PP: .83.10.6)
              "sys_descr": [r"^S[GF]300-\d+\w*\b"],
              "lldp_sys_desc": [r"^S[GF]300-\d+\w*\b.*Managed Switch"],
              "http": [r"<title>[^<]*\b(?:SG300|Small Business|Switch)\b[^<]*</title>", r"/csb[0-9a-f]+/", r"config/log_off_page\.htm"],
              "ssh_banner": [r"^SSH-(?:2\.0|1\.99)-(?:OpenSSH_[\d.]+|Cisco-[\d.]+)"],
              "verified": []}

    def __init__(self, host="", user="", identity="", known_hosts="", port=22, cli=None, sleep=time.sleep):
        self.cli = cli or SSHCli(host, user, identity, known_hosts, port)
        self.sleep = sleep
        self._names = []      # the gi ports seen last read: their switchport commands go in the same session

    def caps(self):
        return caps(port={"enabled": True, "description": DESC_MAX, "speed": list(SG_SPEEDS), "poe": ["on", "off"],
                          "pvid": True, "vlans": True},
                    poeCycle=True, system=["name"], rollback="connector", save="explicit")

    def _show(self, cmds, soft=()):
        out = split_transcript(self.cli.run(list(cmds)), cmds)
        for c in cmds:
            errs = cli_errors(out[c])
            if errs:
                if c not in OPTIONAL and c not in soft:
                    raise DriverError(f"{c!r} failed on the switch: {errs[0][:200]}")
                out[c] = ""
        return out

    def _config(self, lines):
        out = self.cli.run(lines)
        errs = cli_errors(out)
        if errs:
            raise DriverError("the switch refused: " + "; ".join(e[:160] for e in errs[:3]))
        if lines and not re.search(r"#\s*%s\s*$" % re.escape(lines[-1]), clean(out), re.M):
            raise DriverError("the CLI session ended before every command ran")
        return out

    def read(self):
        sw = [f"show interfaces switchport {n}" for n in self._names]
        out = self._show([*READ_CMDS, *sw])
        names = sorted(parse_interfaces_configuration(out["show interfaces configuration"]), key=_num)
        new = [n for n in names if n not in self._names]
        if new:     # first read (or another port count): a second session for the ports' switchport details
            out.update(self._show([f"show interfaces switchport {n}" for n in new]))
        self._names = names
        return model(out)

    def check(self, steps, state):
        have = {v["id"] for v in state.get("vlans") or []}
        for s in steps:
            f, v = s["field"], s["after"]
            if f == "description" and v and any(c in DESC_BAD or not 32 <= ord(c) < 127 for c in v):
                raise ChangeError('description: plain ASCII without " ? or \\ on this switch')
            if s["op"] == "system" and f == "name" and not HOST_OK.match(v or ""):
                raise ChangeError("system name: letters, digits and '-', starting with a letter, at most 58 characters")
            if s["op"] == "port" and f in VLAN_FIELDS:
                missing = sorted(set([v] if f == "pvid" else v) - have)
                if missing:
                    raise ChangeError(f"VLAN {vlan_list(missing)} is not created on this switch: create it there first")
        commands_for(steps, state)   # what the CLI can't express fails at preview, not halfway through an apply

    def apply(self, steps, state):
        try:
            lines = commands_for(steps, state)
        except ChangeError as e:
            raise DriverError(str(e)) from None
        if lines:
            self._config(lines)
        for s in steps:
            if s["op"] == "poe-cycle":
                off, on = poe_cycle_commands(s["target"])
                self._config(off)
                self.sleep(POE_OFF_S)
                try:
                    self._config(on)
                except DriverError as e:
                    raise DriverError(f"{e} (PoE on {s['target']} is still OFF)") from None

    def save(self):
        """copy running-config startup-config, answering its Y/N question. Changes are only in the running config until
        then, so a reboot is one more way back. Phase 2: the engine calls driver.save() when caps save == "explicit"
        and a change becomes final (status "confirmed", or "applied" without a rollback timer), never while a change
        is pending, so startup-config only ever holds kept changes."""
        out = clean(self.cli.run(["copy running-config startup-config", "Y"]))
        if not re.search(r"copy succeeded|completed successfully", out, re.I):
            errs = cli_errors(out)
            raise DriverError("saving the configuration failed" + (f": {errs[0][:160]}" if errs else ""))

    def export_config(self):
        """show running-config as text (netmgmt config backups), with password hashes, SNMP communities and keys
        redacted (labswitch.configs.redact_cli)."""
        from .. import configs
        return configs.redact_cli(self._show(["show running-config"])["show running-config"])

    def firmware(self):
        v = parse_version(self._show(["show version"])["show version"])
        return {"current": v["SW"], "boot": v["Boot"], "hardware": v["HW"]}

    # --- network management reads (show commands only) -----------------------------------------------------------
    def inventory(self):
        out = self._show(["show version", "show system", "show inventory", "show power inline"])
        ver, sysd = parse_version(out["show version"]), parse_system(out["show system"])
        ents = parse_inventory_all(out["show inventory"])
        unit = ents[0] if ents else {}
        budget, _ = parse_power_inline(out["show power inline"])
        modules = [{"slot": e["name"], "kind": "sfp" if re.search(r"sfp|gbic|1000base|mgb|glc", f"{e['descr']} {e['PID']}", re.I)
                    else "module", "vendor": None, "model": e["PID"] or e["descr"] or None, "serial": e["SN"]}
                   for e in ents[1:]]
        has_poe = budget["budget"] is not None or budget["used"] is not None
        return inventory_shape(vendor="Cisco", model=unit.get("PID") or sysd["model"] or None, serial=unit.get("SN"),
                               firmware=ver["SW"], hw_rev=ver["HW"] or unit.get("VID"), uptime_s=sysd["uptime"],
                               poe={"budget_w": budget["budget"], "used_w": budget["used"]} if has_poe else None,
                               modules=modules)

    def neighbors(self):
        rows = parse_lldp_neighbors(self._show(["show lldp neighbors"], soft={"show lldp neighbors"})["show lldp neighbors"])
        ports = sorted({r["port"] for r in rows}, key=_num)
        cmds = [f"show lldp neighbors {p}" for p in ports]
        detail = self._show(cmds, soft=set(cmds)) if cmds else {}
        out = []
        for r in rows:
            d = parse_lldp_detail(detail.get(f"show lldp neighbors {r['port']}") or "")
            caps = d.get("capabilities") or [LLDP_LETTER.get(c, "other") for c in r["caps"]]
            mgmt = d.get("management address") or ""
            out.append(neighbor_shape(local_port=r["port"], chassis_id=d.get("device id") or r["device_id"] or None,
                                      port_id=d.get("port id") or r["port_id"] or None, port_desc=d.get("port description") or None,
                                      sys_name=d.get("system name") or r["name"] or None,
                                      sys_desc=d.get("system description") or None,
                                      mgmt_addr=(mgmt.split()[0] if mgmt.split() else None), caps=caps, proto="lldp"))
        return out

    def macs(self):
        out = []
        for m in parse_mac_table(self._show(["show mac address-table"])["show mac address-table"]):
            if m["type"] in ("self", "management"):
                continue
            out.append({"mac": norm_mac(m["mac"]), "vlan": m["vlan"], "port": m["port"], "dynamic": m["type"] == "dynamic"})
        return out

    def metrics(self):
        base = ["show interfaces status", "show system", "show cpu utilization", "show power inline consumption"]
        soft = {"show cpu utilization", "show power inline consumption"}
        cnt = [f"show interfaces counters {n}" for n in self._names]
        out = self._show([*base, *cnt], soft=soft | set(cnt))
        stat = parse_interfaces_status(out["show interfaces status"])
        names = sorted(stat, key=_num)
        if names != self._names:    # first call (or another port count): the counters in a second session
            cnt = [f"show interfaces counters {n}" for n in names]
            out.update(self._show(cnt, soft=set(cnt)))
            self._names = names
        poe = parse_power_consumption(out["show power inline consumption"])
        sysd = parse_system(out["show system"])
        ports = []
        for n in names:
            s = stat[n]
            c = parse_counters(out.get(f"show interfaces counters {n}") or "").get(n) or {}
            up = (s.get("state") or "").lower() == "up"
            ports.append(shaped(PORT_METRIC_KEYS, port=n, up=up, speed_mbps=int(s["speed"]) if up and s["speed"].isdigit() else 0,
                                poe_w=poe.get(n) if poe else None, **{k: c.get(k) for k in ("rx_bytes", "tx_bytes", "rx_err", "tx_err")}))
        return {"ports": ports, "device": shaped(DEVICE_METRIC_KEYS, cpu_pct=parse_cpu(out["show cpu utilization"]),
                                                 temp_c=parse_temperature(out["show system"]), uptime_s=sysd["uptime"])}

    def probe(self):
        try:
            v = parse_version(self._show(["show version"])["show version"])
        except DriverError as e:
            return probe_fail(e, vendor="Cisco")
        if not v["SW"]:
            return probe_fail("the CLI answers, but 'show version' is not an Sx300's", vendor="Cisco")
        return probe_ok(f"ssh + CLI ok: SW {v['SW']}, HW {v['HW'] or '?'}", vendor="Cisco", firmware=v["SW"])

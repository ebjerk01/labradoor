#!/usr/bin/env python3
"""lab-status: the agent VM's read-only status page for the Labradoor module `agent` (modules/agent).

One route, GET /api/status, answered only to the Labradoor gateway: the request must carry a valid X-Lab-Auth header
(sdk/python/labauth.py, signed with the module key `lab-admin keygen agent` made) and, when the installer recorded the
gateway's address, come from it. The answer holds the setup choices and what runs: no token, no key, no path to one.
Nothing here changes anything on the VM. Stdlib only.

    status.py [--port 8377] [--bind 0.0.0.0]        (run by the user service lab-status)
    status.py --print                                the JSON it would answer, for a look
"""
import json
import os
import socket
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
for p in (os.path.join(HERE, "..", "..", "..", "..", "sdk", "python"), HERE):
    if os.path.isfile(os.path.join(p, "labauth.py")):
        sys.path.insert(0, p)
        break
import labauth  # noqa: E402

MODULE = "agent"
CONF_DIR = os.path.join(os.path.expanduser("~"), ".config", "labagent")
DEFAULTS = {"AI": "both", "PRIMARY": "claude", "AUTH": "subscription", "PERMS": "guarded",
            "SAFEGUARDS": "destructive,exposure,secrets", "PVE_ACCESS": "pool", "FEATURES": "", "APP_NAME": "homelab",
            "AGENT_VMID": ""}
_cache = {}


def read_conf(path=None):
    """agent.conf is KEY=value lines written by the installer (no secrets). Unknown keys are ignored."""
    conf = dict(DEFAULTS)
    try:
        with open(path or os.path.join(CONF_DIR, "agent.conf"), encoding="utf-8") as f:
            for line in f:
                k, sep, v = line.strip().partition("=")
                if sep and k in conf:
                    conf[k] = v.strip().strip('"')
    except OSError:
        pass
    return conf


def cached(key, ttl, fn):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    try:
        val = fn()
    except Exception:
        val = None
    _cache[key] = (time.time(), val)
    return val


def run(cmd, timeout=8):
    env = dict(os.environ, PATH=os.path.join(os.path.expanduser("~"), ".local", "bin") + ":" + os.environ.get("PATH", ""),
               DISABLE_AUTOUPDATER="1")
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
    return out.stdout.strip() if out.returncode == 0 else None


def cli_version(name):
    out = cached("v:" + name, 600, lambda: run([name, "--version"]))
    if not out:
        return None
    words = out.split()
    return (words[0] if name == "claude" else words[-1])[:40]


def unit_active(unit):
    return cached("u:" + unit, 20, lambda: run(["systemctl", "--user", "is-active", unit]) == "active") is True


def uptime():
    try:
        with open("/proc/uptime", encoding="ascii") as f:
            return int(float(f.read().split()[0]))
    except (OSError, ValueError):
        return None


def split(value):
    return [x for x in (value or "").split(",") if x]


def status(conf=None):
    c = conf or read_conf()
    ais = ["claude", "codex"] if c["AI"] == "both" else [c["AI"]]
    feats = split(c["FEATURES"])
    app_on = "app" in feats and "claude" in ais and c["AUTH"] == "subscription"
    return {
        "ok": True,
        "host": socket.gethostname(),
        "vmid": int(c["AGENT_VMID"]) if c["AGENT_VMID"].isdigit() else None,
        "uptime": uptime(),
        "ai": [{"id": a, "version": cli_version(a), "primary": a == (c["PRIMARY"] if c["AI"] == "both" else c["AI"])} for a in ais],
        "auth": c["AUTH"],
        "mode": c["PERMS"],
        "safeguards": [] if c["PERMS"] == "full" else split(c["SAFEGUARDS"]),
        "proxmox": c["PVE_ACCESS"],
        "extras": feats,
        "app": {"enabled": app_on, "running": unit_active("lab-app.service") if app_on else False, "name": c["APP_NAME"]},
        "at": int(time.time()),
    }


def load_key():
    try:
        return labauth.load_key(os.path.join(CONF_DIR, "labradoor.key"))
    except (OSError, ValueError):
        return None


def allowed_from():
    try:
        with open(os.path.join(CONF_DIR, "labradoor.from"), encoding="ascii") as f:
            return set(f.read().split())
    except OSError:
        return set()


class Handler(BaseHTTPRequestHandler):
    server_version = "lab-status"

    def log_message(self, *args):  # journald gets refusals only (below)
        pass

    def answer(self, code, body):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def refuse(self, code, why):
        print(f"refused {self.client_address[0]} {self.command} {self.path[:80]}: {why}", flush=True)
        self.answer(code, {"error": why})

    def do_GET(self):
        peers = allowed_from()
        if peers and self.client_address[0] not in peers:
            return self.refuse(403, "not the Labradoor gateway's address")
        claims = labauth.verify(self.headers.get(labauth.HEADER), load_key(), MODULE)
        if not claims:
            return self.refuse(401, "missing or invalid X-Lab-Auth")
        if not labauth.at_least(claims, "admin"):
            return self.refuse(403, "owner and admins only")
        if self.path.split("?")[0] != "/api/status":
            return self.refuse(404, "not found")
        self.answer(200, status())

    def do_POST(self):
        self.refuse(405, "read-only")

    do_PUT = do_PATCH = do_DELETE = do_POST


def main(argv):
    if "--print" in argv:
        print(json.dumps(status(), indent=1))
        return 0
    port = int(argv[argv.index("--port") + 1]) if "--port" in argv else 8377
    bind = argv[argv.index("--bind") + 1] if "--bind" in argv else "0.0.0.0"
    if load_key() is None:
        print("no module key in ~/.config/labagent/labradoor.key: run the installer (it links Labradoor)", flush=True)
        return 1
    ThreadingHTTPServer((bind, port), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

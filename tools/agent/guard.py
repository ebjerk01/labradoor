#!/usr/bin/env python3
"""Claude Code PreToolUse hook: the agent's three safeguards, enforced outside the model.

Asks the owner first (permissionDecision "ask") for:
  1. destructive operations on existing VMs or data
  2. exposing services publicly
  3. reading or printing credentials
Everything else passes untouched (the hook prints nothing). A command wrapped in ssh/sudo/bash -c is checked as a
whole string, so `ssh host 'rm -rf /srv'` is caught too. This is a pattern list, not a sandbox: the hard limits are
the Proxmox token's rights and the credentials the agent does not have (docs/agent.md).

  python3 guard.py < hook-input.json      (how Claude Code calls it)
  python3 guard.py --selftest             (runs the cases at the bottom)
"""
import json
import os
import re
import shlex
import sys

# Which safeguards ask, chosen in the setup: ~/lab/.claude/guard.json {"safeguards": ["destructive", "exposure",
# "secrets"]}. Missing or unreadable file: all three (never fail open because of a config problem).
ALL = ("destructive", "exposure", "secrets")


def enabled_safeguards():
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "guard.json")) as f:
            got = json.load(f).get("safeguards")
        if isinstance(got, list):
            return set(g for g in got if g in ALL)
    except Exception:
        pass
    return set(ALL)


ON = set(ALL)

SAFE_RM_PREFIXES = ("/tmp/", "/var/tmp/", "./tmp/", "tmp/")

# (reason, regex) checked against the full command text, case-insensitive
DESTRUCTIVE = [
    ("deletes a Proxmox guest or snapshot", r"\b(qm|pct)\s+(destroy|delsnapshot|rollback)\b"),
    ("Proxmox API delete or rollback", r"\bpve\s+delete\b|/snapshot/[^ ]+/rollback\b"),
    ("formats or wipes a disk", r"\b(mkfs(\.\w+)?|wipefs|sgdisk\s+(-Z|--zap)|blkdiscard)\b"),
    ("writes raw to a device", r"\bdd\b[^|;&]*\bof=/dev/"),
    ("repartitions a disk", r"\b(fdisk|parted|sfdisk)\b(?!.*\s-l\b)"),
    ("removes LVM/ZFS storage", r"\b(lvremove|vgremove|pvremove|zfs\s+destroy|zpool\s+(destroy|labelclear))\b"),
    # shred of a file is no worse than rm of it (allowed, and how the agent wipes temp copies of keys); a disk is not
    ("shreds a disk", r"\bshred\b[^|;&]*\s/dev/"),
    ("deletes Docker data", r"\bdocker\s+(volume\s+(rm|prune)|system\s+prune|rm\s+(-\w*v|--volumes))"
                           r"|\bdocker(-|\s+)compose\b[^|;&]*\bdown\b[^|;&]*(\s-v\b|--volumes)"),
    ("drops a database or table", r"\b(drop\s+(database|schema|table)|truncate\s+table)\b"),
    ("wipes a database volume or data dir", r"\b(dropdb|mysqladmin\s+drop)\b"),
]
EXPOSURE = [
    ("opens a public tunnel", r"\b(cloudflared|ngrok|frpc|localtunnel|lt\s+--port|bore\s+local|zrok)\b"),
    ("Tailscale funnel/serve", r"\btailscale\s+(funnel|serve)\b"),
    ("reverse SSH tunnel", r"\bssh\b[^|;&]*\s-[a-zA-Z]*R\b"),
    ("UPnP port forward", r"\bupnpc\b"),
]
SECRET_PATHS = [r"\.config/labagent/token", r"\.config/labagent/[\w.-]*\.key\b",r"\.codex/auth\.json", r"\.claude/\.credentials\.json",
                r"\.ssh/(id_|labagent_)[\w-]+(?!\.pub)(?![\w-])", r"/etc/pve/priv/", r"\.secrets/"]
# using a secret file without printing it (pve helper, ssh -i) is fine; anything else that names one asks
SECRET_OK_USES = [r"^\s*pve\s", r"\bssh\b[^|;&]*-i\s+\S*\.ssh/", r"\bscp\b[^|;&]*-i\s+\S*\.ssh/", r"\bssh-keygen\b"]


def rm_outside_tmp(cmd):
    """recursive rm whose targets are not all under a temp dir (also inside quoted ssh/bash -c strings)"""
    return _rm_scan(cmd) or _rm_scan(re.sub(r"['\"]", " ", cmd))


def _rm_scan(cmd):
    for part in re.split(r"[;&|]+|\$\(|`", cmd):
        try:
            words = shlex.split(part)
        except ValueError:
            words = part.split()
        for i, w in enumerate(words):
            if w.split("/")[-1] != "rm":
                continue
            args = words[i + 1:]
            flags = "".join(a.lstrip("-") for a in args if a.startswith("-") and not a.startswith("--")) \
                + " ".join(a for a in args if a.startswith("--"))
            if "r" not in flags.lower() and "recursive" not in flags:
                continue
            targets = [a for a in args if not a.startswith("-")]
            if not targets or not all(t.startswith(SAFE_RM_PREFIXES) for t in targets):
                return True
    return False


def check_command(cmd):
    if "destructive" in ON:
        for reason, rx in DESTRUCTIVE:
            if re.search(rx, cmd, re.I):
                return "safeguard 1 (" + reason + ")"
        if rm_outside_tmp(cmd):
            return "safeguard 1 (recursive delete outside /tmp)"
    if "exposure" in ON:
        for reason, rx in EXPOSURE:
            if re.search(rx, cmd, re.I):
                return "safeguard 2 (" + reason + ")"
    for rx in (SECRET_PATHS if "secrets" in ON else ()):
        if re.search(rx, cmd) and not any(re.search(ok, cmd) for ok in SECRET_OK_USES):
            return "safeguard 3 (touches a credential file)"
    return None


def check_tool(name, inp):
    if name == "Bash":
        return check_command(inp.get("command", ""))
    if name in ("Read", "Edit", "Write", "MultiEdit", "NotebookEdit"):
        path = inp.get("file_path", "") or inp.get("notebook_path", "")
        if "secrets" in ON and any(re.search(rx, path) for rx in SECRET_PATHS):
            return "safeguard 3 (credential file)"
    return None


def main():
    global ON
    ON = enabled_safeguards()
    try:
        data = json.load(sys.stdin)
    except Exception:
        return 0  # not our business to break the tool call on bad input
    reason = check_tool(data.get("tool_name", ""), data.get("tool_input") or {})
    if reason:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "ask",
            "permissionDecisionReason": "Owner approval needed: " + reason}}))
    return 0


CASES = [  # (tool, input, should ask?)
    ("Bash", "qm destroy 101", True), ("Bash", "pct rollback 167 before", True),
    ("Bash", "pve delete /nodes/pve/qemu/301", True), ("Read", "/home/agent/.config/labagent/anthropic.key", True), ("Bash", "pve get /cluster/resources type=vm", False),
    ("Bash", "ssh agent@10.0.0.5 'sudo rm -rf /srv/n8n'", True), ("Bash", "rm -rf /tmp/build", False),
    ("Bash", "rm -r ./data", True), ("Bash", "rm file.txt", False), ("Bash", "rm -rf /var/tmp/x /tmp/y", False),
    ("Bash", "sudo mkfs.ext4 /dev/sdb1", True), ("Bash", "dd if=img of=/dev/sda bs=4M", True),
    ("Bash", "dd if=/dev/zero of=./file bs=1M count=1", False), ("Bash", "sudo fdisk -l", False),
    ("Bash", "docker compose down -v", True), ("Bash", "docker compose down", False),
    ("Bash", "docker volume prune -f", True), ("Bash", "docker compose up -d", False),
    ("Bash", "psql -c 'DROP DATABASE n8n'", True), ("Bash", "cloudflared tunnel --url http://localhost:5678", True),
    ("Bash", "sudo tailscale funnel 443", True), ("Bash", "ssh -R 80:localhost:5678 serveo.net", True),
    ("Bash", "ssh -i ~/.ssh/labagent_ed25519 agent@10.0.0.5 uptime", False),
    ("Bash", "cat ~/.config/labagent/token", True), ("Bash", "pve get /version", False),
    ("Bash", "cat ~/.ssh/labagent_ed25519.pub", False), ("Bash", "base64 ~/.codex/auth.json", True),
    ("Bash", "apt-get install -y docker.io", False), ("Bash", "curl -fsSL https://get.docker.com | sh", False),
    ("Read", "/home/agent/.config/labagent/token", True), ("Read", "/home/agent/lab/CLAUDE.md", False),
    ("Bash", "systemctl restart nginx", False), ("Bash", "shred -u je.json je.bak.json", False),
    ("Bash", "shred -n 3 /dev/sdb", True), ("Bash", "ssh root@10.0.0.5 'shred -vz /dev/sda'", True), ("Bash", "zfs destroy rpool/data/vm-101-disk-0", True),
]


def selftest():
    global ON
    bad = 0
    ON = {"exposure", "secrets"}  # a switched-off safeguard really stops asking
    if check_tool("Bash", {"command": "qm destroy 101"}) or not check_tool("Bash", {"command": "ngrok http 80"}):
        bad += 1
        print("FAIL safeguard selection")
    ON = set(ALL)
    for tool, value, want in CASES:
        inp = {"command": value} if tool == "Bash" else {"file_path": value}
        got = check_tool(tool, inp) is not None
        if got != want:
            bad += 1
            print("FAIL %s %r: asks=%s, expected %s" % (tool, value, got, want))
    print("guard selftest: %d cases, %d failed" % (len(CASES), bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(selftest() if "--selftest" in sys.argv else main())

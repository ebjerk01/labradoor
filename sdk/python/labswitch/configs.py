"""Configuration management (netmgmt phase 3): config snapshots as text, secret redaction, diffs, drift, and the
private Forgejo repository that keeps their history (docs/netmgmt.md, "Config backups").

Everything here is READ-ONLY towards the switches: a driver's export_config() reads (RouterOS REST GETs, the HP's
web pages + its config file download), this module only turns the answers into text and stores that text in git.

    render(title, sections)        [(menu, [row dict])] → an export-like text (one line per row, keys sorted)
    redact(text, secrets)          known secret values → <redacted>, plus `key=value` pairs whose key names a secret
    redact_row(row)                the same for one row dict (before it is rendered)
    diff(a, b, a_name, b_name)     unified diff text
    Store(url, repo, token)        the Forgejo contents API: get / put / history / file at a commit / known-good marks

The store needs only a token of a user that can write that one repository (best a dedicated Forgejo user that is a
collaborator on that repository only): each changed config is one commit.
"""
import base64
import difflib
import hashlib
import json
import re
import urllib.error
import urllib.parse
import urllib.request

REDACTED = "<redacted>"
# a key that names a secret: its value never reaches the repository
SECRET_KEY = re.compile(r"(?:^|[-_.])(?:passwords?|passwd|passphrase|secrets?|private-key|privkey|pre-shared-key|preshared"
                        r"|psk|key|token|community|auth-key|authentication-password|encryption-password|wpa2?-pre-shared-key)"
                        r"(?:$|[-_.])", re.I)
# keys that are a key's NAME, not its value (kept)
NOT_SECRET = re.compile(r"^(?:name|key-type|key-size|auth-method|authentication-protocol|encryption-protocol|"
                        r"security|ssh-key-type|default-name)$", re.I)


def secret_key(k):
    return bool(SECRET_KEY.search(str(k))) and not NOT_SECRET.match(str(k))


def redact_row(row, keep_public=True):
    """A row dict with the values of secret-named keys replaced (an SNMP community "public" stays visible: that it IS
    public is the finding)."""
    out = {}
    for k, v in row.items():
        if secret_key(k) and v not in (None, "", "false", "true"):
            out[k] = v if keep_public and str(v) == "public" else REDACTED
        else:
            out[k] = v
    return out


def redact(text, secrets=()):
    """Every known secret value (a device's password, community; 3+ characters) → <redacted>, then `key=value` /
    `key: value` pairs whose key names a secret."""
    text = str(text)
    for s in sorted({str(s) for s in secrets if s and len(str(s)) >= 3}, key=len, reverse=True):
        if s == "public":
            continue
        text = text.replace(s, REDACTED)

    def pair(m):
        k = m.group(1)
        return m.group(0) if not secret_key(k) or m.group(3) in (REDACTED, '"' + REDACTED + '"', "public") \
            else f"{k}{m.group(2)}{REDACTED}"
    return re.sub(r"(?m)\b([A-Za-z][\w.-]*)(\s*[=:]\s*)(\"[^\"\n]*\"|[^\s\"]+)", pair, text)


# IOS-like CLI configs (SG300 `show running-config`): the word after these is a secret
_CLI_SECRET = re.compile(r"(?im)\b(password(?:\s+(?:encrypted|\d))?|secret(?:\s+(?:encrypted|\d))?|community|key-string(?:\s+row)?|"
                         r"key(?:\s+encrypted)?|snmp-server\s+user\s+\S+\s+\S+\s+\S+\s+auth\s+\S+)(\s+)(\"[^\"\n]*\"|\S+)")


def redact_cli(text):
    """`username x password encrypted 0a1b…`, `snmp-server community s3cret ro`, `key-string row AAAA…` → <redacted>;
    the lines of a multi-line key-string block too."""
    out, in_key = [], False
    for line in str(text).split("\n"):
        if in_key:
            if not line.strip() or line.strip() in ("exit", "quit"):
                in_key = False
                out.append(line)
            else:
                out.append(re.sub(r"\S.*", REDACTED, line))
            continue
        if re.match(r"^\s*key-string\s*$", line):
            in_key = True
            out.append(line)
            continue
        out.append(_CLI_SECRET.sub(lambda m: m.group(1) + m.group(2) + REDACTED, line))
    return "\n".join(out)


def _val(v):
    s = "" if v is None else str(v)
    return f'"{s}"' if (not s or re.search(r"[\s\"=#]", s)) else s


def render(title, sections, notes=()):
    """[(menu, rows)] → text: `# title`, notes, then per menu `/menu` and one line per row (`key=value …`, sorted).
    A row may be a dict or a ready line (str). Empty menus are written as `/menu` with `# (none)`."""
    out = [f"# {title}"] + [f"# {n}" for n in notes]
    for menu, rows in sections:
        out.append("")
        out.append(menu)
        if not rows:
            out.append("# (none)")
        for r in rows:
            out.append(r if isinstance(r, str) else " ".join(f"{k}={_val(v)}" for k, v in sorted(r.items())))
    return "\n".join(out).rstrip() + "\n"


def diff(a, b, a_name="before", b_name="after", context=3):
    return "".join(difflib.unified_diff((a or "").splitlines(True), (b or "").splitlines(True), a_name, b_name, n=context))


def diff_stat(d):
    """(+lines, -lines) of a unified diff."""
    plus = sum(1 for ln in d.splitlines() if ln.startswith("+") and not ln.startswith("+++"))
    minus = sum(1 for ln in d.splitlines() if ln.startswith("-") and not ln.startswith("---"))
    return plus, minus


def git_blob_sha(text):
    """The git blob id of `text` (what the Forgejo contents API calls `sha`)."""
    data = text.encode()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


class StoreError(Exception):
    pass


KNOWN_GOOD = "known-good.json"
SHA = re.compile(r"^[0-9a-f]{7,64}$")


class Store:
    """A Forgejo repository through its REST API (contents, commits, raw). `opener(method, url, body, headers)` →
    (status, bytes) replaces the network in tests."""

    def __init__(self, url, repo, token, branch="main", timeout=20, opener=None):
        self.url, self.repo, self.token, self.branch = url.rstrip("/"), repo.strip("/"), token, branch
        self.timeout, self.opener = timeout, opener
        if not re.match(r"^[\w.-]+/[\w.-]+$", self.repo):
            raise StoreError("repository: owner/name")

    def _req(self, method, path, body=None, query=None, raw=False):
        url = f"{self.url}/api/v1/repos/{self.repo}{path}" + ("?" + urllib.parse.urlencode(query) if query else "")
        headers = {"Authorization": f"token {self.token}", "Accept": "application/json", "User-Agent": "labradoor-netmgmt"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if self.opener:
            code, out = self.opener(method, url, body, headers)
        else:
            r = urllib.request.Request(url, data=data, method=method, headers=headers)
            try:
                with urllib.request.urlopen(r, timeout=self.timeout) as resp:
                    code, out = resp.status, resp.read(8 << 20)
            except urllib.error.HTTPError as e:
                code, out = e.code, e.read(64 << 10)
            except (OSError, ValueError) as e:
                raise StoreError(f"Forgejo unreachable ({e.__class__.__name__})") from None
        if code == 404:
            return None
        if code >= 400:
            msg = ""
            try:
                msg = (json.loads(out or b"{}") or {}).get("message") or ""
            except ValueError:
                pass
            raise StoreError(f"Forgejo answered {code}" + (f": {str(msg)[:200]}" if msg else ""))
        if raw:
            return out.decode("utf-8", "replace") if isinstance(out, bytes) else str(out)
        return json.loads(out or b"null") if out else None

    @staticmethod
    def path_of(device_id):
        if not re.match(r"^[A-Za-z0-9_.-]{1,64}$", device_id or ""):
            raise StoreError("bad device id")
        return f"devices/{device_id}.txt"

    def check(self):
        """The repository exists and the token can write it → {private, push} (StoreError otherwise)."""
        r = self._req("GET", "")
        if r is None:
            raise StoreError(f"no repository {self.repo} (or the token can't see it)")
        perm = r.get("permissions") or {}
        return {"private": bool(r.get("private")), "push": bool(perm.get("push")), "empty": bool(r.get("empty"))}

    def get(self, path, ref=None):
        """→ (text, blob sha) or (None, None)."""
        r = self._req("GET", "/contents/" + urllib.parse.quote(path), query={"ref": ref or self.branch})
        if not r or not isinstance(r, dict) or r.get("type") != "file":
            return None, None
        return base64.b64decode(r.get("content") or "").decode("utf-8", "replace"), r.get("sha")

    def put(self, path, text, message, sha=None):
        """Create or update one file = one commit → {commit, blob}."""
        body = {"content": base64.b64encode(text.encode()).decode(), "message": message, "branch": self.branch}
        if sha:
            body["sha"] = sha
        r = self._req("PUT" if sha else "POST", "/contents/" + urllib.parse.quote(path), body) or {}
        return {"commit": ((r.get("commit") or {}).get("sha")), "blob": ((r.get("content") or {}).get("sha"))}

    def history(self, path, limit=30):
        """Commits that touched `path`, newest first → [{commit, at, message, author}]."""
        rows = self._req("GET", "/commits", query={"sha": self.branch, "path": path, "limit": int(limit),
                                                   "stat": "false", "verification": "false", "files": "false"}) or []
        out = []
        for c in rows if isinstance(rows, list) else []:
            cm = c.get("commit") or {}
            out.append({"commit": c.get("sha"), "at": (cm.get("author") or {}).get("date") or c.get("created"),
                        "message": str(cm.get("message") or "").strip()[:300],
                        "author": (cm.get("author") or {}).get("name")})
        return out

    def at(self, path, commit):
        """The file's text at a commit (None when it didn't exist there)."""
        if not SHA.match(commit or ""):
            raise StoreError("bad commit id")
        return self.get(path, ref=commit)[0]

    def known_good(self):
        """→ ({device: {commit, blob, at, by}}, file sha)."""
        text, sha = self.get(KNOWN_GOOD)
        try:
            data = json.loads(text) if text else {}
        except ValueError:
            data = {}
        return (data if isinstance(data, dict) else {}), sha

    def mark_known_good(self, device_id, commit, blob, by, at):
        data, sha = self.known_good()
        data[device_id] = {"commit": commit, "blob": blob, "by": by, "at": at}
        text = json.dumps(data, indent=1, sort_keys=True) + "\n"
        return self.put(KNOWN_GOOD, text, f"{device_id}: mark {commit[:10]} known-good ({by})", sha)

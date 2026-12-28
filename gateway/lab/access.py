"""Access requests: a guest writes what they would like to use, the owner answers. Nothing is granted by this: the owner
gives the account a group (People, or the login service) and marks the request done, or declines it. Admins read along.

The text is a guest's: clipped to one line of plain text, limited in number, shown as text only. A guest learns nothing
about which modules exist: the form is free text."""
import re
import time

from .alerts import _text
from .errors import HTTPError
from .login_api import NOT_MINE

MAX_OPEN = 3          # per account
MAX_PER_DAY = 10
KEEP_DAYS = 365       # answered ones
ONE_RE = re.compile(r"^/api/access/(\d{1,12})$")
FIELDS = "id, created, username, text, status, reply, decided_by, decided_at"


class AccessRoutes:
    """GET /api/access (guest: own, admin/owner: everyone's) · POST /api/access {text} · POST /api/access/<id>
    {do: done | decline | withdraw, reply?} (the owner; withdraw: the asker)."""

    def _access_get(self, path):
        if path != "/api/access":
            return NOT_MINE
        u = self._need()
        own = "" if u["role"] in ("owner", "admin") else "WHERE username=? "
        rows = self.app.store.q(f"SELECT {FIELDS} FROM access_requests {own}ORDER BY status='open' DESC, id DESC LIMIT 100",
                                (u["username"],) if own else ())
        return self._json(200, {"requests": rows})

    def _access_post(self, path):
        m = ONE_RE.match(path)
        if path != "/api/access" and not m:
            return NOT_MINE
        u, st = self._need(), self.app.store
        data = self._body()
        if m:
            return self._access_decide(u, int(m.group(1)), data)
        if u["role"] != "guest":
            raise HTTPError(400, "admins and the owner already see every module; ask the owner for one action with “ask owner”")
        text = _text(data.get("text"), 500)
        if len(text) < 3:
            raise HTTPError(400, "say what you would like to use")
        now = time.time()
        if st.one("SELECT COUNT(*) n FROM access_requests WHERE username=? AND status='open'", (u["username"],))["n"] >= MAX_OPEN:
            raise HTTPError(429, f"{MAX_OPEN} requests are waiting already")
        if st.one("SELECT COUNT(*) n FROM access_requests WHERE username=? AND created>?", (u["username"], now - 86400))["n"] >= MAX_PER_DAY:
            raise HTTPError(429, "enough for today")
        st.x("INSERT INTO access_requests(created, username, text, status) VALUES (?,?,?,'open')", (now, u["username"], text))
        st.audit(u, "access-request", "", u["username"], "open", text)
        self._access_changed(u["username"])
        return self._access_get("/api/access")

    def _access_decide(self, u, rid, data):
        st, do = self.app.store, data.get("do")
        r = st.one("SELECT * FROM access_requests WHERE id=?", (rid,))
        if not r or (u["role"] == "guest" and r["username"] != u["username"]):
            raise HTTPError(404, "no such request")
        if do not in ("done", "decline", "withdraw"):
            raise HTTPError(400, "do: done, decline or withdraw")
        if (r["username"] != u["username"]) if do == "withdraw" else (u["role"] != "owner"):
            raise HTTPError(403, "not allowed")
        status = {"done": "done", "decline": "declined", "withdraw": "withdrawn"}[do]
        n = st.x("UPDATE access_requests SET status=?, reply=?, decided_by=?, decided_at=? WHERE id=? AND status='open'",
                 (status, _text(data.get("reply"), 500) if do != "withdraw" else "", u["username"], time.time(), rid)).rowcount
        if not n:
            raise HTTPError(409, f"already {r['status']}")
        st.audit(u, "access-request", "", r["username"], status, r["text"])
        self._access_changed(r["username"])
        return self._access_get("/api/access")

    def _access_changed(self, asker):
        self.app.events.publish({"t": "access"}, lambda x: x["role"] in ("owner", "admin") or x["username"] == asker)


def pending(store):
    return store.one("SELECT COUNT(*) n FROM access_requests WHERE status='open'")["n"]


def prune(store, now=None):
    store.x("DELETE FROM access_requests WHERE status<>'open' AND decided_at<?", ((now or time.time()) - KEEP_DAYS * 86400,))

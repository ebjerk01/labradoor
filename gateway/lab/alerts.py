"""Shared alert state: since when, who looks at it, and what happened to it.

Alerts are computed in the browser (a module's `alerts()` hook over the data that user may read), so the gateway learns
about them from the browsers of admins and the owner: `POST /api/alerts/report` carries, per module whose data loaded,
the complete list of its open alerts as that browser sees them. The gateway keeps one row per episode of an alert:

  * new key → a new row (first = now); known key → title/detail/status refreshed, last = now;
  * a key missing from a complete report → resolved, but only when the reporter's role is at least that of who saw it
    (`seen_role`: an admin's browser that can't see an owner-only alert must not close it). Back within REOPEN seconds
    → the same episode goes on (two tabs a few seconds apart, a flapping check), after that a new row;
  * acknowledge / snooze end by themselves when the alert gets worse than it was then, or ends.

History is what browsers saw: nothing is recorded while nobody has Labradoor open. What a guest sees is never stored,
and an alert marked `personal` (someone's parcel, someone's car) is kept per user: no one else gets it.
Reports are untrusted text from a signed-in admin: clipped, counted, and shown as text only."""
import re
import threading
import time

from .errors import HTTPError
from .login_api import NOT_MINE

REOPEN = 15 * 60
KEEP_DAYS = 90            # resolved alerts
LOST_DAYS = 14            # open ones nobody reported for this long (module gone, no visitors) are closed
MAX_MODULES = 150         # per report
MAX_PER_MODULE = 100
MAX_ROWS = 20000          # the table: oldest resolved go first
ROLE = {"guest": 0, "admin": 1, "owner": 2}
RANK = {"warn": 1, "bad": 2}
MAX_SNOOZE_HOURS = 24 * 90
MODULE_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
FIELDS = ("id, module, key, scope, status, title, detail, object, view, first, last, resolved, acked_by, acked_at, "
          "note, note_by, assignee, snooze_until, snooze_by")


def _text(v, n):
    """One line of plain text: no control characters, at most n long."""
    return re.sub(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]+", " ", str(v if v is not None else "")).strip()[:n]


class Alerts:
    def __init__(self, store):
        self.store = store
        self.lock = threading.Lock()   # reports of several tabs at once: one episode per key

    # --- what browsers report ----------------------------------------------------------------------------------
    @staticmethod
    def clean(items):
        """The alerts of one module from a report → {(personal, key): fields}; junk entries are dropped."""
        out = {}
        if not isinstance(items, list):
            raise HTTPError(400, "each module needs a list of alerts")
        for a in items[:MAX_PER_MODULE]:
            if not isinstance(a, dict) or a.get("status") not in RANK:
                continue
            key, title = _text(a.get("key"), 200), _text(a.get("title"), 240)
            if key and title:
                out[(a.get("personal") is True, key)] = {"status": a["status"], "title": title, "detail": _text(a.get("detail"), 500),
                                                         "object": _text(a.get("object"), 200) or None, "view": _text(a.get("view"), 80) or None}
        return out

    def report(self, user, modules, now=None):
        """modules: {module id: [alert, …]}, each list complete for this user. → True when something changed that
        other tabs should hear about (a new, worse, better or ended alert)."""
        now = now or time.time()
        role = ROLE[user["role"]]
        changed = False
        with self.lock:
            for mid, items in modules.items():
                seen = self.clean(items)
                # a cut list, or one from a half-loaded module (an alert with `partial`), says nothing about what is missing
                full = len(items) <= MAX_PER_MODULE and not any(isinstance(a, dict) and a.get("partial") is True for a in items)
                rows = self.store.q("SELECT * FROM alerts WHERE module=? AND scope IN ('', ?) AND (resolved IS NULL OR resolved>?) "
                                    "ORDER BY id", (mid, user["username"], now - REOPEN))
                have = {(bool(r["scope"]), r["key"]): r for r in rows}   # the newest episode wins
                for k, a in seen.items():
                    changed |= self._seen(have.get(k), mid, k, a, user, role, now)
                for k, r in have.items():
                    if full and k not in seen and r["resolved"] is None and role >= r["seen_role"]:
                        self.store.x("UPDATE alerts SET resolved=? WHERE id=?", (now, r["id"]))
                        changed = True
        return changed

    def _seen(self, r, mid, k, a, user, role, now):
        if r is None:
            self.store.x("INSERT INTO alerts(module, key, scope, status, title, detail, object, view, first, last, seen_role) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?,?)", (mid, k[1], user["username"] if k[0] else "", a["status"], a["title"],
                                                            a["detail"], a["object"], a["view"], now, now, role))
            return True
        self.store.x("UPDATE alerts SET status=?, title=?, detail=?, object=?, view=?, last=?, resolved=NULL, seen_role=MIN(seen_role, ?) "
                     "WHERE id=?", (a["status"], a["title"], a["detail"], a["object"], a["view"], now, role, r["id"]))
        if RANK[a["status"]] > r["quiet_rank"] > 0:   # worse than when someone said "I know": it needs a look again
            self.store.x("UPDATE alerts SET acked_by=NULL, acked_at=NULL, snooze_until=NULL, snooze_by=NULL, quiet_rank=0 WHERE id=?", (r["id"],))
            return True
        return r["status"] != a["status"] or r["resolved"] is not None

    # --- reading -----------------------------------------------------------------------------------------------
    def open(self, user, can_use):
        rows = self.store.q(f"SELECT {FIELDS} FROM alerts WHERE resolved IS NULL AND scope IN ('', ?) ORDER BY id", (user["username"],))
        return [self._view(r) for r in rows if can_use(r["module"])]

    def history(self, user, can_use, limit=100, before=None, module=None, since=None):
        """Newest first, ended and open ones."""
        sql, args = f"SELECT {FIELDS} FROM alerts WHERE scope IN ('', ?)", [user["username"]]
        for cond, v in (("id<?", before), ("module=?", module), ("(resolved IS NULL OR resolved>?)", since)):
            if v:
                sql += f" AND {cond}"
                args.append(v)
        out = []
        for r in self.store.q(sql + " ORDER BY id DESC LIMIT ?", (*args, 1000)):
            if can_use(r["module"]):
                out.append(self._view(r))
                if len(out) >= limit:
                    break
        return out

    @staticmethod
    def _view(r):
        r = dict(r)
        r["personal"] = bool(r.pop("scope"))
        return r

    # --- what people do ----------------------------------------------------------------------------------------
    def act(self, user, r, do, data, now=None):
        """One action on an open row; → a word for the audit log."""
        now = now or time.time()
        me, rank, x = user["username"], RANK[r["status"]], self.store.x
        if do == "ack":
            x("UPDATE alerts SET acked_by=?, acked_at=?, quiet_rank=? WHERE id=?", (me, now, rank, r["id"]))
            return "acknowledged"
        if do == "reset":   # it needs a look after all: no acknowledgement, no snooze
            x("UPDATE alerts SET acked_by=NULL, acked_at=NULL, snooze_until=NULL, snooze_by=NULL, quiet_rank=0 WHERE id=?", (r["id"],))
            return "back on the list"
        if do == "snooze":
            h = data.get("hours")
            if isinstance(h, bool) or not isinstance(h, (int, float)) or not 0 < h <= MAX_SNOOZE_HOURS:
                raise HTTPError(400, f"hours: more than 0, at most {MAX_SNOOZE_HOURS}")
            x("UPDATE alerts SET snooze_until=?, snooze_by=?, quiet_rank=? WHERE id=?", (now + h * 3600, me, rank, r["id"]))
            return f"snoozed {h:g} h"
        if do == "assign":
            who = data.get("to")
            if who:
                t = self.store.user(str(who))
                if not t or t.get("disabled") or t["role"] not in ("owner", "admin"):
                    raise HTTPError(400, "assign to an owner or admin account")
            x("UPDATE alerts SET assignee=? WHERE id=?", (str(who) if who else None, r["id"]))
            return f"assigned to {who}" if who else "unassigned"
        if do == "note":
            text = _text(data.get("text"), 500)
            x("UPDATE alerts SET note=?, note_by=? WHERE id=?", (text, me if text else None, r["id"]))
            return f"note: {text}" if text else "note removed"
        raise HTTPError(400, "do: ack, reset, snooze, assign or note")

    def prune(self, now=None):
        now = now or time.time()
        self.store.x("UPDATE alerts SET resolved=last WHERE resolved IS NULL AND last<?", (now - LOST_DAYS * 86400,))
        self.store.x("DELETE FROM alerts WHERE resolved<?", (now - KEEP_DAYS * 86400,))
        self.store.x("DELETE FROM alerts WHERE resolved IS NOT NULL AND id<=(SELECT id FROM alerts ORDER BY id DESC LIMIT 1 OFFSET ?)", (MAX_ROWS,))


class AlertRoutes:
    """GET /api/alerts[?history=1&before=&limit=&module=&since=] · POST /api/alerts/report · POST /api/alerts/act.
    Admin and owner only; every row is checked against the modules that user may use."""

    def _alert_can_use(self, u):
        reg, seen = self.app.registry, {}

        def can(mid):
            if mid not in seen:
                m = reg.get(mid)
                seen[mid] = bool(m and reg.can_use(m, u))
            return seen[mid]
        return can

    def _alerts_get(self, path, q):
        if path != "/api/alerts":
            return NOT_MINE
        u = self._need("admin")
        arg = lambda k: (q.get(k) or [""])[0]  # noqa: E731
        al, can = self.app.alerts, self._alert_can_use(u)
        if not arg("history"):
            return self._json(200, {"alerts": al.open(u, can)})
        try:
            limit = max(1, min(int(arg("limit") or 100), 500))
            before, since = int(arg("before") or 0) or None, float(arg("since") or 0) or None
        except ValueError:
            raise HTTPError(400, "limit/before/since must be numbers") from None
        return self._json(200, {"alerts": al.history(u, can, limit, before, arg("module") or None, since)})

    def _alerts_post(self, path):
        if path not in ("/api/alerts/report", "/api/alerts/act"):
            return NOT_MINE
        u = self._need("admin")
        a, can = self.app, self._alert_can_use(u)
        if path == "/api/alerts/report":
            data = self._body(limit=256 * 1024)
            mods = data.get("modules")
            if not isinstance(mods, dict) or len(mods) > MAX_MODULES or not all(MODULE_RE.match(k) for k in mods):
                raise HTTPError(400, "modules: {module id: [alerts]}")
            if a.alerts.report(u, {k: v for k, v in mods.items() if can(k)}):
                self._alerts_changed()
            return self._json(200, {"alerts": a.alerts.open(u, can)})
        data = self._body()
        ids = data.get("ids")
        if not isinstance(ids, list) or not 0 < len(ids) <= 200 or not all(type(i) is int for i in ids):
            raise HTTPError(400, "ids: a list of alert ids")
        rows = [r for r in (a.store.one("SELECT * FROM alerts WHERE id=? AND resolved IS NULL AND scope IN ('', ?)", (i, u["username"]))
                            for i in dict.fromkeys(ids)) if r and can(r["module"])]
        if not rows:
            raise HTTPError(404, "no such open alert")
        for r in rows:
            what = a.alerts.act(u, r, data.get("do"), data)
            a.store.audit(u, "alert", r["module"], r["title"] if not r["scope"] else "(personal)", "ok", what if not r["scope"] else "")
        self._alerts_changed()
        return self._json(200, {"alerts": a.alerts.open(u, can)})

    def _alerts_changed(self):
        self.app.events.publish({"t": "alerts"}, lambda x: x["role"] in ("owner", "admin"))

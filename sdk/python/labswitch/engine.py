"""The change engine: preview → guards → apply → verify → (rollback timer) → keep or revert, with a journal.

The same for every driver. What it guarantees:
  * a preview (plan) shows every field that will change, before → after, and which steps touch something critical;
  * apply re-reads the device and refuses (409) when the preview no longer matches it (someone changed it meanwhile);
  * critical steps (a port in the `critical_ports` setting, or any VLAN/PVID change while `protect_vlans` is on) need
    a second confirmation: the client must send `ack` = the exact phrase the preview named (the ports involved);
  * risky steps (link, speed, flow control, PoE, VLANs) are armed with a rollback timer when the driver has one:
    unless the change is kept within `rollback` seconds it is put back. A "device" rollback (RouterOS) also arms a
    timer ON the switch, so it reverts by itself even when the change cut the connector off from it;
  * after applying, the device is read again: a field that didn't take puts everything back (status failed);
  * every change is a journal entry (who, when, steps before → after, what became of it) and an audit line.
"""
import hashlib
import json
import logging
import os
import secrets
import threading
import time

from .model import RISKY, VLAN_FIELDS, ChangeError, current, inverse, normalize_changes, plan_steps, step_text

log = logging.getLogger("labswitch")
ROLLBACK_MIN, ROLLBACK_MAX, ROLLBACK_DEFAULT = 20, 600, 60
DEVICE_GRACE = 20       # the switch's own timer fires this much later than the connector's (the connector goes first)
JOURNAL_KEEP = 500


class Refused(Exception):
    """A refused request: HTTP `code` with `message` (and maybe `extra` fields) for the client."""

    def __init__(self, code, message, **extra):
        super().__init__(message)
        self.code, self.message, self.extra = code, message, extra


class DriverError(Exception):
    """The device refused or couldn't be reached. `busy` = someone else holds the device's admin session."""

    def __init__(self, message, busy=False):
        super().__init__(message)
        self.busy = busy


def _who(user):
    user = user or {}
    return {"user": user.get("u") or "?", "role": user.get("r") or "", **({"approvedBy": user["a"]} if user.get("a") else {})}


class Engine:
    def __init__(self, device_id, driver, settings=None, journal_path=None, clock=time.time):
        self.id, self.driver = device_id, driver
        self.settings = settings or (lambda: {})
        self.journal_path, self.clock = journal_path, clock
        self.entries = {}          # id → entry (newest last)
        self.lock = threading.Lock()   # one apply/revert at a time per device
        self._timer = None
        self._load()

    # --- settings ---------------------------------------------------------------------------------------------
    def _st(self):
        try:
            s = dict(self.settings() or {})
        except Exception:  # noqa: BLE001  (no settings = the safe defaults)
            s = {}
        crit = {str(x).strip() for x in s.get("critical_ports") or [] if str(x).strip()}
        try:
            rb = int(s.get("rollback_s") or ROLLBACK_DEFAULT)
        except (TypeError, ValueError):
            rb = ROLLBACK_DEFAULT
        return {"critical": crit, "protect_vlans": s.get("protect_vlans", True) is not False,
                "rollback": max(ROLLBACK_MIN, min(ROLLBACK_MAX, rb)), "labels": s.get("port_labels") or []}

    # --- plan ---------------------------------------------------------------------------------------------------
    def caps(self):
        return self.driver.caps()

    def read(self):
        try:
            return self.driver.read()
        except DriverError as e:
            raise Refused(409 if e.busy else 502, str(e), busy=e.busy) from e

    @staticmethod
    def _consequence(s):
        f, t = s["field"], s["target"]
        if s["op"] == "poe-cycle":
            return f"{t}: the device powered by it loses power for a few seconds and restarts"
        if f == "enabled" and s["after"] is False:
            return f"{t}: everything behind this port loses its connection"
        if f in ("speed", "flowControl"):
            return f"{t}: the link renegotiates (a short drop), and may not come back at a speed the other end can't do"
        if f == "poe" and s["after"] != "on":
            return f"{t}: the device powered by this port switches off"
        if f in VLAN_FIELDS:
            return f"{t}: traffic on this port changes VLAN; what is behind it can lose its network (VLAN config)"
        return f"{t}: {f} changes on a critical port"

    def _plan(self, state, changes):
        cap = self.driver.caps()
        try:
            steps = plan_steps(state, normalize_changes(changes, cap, state))
            self.driver.check(steps, state)   # what only the driver knows (e.g. VLANs sharing one bridge entry)
        except (ChangeError, DriverError) as e:
            raise Refused(400, str(e)) from e
        st = self._st()
        crit = []
        for s in steps:
            why = []
            if s["target"] in st["critical"] and s["op"] != "system":
                why.append("critical port")
            if s["field"] in VLAN_FIELDS and st["protect_vlans"]:
                why.append("VLAN config")
            s["critical"] = bool(why)
            s["why"] = why
            s["text"] = step_text(s)
            if why:
                crit.append(s)
        risky = any(s["field"] in RISKY and s["op"] == "port" for s in steps)
        rb = cap.get("rollback", "none")
        targets = sorted({s["target"] for s in crit}, key=lambda x: (len(x), x))
        digest = hashlib.sha256(json.dumps([self.id, [{k: s[k] for k in ("op", "target", "field", "before", "after")}
                                                      for s in steps]], sort_keys=True).encode()).hexdigest()[:16]
        return {"device": self.id, "hash": digest, "steps": steps,
                "critical": [s["text"] for s in crit], "consequences": [self._consequence(s) for s in crit],
                "ack": ", ".join(targets) if crit else None,
                "rollback": {"mode": rb, "default": st["rollback"] if risky and rb != "none" else 0,
                             "required": bool(rb != "none" and any(s["field"] in VLAN_FIELDS for s in steps)),
                             "min": ROLLBACK_MIN, "max": ROLLBACK_MAX},
                "save": cap.get("save", "auto")}

    def plan(self, body):
        body = body if isinstance(body, dict) else {}
        return self._plan(self.read(), body.get("changes"))

    # --- apply ----------------------------------------------------------------------------------------------
    def apply(self, body, user):
        """→ (journal entry, audit text). Raises Refused."""
        body = body if isinstance(body, dict) else {}
        if not self.lock.acquire(blocking=False):
            raise Refused(409, "another change to this switch is running; try again in a moment")
        try:
            state = self.read()
            p = self._plan(state, body.get("changes"))
            if not p["steps"]:
                raise Refused(400, "nothing to change: the switch already has these values")
            if body.get("hash") != p["hash"]:
                raise Refused(409, "the switch changed since the preview: preview again", plan=p)
            if p["ack"] and str(body.get("ack") or "").strip() != p["ack"]:
                raise Refused(428, f"critical change: confirm by typing exactly: {p['ack']}", plan=p)
            secs = self._rollback_secs(body.get("rollback"), p)
            cid = time.strftime("%Y%m%d-%H%M%S", time.gmtime(self.clock())) + "-" + secrets.token_hex(2)
            steps = [{k: s[k] for k in ("op", "target", "field", "before", "after", "critical")} for s in p["steps"]]
            entry = {"id": cid, "device": self.id, "at": self.clock(), **_who(user), "steps": steps,
                     "text": [s["text"] for s in p["steps"]], "status": "applying", "rollback": secs,
                     "deadline": None, "armed": None, "error": None, "log": []}
            if secs and p["rollback"]["mode"] == "device":
                try:
                    entry["armed"] = self.driver.arm(cid, inverse(steps), state, secs + DEVICE_GRACE)
                except DriverError as e:
                    raise Refused(502, f"could not arm the rollback timer on the switch, nothing changed: {e}") from e
            self._save(entry)
            try:
                self.driver.apply(steps, state)
                after = self.driver.read()
                bad = [s for s in steps if s["op"] != "poe-cycle" and current(after, s["op"], s["target"], s["field"]) != s["after"]]
                if bad:
                    raise DriverError("the switch did not take: " + "; ".join(step_text(s) for s in bad))
            except DriverError as e:
                entry["error"] = str(e)
                self._restore(entry, "failed", user, why=str(e))
                raise Refused(409 if e.busy else 502, f"{e} — {'put back' if entry['status'] == 'failed' else 'PUT BACK FAILED: check the switch'}",
                              change=entry) from e
            if secs:
                entry.update(status="pending", deadline=self.clock() + secs)
                self._arm_timer()
            else:
                entry["status"] = "applied"
                self._persist(entry)
            self._save(entry)
            return entry, self.audit_text(entry)
        finally:
            self.lock.release()

    def _rollback_secs(self, asked, p):
        rb = p["rollback"]
        if rb["mode"] == "none":
            return 0
        if asked is None:
            secs = rb["default"]
        else:
            try:
                secs = int(asked)
            except (TypeError, ValueError):
                raise Refused(400, "rollback must be a number of seconds") from None
        if rb["required"] and not secs:
            secs = rb["default"] or ROLLBACK_DEFAULT  # VLAN changes always get the timer
        return 0 if not secs else max(ROLLBACK_MIN, min(ROLLBACK_MAX, secs))

    def audit_text(self, e, what=None):
        head = f"{self.id} change {e['id']}"
        if what:
            return f"{head}: {what}"[:900]
        tail = f" [rollback {e['rollback']}s{' + switch timer' if e.get('armed') else ''}]" if e.get("rollback") else ""
        return f"{head}: {'; '.join(e['text'])}{tail}"[:900]

    # --- keep / revert ----------------------------------------------------------------------------------------
    def confirm(self, cid, user):
        with self.lock:
            e = self.entries.get(cid)
            if not e:
                raise Refused(404, "no such change")
            if e["status"] != "pending":
                raise Refused(409, f"change {cid} is {e['status']}, not waiting for a confirmation")
            if e.get("armed"):
                try:
                    self.driver.disarm(cid)
                except DriverError as ex:
                    raise Refused(502, f"could not stop the switch's rollback timer: {ex}; the change will be put back") from ex
            e.update(status="confirmed", deadline=None, keptBy=_who(user)["user"], keptAt=self.clock())
            self._persist(e)
            self._save(e)
            return e, self.audit_text(e, "kept")

    def revert(self, cid, user):
        with self.lock:
            e = self.entries.get(cid)
            if not e:
                raise Refused(404, "no such change")
            if e["status"] not in ("pending", "applied", "confirmed", "revert-failed"):
                raise Refused(409, f"change {cid} is {e['status']}")
            self._restore(e, "reverted", user)
            if e["status"] != "reverted":
                raise Refused(502, f"putting change {cid} back failed: {e.get('error')}", change=e)
            return e, self.audit_text(e, "reverted: " + "; ".join(step_text(s) for s in inverse(e["steps"])))

    def _persist(self, e):
        """A change became final: on a switch with an explicit save (running vs startup config), save it now — never
        while a change is pending, so a reboot during the rollback window comes back without it."""
        if self.driver.caps().get("save") != "explicit" or not hasattr(self.driver, "save"):
            return
        if any(x["status"] == "pending" and x is not e for x in self.entries.values()):
            e["saved"] = "later (another change is pending)"
            return
        try:
            self.driver.save()
            e["saved"] = True
        except DriverError as ex:
            e["saved"] = f"failed: {ex}"

    def _restore(self, e, status, user=None, why=None):
        """Put the `before` values back (only fields that differ now), then disarm the switch's timer."""
        try:
            state = self.driver.read()
            back = [s for s in inverse(e["steps"]) if current(state, s["op"], s["target"], s["field"]) != s["after"]]
            if back:
                self.driver.apply(back, state)
                now = self.driver.read()
                left = [s for s in back if current(now, s["op"], s["target"], s["field"]) != s["after"]]
                if left:
                    raise DriverError("still not back: " + "; ".join(step_text(s) for s in left))
            if e.get("armed"):
                self.driver.disarm(e["id"])
            e.update(status=status, deadline=None, revertedAt=self.clock(), revertedBy=_who(user)["user"] if user else "timer")
            if why:
                e["error"] = why
        except DriverError as ex:
            e.update(status="revert-failed", error=str(ex))
            if e.get("armed"):
                e["error"] += " (the switch's own rollback timer is still armed)"
            log.error("%s: putting change %s back failed: %s", self.id, e["id"], ex)
        self._save(e)

    def tick(self):
        """Revert what is past its deadline. → [(entry, audit text)] for what it did."""
        done = []
        now = self.clock()
        for e in list(self.entries.values()):
            if e["status"] == "pending" and e.get("deadline") and now >= e["deadline"]:
                with self.lock:
                    if e["status"] != "pending":
                        continue
                    self._restore(e, "reverted", None, why="not kept in time: put back by the rollback timer")
                    done.append((e, self.audit_text(e, f"rolled back by timer ({e['status']})")))
        return done

    def _arm_timer(self):
        if self._timer and self._timer.is_alive():
            return

        def run():
            while any(x["status"] == "pending" for x in self.entries.values()):
                time.sleep(1.0)
                try:
                    for e, text in self.tick():
                        log.warning("%s", text)
                        if self.on_timer:
                            self.on_timer(e, text)
                except Exception:  # noqa: BLE001
                    log.exception("rollback timer")
        self._timer = threading.Thread(target=run, name=f"rollback-{self.id}", daemon=True)
        self._timer.start()

    on_timer = None   # callback(entry, text) when the timer put something back (the connector logs it)

    # --- journal ----------------------------------------------------------------------------------------------
    def journal(self, limit=50):
        xs = sorted(self.entries.values(), key=lambda e: e["at"], reverse=True)[:limit]
        return {"device": self.id, "now": self.clock(), "pending": [e for e in xs if e["status"] == "pending"], "changes": xs}

    def _save(self, e):
        self.entries[e["id"]] = e
        if len(self.entries) > JOURNAL_KEEP:
            for k in sorted(self.entries, key=lambda k: self.entries[k]["at"])[:len(self.entries) - JOURNAL_KEEP]:
                self.entries.pop(k, None)
        if not self.journal_path:
            return
        try:
            with open(self.journal_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(e, sort_keys=True) + "\n")
        except OSError as ex:
            log.warning("journal not written: %s", ex)

    def _load(self):
        if not self.journal_path or not os.path.exists(self.journal_path):
            return
        try:
            with open(self.journal_path, encoding="utf-8") as f:
                lines = f.readlines()[-JOURNAL_KEEP * 4:]
        except OSError:
            return
        for line in lines:
            try:
                e = json.loads(line)
                self.entries[e["id"]] = e
            except (ValueError, KeyError, TypeError):
                continue
        for e in self.entries.values():
            if e["status"] == "applying":   # the connector stopped mid-apply: treat it as pending, revert soon
                e.update(status="pending", deadline=self.clock())
        if any(e["status"] == "pending" for e in self.entries.values()):
            self._arm_timer()

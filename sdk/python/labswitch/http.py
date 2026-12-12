"""The switch API every switch connector serves (the same paths for every brand, per device):

    GET  /api/sw/devices                                 [{id, driver, vendor, caps}]
    GET  /api/sw/devices/<id>/state                      the common model (labswitch/model.py) + caps
    POST /api/sw/devices/<id>/plan      {changes}        the preview: steps before → after, critical, ack, rollback
    POST /api/sw/devices/<id>/apply     {changes, hash, ack?, rollback?}     owner only
    GET  /api/sw/devices/<id>/changes                    the journal (pending first)
    POST /api/sw/devices/<id>/changes/<cid>/confirm      keep a change before its rollback timer runs out (owner only)
    POST /api/sw/devices/<id>/changes/<cid>/revert       put a change back now (owner only)

Writes are owner-only in the manifest (admins get "ask owner") and again here (defence in depth): the claims must be
the owner's, or carry an owner approval (`a`). A write answer carries `X-Lab-Audit`, the before → after text the
gateway puts in its audit log.
"""
import re

from .engine import Refused

PATH_RE = re.compile(r"^/api/sw/devices(?:/([A-Za-z0-9_.-]{1,64})(?:/(state|plan|apply|changes)(?:/([0-9A-Za-z-]{1,40})/(confirm|revert))?)?)?$")
AUDIT_HEADER = "X-Lab-Audit"


def _owner(claims):
    return bool(claims) and (claims.get("r") == "owner" or bool(claims.get("a")))


def http_route(engines, method, path, body, claims):
    """→ (status, json-able object, extra headers) or None when `path` isn't a switch API path."""
    m = PATH_RE.match(path)
    if not m:
        return None
    dev, what, cid, verb = m.groups()
    try:
        if not dev:
            if method != "GET":
                return 405, {"error": "method not allowed"}, {}
            return 200, [{"id": k, "driver": e.driver.name, "vendor": e.driver.vendor, "caps": e.caps()} for k, e in engines.items()], {}
        eng = engines.get(dev)
        if not eng or not what:
            return 404, {"error": "no such device"}, {}
        if what in ("state", "changes") and not cid:
            if method != "GET":
                return 405, {"error": "method not allowed"}, {}
            if what == "state":
                return 200, {**eng.read(), "caps": eng.caps()}, {}
            return 200, eng.journal(), {}
        if method != "POST":
            return 405, {"error": "method not allowed"}, {}
        if what == "plan":
            return 200, eng.plan(body), {}
        if not _owner(claims):
            return 403, {"error": "switch changes are owner-only"}, {}
        if what == "apply":
            entry, text = eng.apply(body, claims)
            return 200, {"change": entry}, {AUDIT_HEADER: text}
        if what == "changes" and cid:
            entry, text = (eng.confirm if verb == "confirm" else eng.revert)(cid, claims)
            return 200, {"change": entry}, {AUDIT_HEADER: text}
        return 404, {"error": "not found"}, {}
    except Refused as e:
        out = {"error": e.message, **e.extra}
        hdr = {}
        if "change" in e.extra:  # a change that was tried and put back is worth an audit line too
            hdr[AUDIT_HEADER] = eng.audit_text(e.extra["change"], f"FAILED ({e.extra['change']['status']}): {e.message}")
        return e.code, out, hdr

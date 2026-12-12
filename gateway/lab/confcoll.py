"""Config collections: repeated groups of config fields in a v2 manifest (`config.collections`), e.g. the netmgmt
module's devices. docs/modules.md "collections" is the reference.

  * an item is an id ([a-z0-9][a-z0-9_-]{0,39}, fixed once made) plus the collection's fields; the same field types,
    checks and rules as config.fields (manifest2.check_field);
  * secrets are sealed with the master key, bound to module + "<collection>/<item>/<field>" (secretbox.py), and never
    sent to a browser: the views say only whether one is set;
  * a stored secret never follows a changed address (url fields, and fields marked `address: true`): whoever points
    an item somewhere else types its secrets again (security review 2026-11-15, M4);
  * the per-item test (`validate`) is answered by the module's connector with the CANDIDATE values: POST <validate.path>
    {"collection", "item" (id or null for a new one), "values"};
  * the connector gets every item with its secrets opened from /api/connector/config (`collections`), and is restarted
    after every change, like after a config change.
"""
import re

from .manifest2 import ITEM_ID_RE, check_field

PUBLIC = ("key", "type", "label", "help", "required", "options", "placeholder", "min", "max", "multiline", "address")


class CollectionError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code, self.msg = code, msg


def get(mod, key):
    return next((c for c in (mod.get("config") or {}).get("collections") or [] if c["key"] == key), None)


def sealed_name(coll, item, field):
    """What a sealed item secret is bound to (with the module id): it can't be moved to another item or field."""
    return f"{coll}/{item}/{field}"


def _open(app, mid, coll, item, k, v, sec):
    if not sec or v is None:
        return v
    if not app.box:
        return None
    try:
        return app.box.open(mid, sealed_name(coll, item, k), v)
    except ValueError:
        return None


def item_values(app, mod, coll, item, stored=None):
    """One item's values: every field (defaults for unset ones), secrets OPENED (gateway and connector only)."""
    c = get(mod, coll)
    stored = app.store.collection_item(mod["id"], coll, item) if stored is None else stored
    out = {}
    for f in c["fields"]:
        v, sec = stored.get(f["key"], (None, False))
        v = _open(app, mod["id"], coll, item, f["key"], v, sec)
        out[f["key"]] = v if v is not None else f.get("default")
    return out


def payload(app, mod):
    """For /api/connector/config: {collection: [{"id", "values"}]} with secrets opened."""
    out = {}
    for c in mod["config"].get("collections") or []:
        out[c["key"]] = [{"id": i, "values": item_values(app, mod, c["key"], i, kv)}
                         for i, kv in app.store.collection_items(mod["id"], c["key"])]
    return out


def view(app, mod, c):
    """What the owner's browser sees of a collection: its fields, and per item the plain values + which secrets are set."""
    items = []
    for i, kv in app.store.collection_items(mod["id"], c["key"]):
        vals, setv = {}, {}
        for f in c["fields"]:
            v, _ = kv.get(f["key"], (None, False))
            if f["type"] == "secret":
                setv[f["key"]] = v is not None   # the value itself never leaves the gateway
            else:
                vals[f["key"]] = v if v is not None else f.get("default")
        items.append({"id": i, "values": vals, "set": setv})
    return {"key": c["key"], "label": c.get("label") or c["key"], "help": c.get("help") or "", "max": c["max"],
            "title": c.get("title"), "testable": bool(c.get("validate")),
            "fields": [{k: f[k] for k in PUBLIC if k in f} | ({"default": f["default"]} if "default" in f else {})
                       for f in c["fields"]],
            "items": items}


def new_id(app, mod, c, values, asked=None):
    """The id of a new item: the one asked for (409 when taken), else a slug of its title field (made unique)."""
    have = {i for i, _ in app.store.collection_items(mod["id"], c["key"])}
    if len(have) >= c["max"]:
        raise CollectionError(400, f"{c['key']}: at most {c['max']} items")
    if asked is not None:
        if not (isinstance(asked, str) and ITEM_ID_RE.match(asked)) or asked in ("test", "remove"):
            raise CollectionError(400, "id: lower-case letters, digits, - and _ (at most 40, not test/remove)")
        if asked in have:
            raise CollectionError(409, f"{c['key']}: {asked} exists already")
        return asked
    base = re.sub(r"[^a-z0-9]+", "-", str(values.get(c.get("title") or "") or "").lower()).strip("-")[:36] or c["key"][:1]
    if not base[0].isalnum() or base in ("test", "remove"):
        base = "x" + base
    out, n = base, 2
    while out in have:
        out, n = f"{base}-{n}", n + 1
    return out


def candidate(app, mod, c, item, values, create):
    """Merge the posted values over what is stored for `item` (nothing for a new one) → ({field: plain value},
    {field: plain-or-None changes}, [missing required fields]). CollectionError on a bad value."""
    if not isinstance(values, dict):
        raise CollectionError(400, "values must be an object")
    fields = {f["key"]: f for f in c["fields"]}
    unknown = set(values) - set(fields)
    if unknown:
        raise CollectionError(400, f"unknown field(s): {sorted(unknown)}")
    stored = {} if create else app.store.collection_item(mod["id"], c["key"], item)
    if stored is None:
        raise CollectionError(404, f"no {c['key']} item {item}")
    plain = {} if create else item_values(app, mod, c["key"], item, stored)
    if create:
        plain = {k: f.get("default") for k, f in fields.items()}
    changes = {}
    for k, v in values.items():
        if v is None:
            plain[k] = changes[k] = None
            continue
        try:
            plain[k] = changes[k] = check_field(fields[k], v)
        except ValueError as e:
            raise CollectionError(400, f"{k}: {e}") from None
    missing = [k for k, f in fields.items() if f.get("required") and plain.get(k) in (None, "")]
    if not create:
        moved = [k for k, f in fields.items() if (f["type"] == "url" or f.get("address")) and k in changes
                 and (stored.get(k, (None, False))[0] or f.get("default")) not in (None, "")
                 and changes[k] != (stored.get(k, (None, False))[0] or f.get("default"))]
        kept = [k for k, f in fields.items() if f["type"] == "secret" and k not in changes and stored.get(k, (None, False))[0]]
        if moved and kept:
            raise CollectionError(400, f"the address changed ({', '.join(moved)}): enter {', '.join(kept)} again")
    return plain, changes, missing


def sealed_changes(app, mod, c, item, changes):
    """{field: (stored value, is_secret) | None} for the store: secrets sealed for this item."""
    out = {}
    for k, v in changes.items():
        f = next(x for x in c["fields"] if x["key"] == k)
        if v is None or v == "" and f["type"] == "secret":
            out[k] = None
        elif f["type"] == "secret":
            if not app.box:
                raise CollectionError(503, "no master key (/etc/lab/master.key): secrets can't be stored yet")
            out[k] = (app.box.seal(mod["id"], sealed_name(c["key"], item, k), v), True)
        else:
            out[k] = (v, False)
    return out


def shown(c, changes):
    """The audit text of a change: secrets as <secret>."""
    sec = {f["key"] for f in c["fields"] if f["type"] == "secret"}
    return {k: ("<secret>" if k in sec and v else v) for k, v in changes.items()}

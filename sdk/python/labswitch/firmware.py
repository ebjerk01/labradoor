"""Firmware status (netmgmt phase 5): what runs, what is the latest known, end-of-support, and how to upgrade by hand.

READ-ONLY. Nothing here downloads, schedules or installs firmware, and the lab never upgrades a device: the owner
does it, with the guidance this gives (back up first, what goes down while it reboots).

    CATALOG                       firmware_catalog.json next to this file: per driver the latest known version, where
                                  the release notes are, end of support, and the upgrade steps (updated by hand)
    version_key(v)                "7.19.6" / "PA.03.10" / "1.4.11.5" → a tuple that sorts like the versions
    assess(driver, fw, impact)    → {current, latest, outdated, eos, notes, guidance, downtime, source}
"""
import json
import os
import re

_HERE = os.path.dirname(os.path.abspath(__file__))


def load_catalog(path=None):
    try:
        with open(path or os.path.join(_HERE, "firmware_catalog.json"), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


CATALOG = load_catalog()


def version_key(v):
    """The numbers in a version string, as a tuple (letters prefix ignored): PA.03.01 → (3, 1)."""
    return tuple(int(x) for x in re.findall(r"\d+", str(v or "")))


def newer(a, b):
    """Is version a newer than b? (None when one is unknown)"""
    if not a or not b:
        return None
    return version_key(a) > version_key(b)


def assess(driver, fw, impact=None, catalog=None):
    """One device's firmware status. `fw` is the driver's firmware() answer ({current, boot, boot_upgrade,
    latest_seen_by_device, channel, model}); `impact` what goes down while it reboots ({critical: ["port (label)"],
    macs: n, uplink: bool}). Unknown stays None; `outdated` only when both versions are known."""
    cat = (catalog if catalog is not None else CATALOG).get(driver) or {}
    fw = fw or {}
    cur = fw.get("current")
    latest, source = cat.get("latest"), ("catalog (" + cat["checked"] + ")") if cat.get("checked") else "catalog"
    dev_latest = fw.get("latest_seen_by_device")
    if dev_latest and (not latest or newer(dev_latest, latest)):
        latest, source = dev_latest, "the device's own update check"
    out = {"current": cur, "latest": latest, "outdated": newer(latest, cur), "source": source if latest else None,
           "eos": cat.get("eos"), "eosNote": cat.get("eos_note"), "notes": cat.get("notes_url"),
           "download": cat.get("download_url"), "boot": fw.get("boot"), "bootUpgrade": fw.get("boot_upgrade"),
           "channel": fw.get("channel"), "guidance": list(cat.get("steps") or []), "downtime": [], "automatic": False}
    if fw.get("boot") and fw.get("boot_upgrade") and newer(fw["boot_upgrade"], fw["boot"]):
        out["guidance"].append(f"The boot firmware (RouterBOOT {fw['boot']}) is older than the installed RouterOS "
                               f"({fw['boot_upgrade']}): after the next upgrade also run /system routerboard upgrade "
                               "and reboot once more.")
    imp = impact or {}
    if cat.get("reboot"):
        out["downtime"].append(cat["reboot"])
    if imp.get("critical"):
        out["downtime"].append("critical ports lose their link while it reboots: " + ", ".join(imp["critical"]))
    if imp.get("macs"):
        out["downtime"].append(f"{imp['macs']} MAC addresses were seen behind its ports at the last read")
    if imp.get("uplink"):
        out["downtime"].append("it carries an uplink: devices behind it (and other switches) are cut off too")
    return out

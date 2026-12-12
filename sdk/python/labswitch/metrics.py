"""Prometheus text exposition (format 0.0.4) of the drivers' metrics() + inventory() for many devices (pure).

    text = render([{"id": "core", "up": True, "metrics": drv.metrics(), "inventory": drv.inventory(),
                    "labels": {"ether5": "AP office"}}, {"id": "desk", "up": False, "error": "timeout"}])

Per device entry: "id" (the `device` label), "up" (the last read worked), "metrics"/"inventory" (None when not read),
"labels" ({port id: label}: the device record's port labels; the `label` label, "" when none). Families:

    netmgmt_port_rx_bytes_total / _tx_bytes_total          counter {device,port,label}
    netmgmt_port_rx_errors_total / _tx_errors_total        counter {device,port,label}
    netmgmt_port_rx_discards_total / _tx_discards_total    counter {device,port,label}
    netmgmt_port_up                                        gauge   {device,port,label}   1/0
    netmgmt_port_speed_mbps                                gauge   {device,port,label}   0 = no link
    netmgmt_poe_watts                                      gauge   {device,port,label}
    netmgmt_poe_budget_watts / netmgmt_poe_used_watts      gauge   {device}
    netmgmt_device_up                                      gauge   {device}              1/0
    netmgmt_device_cpu_percent, _temp_celsius, _uptime_seconds, _memory_used_bytes, _memory_total_bytes   gauge {device}
    netmgmt_device_info                                    gauge   {device,vendor,model,firmware,serial}  always 1

Unknown values (None) are left out, never written as 0. Every family has HELP and TYPE once, its samples together.
"""
import math
import re

PORT_FAMILIES = (
    ("netmgmt_port_rx_bytes_total", "counter", "rx_bytes", "Bytes received on the port."),
    ("netmgmt_port_tx_bytes_total", "counter", "tx_bytes", "Bytes sent on the port."),
    ("netmgmt_port_rx_errors_total", "counter", "rx_err", "Receive errors on the port."),
    ("netmgmt_port_tx_errors_total", "counter", "tx_err", "Transmit errors on the port."),
    ("netmgmt_port_rx_discards_total", "counter", "rx_disc", "Received frames discarded on the port."),
    ("netmgmt_port_tx_discards_total", "counter", "tx_disc", "Frames to send discarded on the port."),
    ("netmgmt_port_up", "gauge", "up", "Link state of the port (1 = link)."),
    ("netmgmt_port_speed_mbps", "gauge", "speed_mbps", "Link speed in Mbit/s (0 = no link)."),
    ("netmgmt_poe_watts", "gauge", "poe_w", "Power the port delivers over PoE, in watts."),
)
DEVICE_FAMILIES = (
    ("netmgmt_device_cpu_percent", "gauge", "cpu_pct", "CPU load in percent."),
    ("netmgmt_device_temp_celsius", "gauge", "temp_c", "Device temperature in degrees Celsius."),
    ("netmgmt_device_uptime_seconds", "gauge", "uptime_s", "Seconds since the device booted."),
    ("netmgmt_device_memory_used_bytes", "gauge", "mem_used", "Memory in use, in bytes."),
    ("netmgmt_device_memory_total_bytes", "gauge", "mem_total", "Memory in total, in bytes."),
)
_NAME = re.compile(r"^[a-zA-Z_:][a-zA-Z0-9_:]*$")
_LABEL = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")


def esc_label(v):
    """A label value: backslash, double quote and newline escaped."""
    return str("" if v is None else v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def esc_help(v):
    return str(v).replace("\\", "\\\\").replace("\n", "\\n")


def fmt_value(v):
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, int):
        return str(v)
    f = float(v)
    if math.isnan(f):
        return "NaN"
    if math.isinf(f):
        return "+Inf" if f > 0 else "-Inf"
    return repr(f) if f != int(f) or abs(f) >= 1e15 else str(int(f))


def _num(v):
    if v is None or isinstance(v, str):
        try:
            return None if v is None else float(v)
        except ValueError:
            return None
    return v


class Exposition:
    def __init__(self):
        self.fam = {}       # name → (type, help, [lines]) in insertion order

    def family(self, name, typ, help_):
        if not _NAME.match(name):
            raise ValueError(f"bad metric name {name!r}")
        self.fam.setdefault(name, (typ, help_, []))

    def sample(self, name, labels, value):
        value = _num(value)
        if value is None:
            return
        for k in labels:
            if not _LABEL.match(k) or k.startswith("__"):
                raise ValueError(f"bad label name {k!r}")
        lab = ",".join(f'{k}="{esc_label(v)}"' for k, v in labels.items())
        self.fam[name][2].append(f"{name}{{{lab}}} {fmt_value(value)}" if lab else f"{name} {fmt_value(value)}")

    def text(self):
        out = []
        for name, (typ, help_, lines) in self.fam.items():
            if not lines:
                continue
            out += [f"# HELP {name} {esc_help(help_)}", f"# TYPE {name} {typ}", *lines]
        return "\n".join(out) + "\n" if out else ""


def render(devices):
    x = Exposition()
    for name, typ, _, help_ in PORT_FAMILIES:
        x.family(name, typ, help_)
    x.family("netmgmt_poe_budget_watts", "gauge", "PoE power budget of the device, in watts.")
    x.family("netmgmt_poe_used_watts", "gauge", "PoE power the device delivers in total, in watts.")
    x.family("netmgmt_device_up", "gauge", "Whether the device answered its last read (1) or not (0).")
    for name, typ, _, help_ in DEVICE_FAMILIES:
        x.family(name, typ, help_)
    x.family("netmgmt_device_info", "gauge", "Device identity; the value is always 1.")
    for d in sorted(devices or [], key=lambda d: str(d.get("id"))):
        dev = str(d.get("id") or "")
        m, inv, labels = d.get("metrics") or {}, d.get("inventory") or {}, d.get("labels") or {}
        x.sample("netmgmt_device_up", {"device": dev}, bool(d.get("up")))
        for p in m.get("ports") or []:
            lab = {"device": dev, "port": str(p.get("port")), "label": labels.get(str(p.get("port"))) or ""}
            for name, _, key, _ in PORT_FAMILIES:
                x.sample(name, lab, p.get(key))
        dm = m.get("device") or {}
        for name, _, key, _ in DEVICE_FAMILIES:
            x.sample(name, {"device": dev}, dm.get(key))
        poe = inv.get("poe") or {}
        x.sample("netmgmt_poe_budget_watts", {"device": dev}, poe.get("budget_w"))
        x.sample("netmgmt_poe_used_watts", {"device": dev}, poe.get("used_w"))
        if inv:
            x.sample("netmgmt_device_info", {"device": dev, "vendor": inv.get("vendor") or "", "model": inv.get("model") or "",
                                             "firmware": inv.get("firmware") or "", "serial": inv.get("serial") or ""}, 1)
    return x.text()


CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"

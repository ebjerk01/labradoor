"""Prometheus exposition of the drivers' metrics() + inventory() (sdk/python/labswitch/metrics.py), checked line by
line against the text format: HELP/TYPE once per family, samples together, label escaping, unknowns left out."""
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "sdk", "python"))
from labswitch import metrics  # noqa: E402
from labswitch.drivers import hp1810g, routeros, sg300  # noqa: E402
from labswitch.fixtures import ReplayCli, ReplayRest, ReplaySnmp, ReplayWeb  # noqa: E402

FIX = os.path.join(HERE, "fixtures")
SAMPLE = re.compile(r'^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{(?:[a-zA-Z_][a-zA-Z0-9_]*="(?:[^"\\\n]|\\[\\"n])*"(?:,(?=[a-zA-Z_]))?)*\})? '
                    r'(-?[0-9.]+(?:e[+-]?\d+)?|NaN|[+-]Inf)$')


def parse(text):
    """A strict reader of the 0.0.4 text format → ({family: type}, [(name, {labels}, value)]); fails on anything odd."""
    types, helps, samples, order = {}, {}, [], []
    for line in text.rstrip("\n").split("\n"):
        if line.startswith("# HELP "):
            name = line.split()[2]
            assert name not in helps, f"HELP twice: {name}"
            helps[name] = line
        elif line.startswith("# TYPE "):
            _, _, name, typ = line.split()
            assert name not in types, f"TYPE twice: {name}"
            assert typ in ("counter", "gauge"), typ
            types[name] = typ
            order.append(name)
        else:
            m = SAMPLE.match(line)
            assert m, f"bad sample line: {line!r}"
            name = m.group(1)
            assert order and order[-1] == name, f"{name} sample outside its family block"
            labels = dict((k, re.sub(r"\\(.)", lambda x: {"n": "\n"}.get(x.group(1), x.group(1)), v))
                          for k, v in re.findall(r'([a-zA-Z_][a-zA-Z0-9_]*)="((?:[^"\\]|\\.)*)"', m.group(2) or ""))
            samples.append((name, labels, m.group(3)))
    assert set(helps) == set(types)
    return types, samples


def three():
    core = routeros.RouterOS(rest=ReplayRest(os.path.join(FIX, "routeros")))
    desk = hp1810g.HP1810G(web=hp1810g.HPWeb("http://192.0.2.28", opener=ReplayWeb(os.path.join(FIX, "hp1810g"))),
                           snmp=ReplaySnmp(os.path.join(FIX, "hp1810g")))
    sg = sg300.SG300(cli=ReplayCli(os.path.join(FIX, "sg300")))
    return [{"id": "core", "up": True, "metrics": core.metrics(), "inventory": core.inventory(),
             "labels": {"ether3": 'AP "office"\nback\\slash'}},
            {"id": "desk", "up": True, "metrics": desk.metrics(), "inventory": desk.inventory()},
            {"id": "sg", "up": True, "metrics": sg.metrics(), "inventory": sg.inventory()},
            {"id": "gone", "up": False, "metrics": None, "inventory": None, "error": "timeout"}]


class Exposition(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = metrics.render(three())
        cls.types, cls.samples = parse(cls.text)

    def get(self, name, **labels):
        return [v for n, lab, v in self.samples if n == name and all(lab.get(k) == x for k, x in labels.items())]

    def test_families_and_types(self):
        want = {"netmgmt_port_rx_bytes_total": "counter", "netmgmt_port_tx_bytes_total": "counter",
                "netmgmt_port_rx_errors_total": "counter", "netmgmt_port_tx_errors_total": "counter",
                "netmgmt_port_rx_discards_total": "counter", "netmgmt_port_tx_discards_total": "counter",
                "netmgmt_port_up": "gauge", "netmgmt_port_speed_mbps": "gauge", "netmgmt_poe_watts": "gauge",
                "netmgmt_poe_budget_watts": "gauge", "netmgmt_poe_used_watts": "gauge", "netmgmt_device_up": "gauge",
                "netmgmt_device_cpu_percent": "gauge", "netmgmt_device_temp_celsius": "gauge",
                "netmgmt_device_uptime_seconds": "gauge", "netmgmt_device_memory_used_bytes": "gauge",
                "netmgmt_device_memory_total_bytes": "gauge", "netmgmt_device_info": "gauge"}
        self.assertEqual(self.types, want)
        self.assertTrue(self.text.endswith("\n"))

    def test_values(self):
        self.assertEqual(self.get("netmgmt_port_rx_bytes_total", device="core", port="ether1"), ["977002931"])
        self.assertEqual(self.get("netmgmt_port_rx_bytes_total", device="desk", port="2"), ["162222222222"])
        self.assertEqual(self.get("netmgmt_port_up", device="core", port="ether6"), ["0"])
        self.assertEqual(self.get("netmgmt_port_speed_mbps", device="sg", port="gi3"), ["100"])
        self.assertEqual(self.get("netmgmt_poe_watts", device="core", port="ether3"), ["6.8"])
        self.assertEqual(self.get("netmgmt_poe_used_watts", device="sg"), ["11"])
        self.assertEqual(self.get("netmgmt_poe_budget_watts", device="sg"), ["62"])
        self.assertEqual(self.get("netmgmt_device_temp_celsius", device="core"), ["41"])
        self.assertEqual(self.get("netmgmt_device_up", device="gone"), ["0"])
        self.assertEqual(self.get("netmgmt_device_up", device="core"), ["1"])
        info = [lab for n, lab, v in self.samples if n == "netmgmt_device_info" and lab["device"] == "sg"]
        self.assertEqual(info, [{"device": "sg", "vendor": "Cisco", "model": "SG300-10PP-K9", "firmware": "1.4.11.5",
                                 "serial": "PSZ00000000"}])

    def test_unknown_is_left_out(self):
        self.assertEqual(self.get("netmgmt_poe_watts", device="desk"), [])              # the 1810G has no PoE
        self.assertEqual(self.get("netmgmt_device_cpu_percent", device="desk"), [])
        self.assertEqual(self.get("netmgmt_port_rx_discards_total", device="sg"), [])
        self.assertEqual(self.get("netmgmt_poe_watts", device="core", port="sfp-sfpplus1"), [])
        self.assertEqual([n for n, lab, _ in self.samples if lab.get("device") == "gone"], ["netmgmt_device_up"])

    def test_label_escaping(self):
        raw = [line for line in self.text.split("\n") if 'port="ether3"' in line][0]
        self.assertIn(r'label="AP \"office\"\nback\\slash"', raw)
        self.assertEqual(self.get("netmgmt_port_up", device="core", port="ether3", label='AP "office"\nback\\slash'), ["1"])
        self.assertEqual(metrics.esc_label('a"b\\c\nd'), 'a\\"b\\\\c\\nd')
        self.assertEqual(metrics.esc_help("a\\b\nc"), "a\\\\b\\nc")

    def test_formatting_and_guards(self):
        self.assertEqual([metrics.fmt_value(v) for v in (True, 3, 2.0, 2.5, float("nan"), float("inf"), -float("inf"), 1e20)],
                         ["1", "3", "2", "2.5", "NaN", "+Inf", "-Inf", "1e+20"])
        x = metrics.Exposition()
        with self.assertRaises(ValueError):
            x.family("bad-name", "gauge", "h")
        x.family("ok_name", "gauge", "h")
        with self.assertRaises(ValueError):
            x.sample("ok_name", {"bad-label": "v"}, 1)
        x.sample("ok_name", {}, "not a number")
        self.assertEqual(x.text(), "")                                # empty families are not written
        self.assertEqual(metrics.render([]), "")
        self.assertEqual(metrics.CONTENT_TYPE, "text/plain; version=0.0.4; charset=utf-8")


if __name__ == "__main__":
    unittest.main()

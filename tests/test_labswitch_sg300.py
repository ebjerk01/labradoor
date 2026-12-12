"""The Cisco SG300 driver (sdk/python/labswitch/drivers/sg300.py) against REPRESENTATIVE CLI output in
tests/fixtures/sg300/ (laid out after the Sx300 CLI guide 1.4, not recorded from the owner's unit: the driver is
untested against hardware). Covers the parsers → the common model, caps, commands_for per field, error detection,
the ssh transport's expect loop (with a fake `ssh` program) and an Engine round trip with a fake Cli."""
import os
import re
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "sdk", "python"))
from labswitch import Engine, Refused, normalize_changes, plan_steps  # noqa: E402
from labswitch.drivers import sg300  # noqa: E402
from labswitch.drivers.base import DriverError  # noqa: E402
from labswitch.model import ChangeError  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures", "sg300")


def load(name):
    """A fixture without its '# ' header."""
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        lines = f.read().split("\n")
    while lines and lines[0].startswith("# "):
        lines.pop(0)
    return "\n".join(lines)


def fixture_for(cmd):
    return load(cmd.replace(" ", "_") + ".txt")


class FakeCli(sg300.Cli):
    """A switch made of the fixtures: echoes each line after its prompt like the real session, answers show commands
    from the fixture files, and makes description / shutdown / hostname changes visible to the next read."""

    def __init__(self, fail=None):
        self.host, self.texts, self.sent, self.fail = "switch-a", {}, [], fail or {}

    def text(self, cmd):
        if cmd not in self.texts:
            try:
                self.texts[cmd] = fixture_for(cmd)
            except FileNotFoundError:
                return "% Unrecognized command"
        return self.texts[cmd]

    def _port_line(self, cmd, port, fn):
        t = self.text(cmd)
        self.texts[cmd] = re.sub(r"^%s(\s.*)?$" % port, lambda m: fn(m.group(0)), t, flags=re.M)

    def run(self, lines):
        self.sent.append(list(lines))
        out, mode, iface = [], "", None
        for line in (*sg300.PREAMBLE, *lines, "exit"):
            out.append(f"{self.host}{mode}#{line}")
            err = next((e for k, e in self.fail.items() if line.startswith(k)), None)
            if err:
                out.append(err)
                continue
            if line.startswith("show "):
                out.append(self.text(line))
            elif line == "configure":
                mode = "(config)"
            elif line.startswith("interface "):
                mode, iface = "(config-if)", line.split()[1]
            elif line == "exit" and mode == "(config-if)":
                mode, iface = "(config)", None
            elif line == "end":
                mode, iface = "", None
            elif line.startswith("hostname "):
                self.host = line.split()[1]
                self.texts["show system"] = re.sub(r"(?m)^(System Name:\s+)\S+", lambda m: m.group(1) + self.host,
                                                   self.text("show system"))
            elif iface and (line.startswith("description ") or line == "no description"):
                d = line[len("description "):].strip('"') if line.startswith("description ") else ""
                self._port_line("show interfaces description", iface, lambda _: f"{iface:<10}{d}".rstrip())
            elif iface and line in ("shutdown", "no shutdown"):
                st = "Down" if line == "shutdown" else "Up"
                self._port_line("show interfaces configuration", iface,
                                lambda row: re.sub(r"^((?:\S+\s+){6})(Up|Down)", lambda m: m.group(1) + st, row))
        return "\r\n".join(out) + "\r\n"


def state_and_driver(fail=None):
    cli = FakeCli(fail)
    d = sg300.SG300(cli=cli, sleep=lambda s: None)
    return d.read(), d, cli


def steps(state, changes, driver=None):
    d = driver or sg300.SG300(cli=FakeCli())
    return plan_steps(state, normalize_changes(changes, d.caps(), state))


class TestParsers(unittest.TestCase):
    def test_version_system_inventory(self):
        self.assertEqual(sg300.parse_version(load("show_version.txt")), {"SW": "1.4.11.5", "Boot": "1.3.5.06", "HW": "V02"})
        s = sg300.parse_system(load("show_system.txt"))
        self.assertEqual((s["name"], s["location"], s["contact"]), ("switch-a", "rack", ""))
        self.assertEqual(s["uptime"], ((3 * 24 + 2) * 60 + 27) * 60 + 46)
        self.assertEqual((s["mac"], s["model"]), ("00:00:5e:00:53:01", "SG300-10PP"))
        self.assertEqual(sg300.parse_inventory(load("show_inventory.txt")), {"PID": "SG300-10PP-K9", "VID": "V02", "SN": "PSZ00000000"})

    def test_interface_tables(self):
        st = sg300.parse_interfaces_status(load("show_interfaces_status.txt"))
        self.assertEqual(sorted(st, key=sg300._num), [f"gi{i}" for i in range(1, 11)])   # Po rows left out
        self.assertEqual((st["gi3"]["speed"], st["gi3"]["state"]), ("100", "Up"))
        self.assertEqual((st["gi4"]["speed"], st["gi4"]["state"]), ("--", "Down"))
        cf = sg300.parse_interfaces_configuration(load("show_interfaces_configuration.txt"))
        self.assertEqual((cf["gi5"]["neg"], cf["gi5"]["speed"], cf["gi6"]["state"]), ("Disabled", "100", "Down"))
        de = sg300.parse_interfaces_description(load("show_interfaces_description.txt"))
        self.assertEqual((de["gi1"], de["gi3"], de["gi4"]), ("uplink to core", "camera #1", ""))
        with self.assertRaises(DriverError):
            sg300.parse_interfaces_status("% Unrecognized command")

    def test_vlans(self):
        v = sg300.parse_vlans(load("show_vlan.txt"))     # the wrapped 'Po1-8' continuation line is no VLAN
        self.assertEqual([(x["id"], x["name"], x["createdBy"]) for x in v], [(1, "1", "D"), (10, "office", "S"), (20, "lab", "S")])

    def test_switchport(self):
        t = sg300.parse_switchport(load("show_interfaces_switchport_gi1.txt"))
        self.assertEqual(t, {"mode": "trunk", "pvid": 1, "untagged": [1], "tagged": [10, 20], "dynamic": []})
        g = sg300.parse_switchport(load("show_interfaces_switchport_gi5.txt"))
        self.assertEqual((g["mode"], g["pvid"], g["untagged"], g["tagged"]), ("general", 20, [20], [10]))
        # the guide's general-mode spelling (PVID:, 'Port gi1 is member in:', no type column) and a GVRP member
        guide = ("Port gi1:\nPort mode: General\nIngress Filtering: Enabled\nAcceptable Frame Type: admitAll\n"
                 "PVID: 4095 (discard vlan)\nGVRP status: Enabled\nPort gi1 is member in:\nVLAN Name         Egress Rule Type\n"
                 "---- ---------    ----------- -----\n  8  Office       untagged\n 91  IP Telephony tagged      G\n")
        self.assertEqual(sg300.parse_switchport(guide), {"mode": "general", "pvid": 4095, "untagged": [8], "tagged": [91], "dynamic": [91]})

    def test_power_and_macs(self):
        unit, ports = sg300.parse_power_inline(load("show_power_inline.txt"))
        self.assertEqual(unit, {"budget": 62.0, "used": 11.0})
        self.assertEqual(sorted(ports, key=sg300._num), [f"gi{i}" for i in range(1, 9)])   # gi9/gi10: no PoE
        self.assertEqual(ports["gi2"], {"admin": "auto", "status": "on", "priority": "high", "class": "class4", "device": "ap office"})
        self.assertEqual((ports["gi6"]["admin"], ports["gi6"]["status"]), ("never", "off"))
        macs = sg300.parse_mac_table(load("show_mac_address-table.txt"))
        self.assertEqual(len(macs), 5)   # the 'self' entry on port 0 is left out
        self.assertEqual(macs[0], {"mac": "00:00:5e:00:53:10", "port": "gi1", "vlan": 1, "type": "dynamic"})


class TestModel(unittest.TestCase):
    def test_read(self):
        st, d, cli = state_and_driver()
        self.assertEqual(len(cli.sent), 2)          # first read: a second session for the switchport details
        dev = st["device"]
        self.assertEqual((dev["driver"], dev["vendor"], dev["model"], dev["firmware"], dev["name"]),
                         ("sg300", "Cisco", "SG300-10PP-K9", "1.4.11.5", "switch-a"))
        self.assertEqual((dev["poeBudgetW"], dev["poeUsedW"], dev["serial"]), (62.0, 11.0, "PSZ00000000"))
        P = {p["id"]: p for p in st["ports"]}
        self.assertEqual([p["id"] for p in st["ports"]], [f"gi{i}" for i in range(1, 11)])
        self.assertEqual({k: P["gi1"][k] for k in ("mode", "pvid", "untagged", "tagged", "up", "speed", "duplex", "speedSetting")},
                         {"mode": "trunk", "pvid": 1, "untagged": [1], "tagged": [10, 20], "up": True, "speed": 1000,
                          "duplex": "full", "speedSetting": "auto"})
        self.assertEqual((P["gi5"]["mode"], P["gi5"]["speedSetting"], P["gi5"]["speed"]), ("hybrid", "100-full", 100))
        self.assertEqual((P["gi4"]["up"], P["gi4"]["speed"], P["gi4"]["duplex"]), (False, 0, None))
        self.assertFalse(P["gi6"]["enabled"])
        self.assertEqual(P["gi6"]["poe"]["setting"], "off")
        self.assertEqual(P["gi2"]["poe"], {"setting": "on", "status": "on", "watts": None})
        self.assertIsNone(P["gi9"]["poe"])
        V = {v["id"]: v for v in st["vlans"]}
        self.assertEqual((V[10]["untagged"], V[10]["tagged"]), (["gi2", "gi3"], ["gi1", "gi5"]))
        self.assertEqual(V[1]["untagged"], ["gi1", "gi4", "gi6", "gi7", "gi8", "gi9", "gi10"])
        self.assertTrue(st["vlanFiltering"])
        self.assertIn({"mac": "00:00:5e:00:53:30", "port": "gi5", "vlan": 20}, st["macs"])
        d.read()
        self.assertEqual(len(cli.sent), 3)          # later reads: one session
        self.assertEqual(cli.sent[0][0], "show version")

    def test_optional_command_missing(self):
        cli = FakeCli(fail={"show inventory": "% Unrecognized command"})
        st = sg300.SG300(cli=cli).read()
        self.assertEqual(st["device"]["model"], "SG300-10PP")      # from show system instead
        with self.assertRaises(DriverError):
            sg300.SG300(cli=FakeCli(fail={"show vlan": "% Unrecognized command"})).read()

    def test_caps(self):
        c = sg300.SG300(cli=FakeCli()).caps()
        self.assertEqual(c["port"], {"enabled": True, "description": 64, "speed": ["auto", "10-half", "10-full", "100-half", "100-full"],
                                     "flowControl": [], "poe": ["on", "off"], "pvid": True, "vlans": True})
        self.assertEqual((c["poeCycle"], c["system"], c["rollback"], c["save"]), (True, ["name"], "connector", "explicit"))


class TestCommands(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.state, cls.d, _ = state_and_driver()

    def cmds(self, *changes):
        return sg300.commands_for(steps(self.state, list(changes)), self.state)

    def port(self, pid, **st):
        return {"op": "port", "port": pid, "set": st}

    def test_port_fields(self):
        self.assertEqual(self.cmds(self.port("gi4", enabled=False)), ["configure", "interface gi4", "shutdown", "exit", "end"])
        self.assertEqual(self.cmds(self.port("gi6", enabled=True))[2], "no shutdown")
        self.assertEqual(self.cmds(self.port("gi4", description="new ap"))[2], 'description "new ap"')
        self.assertEqual(self.cmds(self.port("gi2", description=""))[2], "no description")
        self.assertEqual(self.cmds(self.port("gi4", speed="100-full"))[2:5], ["speed 100", "duplex full", "no negotiation"])
        self.assertEqual(self.cmds(self.port("gi5", speed="auto"))[2], "negotiation")
        self.assertEqual(self.cmds(self.port("gi2", poe="off"))[2], "power inline never")
        self.assertEqual(self.cmds(self.port("gi6", poe="on"))[2], "power inline auto")
        self.assertEqual(self.cmds({"op": "system", "set": {"name": "switch-b"}}), ["configure", "hostname switch-b", "end"])
        self.assertEqual(self.cmds(self.port("gi4", enabled=True)), [])       # already so: no steps, no session
        two = self.cmds(self.port("gi4", description="x", enabled=False), self.port("gi7", poe="off"))
        self.assertEqual(two, ["configure", "interface gi4", 'description "x"', "shutdown", "exit",
                               "interface gi7", "power inline never", "exit", "end"])

    def test_unsupported(self):
        with self.assertRaises(ChangeError):
            steps(self.state, [self.port("gi4", speed="1000-full")])          # not in caps
        with self.assertRaises(ChangeError):
            steps(self.state, [self.port("gi9", poe="off")])                  # combo port: no PoE
        with self.assertRaises(ChangeError):
            sg300.commands_for([{"op": "port", "target": "gi4", "field": "speed", "before": "auto", "after": "1000-full"}], self.state)

    def test_vlans_access_and_trunk(self):
        vl = lambda **k: self.cmds(self.port(**k))[2:-2]  # noqa: E731
        self.assertEqual(vl(pid="gi2", pvid=20, untagged=[20]), ["switchport access vlan 20"])
        self.assertEqual(vl(pid="gi1", tagged=[10]), ["switchport trunk allowed vlan remove 20"])
        self.assertEqual(vl(pid="gi1", pvid=10, untagged=[10], tagged=[20]),
                         ["switchport trunk allowed vlan remove 10", "switchport trunk native vlan 10"])
        # an access port that gets a tagged VLAN becomes a trunk
        self.assertEqual(vl(pid="gi2", tagged=[20]),
                         ["switchport mode trunk", "switchport trunk native vlan 10", "switchport trunk allowed vlan add 20"])
        # a trunk left with one untagged VLAN = its PVID stays a trunk (no needless mode change)
        self.assertEqual(vl(pid="gi1", tagged=[]), ["switchport trunk allowed vlan remove 10,20"])

    def test_vlans_general(self):
        vl = lambda **k: self.cmds(self.port(**k))[2:-2]  # noqa: E731
        self.assertEqual(vl(pid="gi5", untagged=[10, 20], tagged=[]),
                         ["switchport general allowed vlan remove 10", "switchport general allowed vlan add 10 untagged"])
        self.assertEqual(vl(pid="gi5", pvid=10), ["switchport general pvid 10"])
        # PVID alone on an access port: the untagged VLAN stays, so it has to become a general port
        self.assertEqual(vl(pid="gi4", pvid=10), ["switchport mode general", "switchport general pvid 10"])
        # no untagged VLAN at all: general
        self.assertEqual(vl(pid="gi4", untagged=[], tagged=[10, 20]),
                         ["switchport mode general", "switchport general allowed vlan remove 1",
                          "switchport general allowed vlan add 10,20 tagged"])

    def test_helpers(self):
        self.assertEqual(sg300.vlan_list([20, 10, 21, 22, 30]), "10,20-22,30")
        off, on = sg300.poe_cycle_commands("gi2")
        self.assertEqual((off[2], on[2]), ("power inline never", "power inline auto"))
        self.assertEqual(sg300.commands_for(steps(self.state, [{"op": "poe-cycle", "port": "gi2"}]), self.state), [])


class TestCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.state, cls.d, _ = state_and_driver()

    def check(self, *changes):
        return self.d.check(steps(self.state, list(changes), self.d), self.state)

    def test_refused(self):
        for bad in ('say "hi"', "what?", "back\\slash", "café"):
            with self.assertRaises(ChangeError, msg=bad):
                self.check({"op": "port", "port": "gi4", "set": {"description": bad}})
        for bad in ("1sw", "sw_a", "sw-", "a" * 59):
            with self.assertRaises(ChangeError, msg=bad):
                self.check({"op": "system", "set": {"name": bad}})
        with self.assertRaisesRegex(ChangeError, "VLAN 30 is not created"):
            self.check({"op": "port", "port": "gi1", "set": {"tagged": [10, 20, 30]}})
        with self.assertRaisesRegex(ChangeError, "VLAN 99"):
            self.check({"op": "port", "port": "gi2", "set": {"pvid": 99, "untagged": [99]}})

    def test_accepted(self):
        self.assertIsNone(self.check({"op": "port", "port": "gi4", "set": {"description": "rack #2 (left)", "enabled": False}}))
        self.assertIsNone(self.check({"op": "system", "set": {"name": "switch-b2"}}))
        self.assertIsNone(self.check({"op": "port", "port": "gi2", "set": {"tagged": [20]}}))


class TestErrors(unittest.TestCase):
    def test_cli_errors(self):
        t = ("switch-a#configure\nswitch-a(config)#interface gi4\nswitch-a(config-if)#speed 1000\n% bad parameter value\n"
             "11-Dec-2026 10:00:00 %LINK-W-Down:  gi4\n%LINK-I-Up:  gi4\nswitch-a(config-if)#end\nswitch-a#")
        self.assertEqual(sg300.cli_errors(t), ["speed 1000: % bad parameter value"])
        self.assertEqual(sg300.cli_errors(load("copy_running-config_startup-config.txt")), [])
        # a firmware without `terminal width` must not fail every session
        st, d, _ = state_and_driver(fail={"terminal width": "% Unrecognized command"})
        d.apply(steps(st, [{"op": "port", "port": "gi4", "set": {"enabled": False}}]), st)

    def test_split(self):
        t = "banner\r\nswitch-a#terminal datadump\r\nswitch-a#show vlan\r\nx\r\nswitch-a#show system\r\n\x1b[0my\r\nswitch-a#exit\r\n"
        self.assertEqual(sg300.split_transcript(t, ["show vlan", "show system"]), {"show vlan": "x", "show system": "y"})
        with self.assertRaisesRegex(DriverError, "no CLI prompt"):
            sg300.split_transcript("User Name:", ["show vlan"])
        with self.assertRaisesRegex(DriverError, "no answer"):
            sg300.split_transcript("sw#terminal datadump\nsw#exit", ["show vlan"])

    def test_apply_error_and_cut_session(self):
        st, d, _ = state_and_driver(fail={"speed": "% bad parameter value"})
        with self.assertRaisesRegex(DriverError, "speed 100: % bad parameter value"):
            d.apply(steps(st, [{"op": "port", "port": "gi4", "set": {"speed": "100-full"}}]), st)

        class Cut(FakeCli):
            def run(self, lines):
                return super().run(lines).split("interface gi4")[0]     # the session dies mid-way
        d = sg300.SG300(cli=Cut())
        st = d.read()
        with self.assertRaisesRegex(DriverError, "ended before"):
            d.apply(steps(st, [{"op": "port", "port": "gi4", "set": {"enabled": False}}]), st)

    def test_save(self):
        class Saver(sg300.Cli):
            def __init__(self, text):
                self.textout, self.sent = text, []

            def run(self, lines):
                self.sent.append(lines)
                return self.textout
        s = Saver(load("copy_running-config_startup-config.txt"))
        sg300.SG300(cli=s).save()
        self.assertEqual(s.sent, [["copy running-config startup-config", "Y"]])
        with self.assertRaisesRegex(DriverError, "saving the configuration failed: .*% Flash is busy"):
            sg300.SG300(cli=Saver("sw#copy running-config startup-config\n% Flash is busy\nsw#")).save()

    def test_export_and_poe_cycle(self):
        st, d, cli = state_and_driver()
        self.assertIn("interface gi5", d.export_config())
        slept = []
        d.sleep = slept.append
        d.apply(steps(st, [{"op": "poe-cycle", "port": "gi2"}]), st)
        self.assertEqual(cli.sent[-2][2:], ["power inline never", "end"])
        self.assertEqual(cli.sent[-1][2:], ["power inline auto", "end"])
        self.assertEqual(slept, [sg300.POE_OFF_S])


FAKE_SSH = r'''
import sys
args = sys.argv[1:]
if args[args.index("-l") + 1] == "denied":
    sys.stderr.write("labuser@host: Permission denied (publickey).\r\n"); sys.exit(255)
w = lambda s: (sys.stdout.write(s), sys.stdout.flush())
w("\r\nswitch-a#")
while True:
    line = sys.stdin.readline()
    if not line:
        sys.exit(0)
    line = line.strip()
    w(line + "\r\n")
    if line == "exit":
        sys.exit(0)
    if line == "show version":
        w("SW version    1.4.11.5 ( date  08-Apr-2020 time  13:49:34 )\r\n")
    elif line == "copy running-config startup-config":
        w("Overwrite file [startup-config].... (Y/N)[N] ?")
        ans = sys.stdin.readline().strip()
        w(ans + "\r\n" + ("Copy succeeded\r\n" if ans == "Y" else "Copy aborted\r\n"))
    w("switch-a#")
'''


class TestSSHCli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.script = os.path.join(self.tmp.name, "fake_ssh.py")
        with open(self.script, "w", encoding="utf-8") as f:
            f.write(FAKE_SSH)

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, user="labradoor"):
        return sg300.SSHCli("switch.example", user, "/k/id_rsa", "/k/known_hosts", ssh=[sys.executable, "-I", self.script], timeout=20)

    def test_argv_and_session(self):
        c = self.cli()
        a = c.argv()
        for want in ("BatchMode=yes", "StrictHostKeyChecking=yes", "UserKnownHostsFile=/k/known_hosts", "IdentitiesOnly=yes"):
            self.assertIn(want, a)
        self.assertEqual(a[-3:], ["labradoor", "--", "switch.example"])
        d = sg300.SG300(cli=c)
        self.assertEqual(d.firmware()["current"], "1.4.11.5")
        d.save()        # the Y/N question is waited for and answered

    def test_refusals(self):
        with self.assertRaisesRegex(DriverError, "Permission denied"):
            self.cli("denied").run(["show version"])
        with self.assertRaises(DriverError):
            sg300.SSHCli("-oProxyCommand=x", "u", "/k/i", "/k/kh")
        with self.assertRaises(DriverError):
            sg300.SSHCli("h", "u", "", "/k/kh")


class TestEngine(unittest.TestCase):
    def engine(self, fail=None):
        cli = FakeCli(fail)
        d = sg300.SG300(cli=cli, sleep=lambda s: None)
        return Engine("sg300", d, settings=lambda: {"critical_ports": ["gi1"], "protect_vlans": True}), cli

    def test_round_trip_critical_port(self):
        eng, cli = self.engine()
        body = {"changes": [{"op": "port", "port": "gi1", "set": {"description": "uplink to mikrotik"}}]}
        p = eng.plan(body)
        self.assertEqual((p["ack"], p["save"], p["rollback"]["mode"]), ("gi1", "explicit", "connector"))
        self.assertEqual(p["steps"][0]["text"], 'gi1 description uplink to core → uplink to mikrotik')
        with self.assertRaises(Refused) as e:
            eng.apply({**body, "hash": p["hash"]}, {"u": "owner", "r": "owner"})
        self.assertEqual(e.exception.code, 428)
        with self.assertRaises(Refused) as e:
            eng.apply({**body, "hash": "0" * 16, "ack": "gi1"}, {"u": "owner", "r": "owner"})
        self.assertEqual(e.exception.code, 409)
        entry, audit = eng.apply({**body, "hash": p["hash"], "ack": "gi1"}, {"u": "owner", "r": "owner"})
        self.assertEqual(entry["status"], "applied")
        self.assertIn('description "uplink to mikrotik"', [x for s in cli.sent for x in s])
        self.assertEqual(next(x for x in eng.read()["ports"] if x["id"] == "gi1")["description"], "uplink to mikrotik")
        self.assertIn("gi1 description", audit)

    def test_shutdown_and_failure(self):
        eng, cli = self.engine()
        body = {"changes": [{"op": "port", "port": "gi4", "set": {"enabled": False}}], "rollback": 0}
        p = eng.plan(body)
        self.assertIsNone(p["ack"])
        entry, _ = eng.apply({**body, "hash": p["hash"]}, {"u": "owner", "r": "owner"})
        self.assertEqual(entry["status"], "applied")
        self.assertFalse(next(x for x in eng.read()["ports"] if x["id"] == "gi4")["enabled"])

        eng, cli = self.engine(fail={"speed": "% bad parameter value"})
        body = {"changes": [{"op": "port", "port": "gi4", "set": {"speed": "100-full"}}], "rollback": 0}
        p = eng.plan(body)
        with self.assertRaises(Refused) as e:
            eng.apply({**body, "hash": p["hash"]}, {"u": "owner", "r": "owner"})
        self.assertEqual(e.exception.code, 502)
        self.assertEqual(e.exception.extra["change"]["status"], "failed")

    def test_preview_refusal(self):
        eng, _ = self.engine()
        with self.assertRaises(Refused) as e:
            eng.plan({"changes": [{"op": "port", "port": "gi2", "set": {"description": 'a "quoted" one'}}]})
        self.assertEqual(e.exception.code, 400)


if __name__ == "__main__":
    unittest.main()

"""Tests for the mikrotik connector: read pass-through limits, the switch API wiring, the audit header.
Run: python3 -m unittest discover -s connectors/mikrotik"""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "..", "sdk", "python"))
os.environ.setdefault("LAB_KEY_FILE", "/nonexistent")
import connector as c  # noqa: E402


class FakeRest:
    def __init__(self):
        self.calls = []
        self.ifs = [{".id": "*1", "name": "ether1", "type": "ether", "running": "false", "disabled": "false", "comment": ""}]
        self.eth = [{".id": "*1", "name": "ether1", "auto-negotiation": "true", "rx-flow-control": "off", "tx-flow-control": "off"}]

    def raw(self, method, path, query="", body=None):
        self.calls.append((method, path, query, body))
        return 200, b'[{"name": "ether1"}]'

    def call(self, method, path, body=None, query=""):
        self.calls.append((method, path, query, body))
        if path == "/system/identity":
            return {"name": "sw"}
        if path == "/system/resource":
            return {"board-name": "x", "version": "7.19"}
        if path == "/interface":
            return self.ifs
        if path == "/interface/ethernet":
            return self.eth
        if method == "PATCH" and path == "/interface/ethernet/*1":
            self.ifs[0]["comment"] = body.get("comment", self.ifs[0]["comment"])
            return {}
        return []


class Connector(unittest.TestCase):
    def setUp(self):
        c.CONF.set({"id": "mikrotik", "ready": True, "values": {"url": "http://sw", "username": "u", "password": "p"},
                    "settings": {"critical_ports": ["ether1"]}})
        self.rest = FakeRest()
        c.STATE["rest"] = self.rest
        c.STATE["engines"]["main"].driver.rest = self.rest

    def test_reads_pass_through_writes_do_not(self):
        code, _, data = c.dispatch("GET", "/interface", ".proplist=name", b"", {"r": "admin"})
        self.assertEqual((code, self.rest.calls[-1][:3]), (200, ("GET", "/interface", ".proplist=name")))
        code, _, _ = c.dispatch("POST", "/interface/ethernet/monitor", "", b'{"numbers": "ether1", "once": ""}', {"r": "admin"})
        self.assertEqual(code, 200)
        for m, p in (("POST", "/interface/ethernet/poe/power-cycle"), ("PATCH", "/interface/ethernet/*1"), ("DELETE", "/ip/address/*1"),
                     ("POST", "/system/reboot")):
            self.assertIn(c.dispatch(m, p, "", b"{}", {"r": "owner"})[0], (403, 405), p)

    def test_switch_api_owner_write_with_audit_header_and_settings_guard(self):
        ch = [{"op": "port", "port": "ether1", "set": {"description": "x"}}]
        code, _, data = c.dispatch("POST", "/api/sw/devices/main/plan", "", json.dumps({"changes": ch}).encode(), {"r": "admin"})
        plan = json.loads(data)
        self.assertEqual((code, plan["ack"]), (200, "ether1"))   # critical_ports came from the module settings
        body = json.dumps({"changes": ch, "hash": plan["hash"], "ack": "ether1"}).encode()
        self.assertEqual(c.dispatch("POST", "/api/sw/devices/main/apply", "", body, {"r": "admin"})[0], 403)
        code, hdr, data = c.dispatch("POST", "/api/sw/devices/main/apply", "", body, {"u": "boss", "r": "owner"})
        self.assertEqual(code, 200, data)
        self.assertEqual(self.rest.ifs[0]["comment"], "x")
        hv = hdr["X-Lab-Audit"]
        hv.encode("ascii")    # a header must be latin-1; JSON keeps it ASCII
        self.assertIn('ether1 description "" → x', json.loads(hv))


if __name__ == "__main__":
    unittest.main()

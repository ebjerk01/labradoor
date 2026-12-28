"""A page asks for 100 things at once. Python's listen queue of 5 dropped most of them, and each one then waited for the
client's TCP retry (1, 3, 7 s).  Run: python3 -m unittest tests.test_listen_queue"""
import glob
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ListenQueue(unittest.TestCase):
    def test_every_server_sets_it(self):
        found = 0
        for d in ("gateway", "connectors", "modules", "sdk"):
            for p in glob.glob(os.path.join(ROOT, d, "**", "*.py"), recursive=True):
                with open(p, encoding="utf-8") as f:
                    src = f.read()
                for name, body in re.findall(r"^class (\w+)\(\w*ThreadingHTTPServer\):\n((?:[ \t]+.*\n|\n)+)", src, re.M):
                    found += 1
                    n = re.search(r"^\s+request_queue_size = (\d+)", body, re.M)
                    self.assertTrue(n and int(n.group(1)) >= 32, f"{os.path.relpath(p, ROOT)}: {name} needs request_queue_size (>= 32)")
        self.assertGreater(found, 1)


if __name__ == "__main__":
    unittest.main()

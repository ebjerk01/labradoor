"""Module key files: lab-admin keygen ignores the caller's umask, and an unreadable key is a clear 503 (GitHub #28).

Run:  python3 -m unittest discover -s tests"""
import argparse
import os
import shutil
import stat
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "gateway"))
sys.path.insert(0, os.path.join(ROOT, "sdk", "python"))

import lab_admin  # noqa: E402
from lab import config  # noqa: E402
from lab.proxy import Keys  # noqa: E402


class KeyFiles(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="labkeys-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_keygen_ignores_a_strict_umask(self):
        old = os.umask(0o077)
        try:
            with mock.patch.object(config, "KEYS_DIR", self.dir), mock.patch("builtins.print"):
                lab_admin.keygen(argparse.Namespace(id="demo", force=False))
        finally:
            os.umask(old)
        path = os.path.join(self.dir, "demo.key")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o640)
        self.assertEqual(len(bytes.fromhex(open(path).read().strip())), 32)

    @unittest.skipIf(os.geteuid() == 0, "root reads any file")
    def test_unreadable_key_says_why(self):
        path = os.path.join(self.dir, "demo.key")
        with open(path, "w") as f:
            f.write("ab" * 32 + "\n")
        os.chmod(path, 0o000)
        keys = Keys(self.dir)
        self.assertIsNone(keys.get("demo"))  # no unhandled PermissionError (was an HTTP 500)
        msg = keys.missing("demo")
        self.assertIn("can't read its key", msg)
        self.assertIn("chmod 640", msg)
        os.chmod(path, 0o640)
        os.utime(path, (1, 1))  # a new mtime: the cache looks again
        self.assertEqual(keys.get("demo"), b"\xab" * 32)
        self.assertEqual(keys.missing("demo"), "module demo has no key on this gateway")

    def test_missing_key_message(self):
        keys = Keys(self.dir)
        self.assertIsNone(keys.get("nope"))
        self.assertEqual(keys.missing("nope"), "module nope has no key on this gateway")

    def test_not_hex_is_not_a_crash(self):
        with open(os.path.join(self.dir, "bad.key"), "w") as f:
            f.write("not hex\n")
        keys = Keys(self.dir)
        self.assertIsNone(keys.get("bad"))
        self.assertIn("not a hex key", keys.missing("bad"))


class InstallerExitMessage(unittest.TestCase):
    """install.sh: after deploy/install.sh succeeded, an interruption must not read like a failed install (#31)."""

    def test_trap_knows_the_deploy_finished(self):
        src = open(os.path.join(ROOT, "install.sh"), encoding="utf-8").read()
        trap = src.index("trap on_exit EXIT")
        deployed = src.index("  DEPLOYED=1\n")
        questions = src.index("Trust modules published by the Labradoor project")
        self.assertLess(trap, deployed)
        self.assertLess(deployed, questions)
        self.assertIn("run the same install command again to finish", src)


if __name__ == "__main__":
    unittest.main()

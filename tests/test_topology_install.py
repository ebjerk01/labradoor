"""deploy/lab-topology: how install.sh installs the map's external part (deploy/topology.json -> /etc/lab/topology.json).

  * a fresh install, the empty placeholder or an example live map takes the release's map (example or real);
  * a real live map is NEVER replaced by a release's example (a public/dist release through the updater), whatever
    LAB_TOPOLOGY_UPDATE says;
  * a real live map is replaced by another real one only with LAB_TOPOLOGY_UPDATE=1, and the old one is kept as
    .bak-<time> (10 newest kept; other backups such as .bak-rename-… are left alone);
  * older public releases' examples (no "_example" marker, "_doc" text only) count as examples too;
  * install.sh calls it with the release file, the live path and the lab.env setting."""
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.join(ROOT, "deploy", "lab-topology")


def load_tool():
    loader = importlib.machinery.SourceFileLoader("lab_topology", TOOL)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


T = load_tool()
REAL = {"zones": [], "nodes": [{"id": "gw"}], "links": []}
REAL2 = {"zones": [], "nodes": [{"id": "gw"}, {"id": "sw"}], "links": [{"from": "gw", "to": "sw"}]}
EXAMPLE = {"_example": True, "zones": [], "nodes": [{"id": "gateway"}], "links": []}
OLD_EXAMPLE = {"_doc": "Example network/external topology (replace with your own)", "nodes": [{"id": "gateway"}]}
PLACEHOLDER = {"zones": [], "nodes": [], "links": []}


class Install(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.live = os.path.join(self.d, "etc", "topology.json")
        os.makedirs(os.path.dirname(self.live))
        self.inc = os.path.join(self.d, "release.json")

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, path, data):
        with open(path, "w") as f:
            json.dump(data, f)

    def live_data(self):
        return json.load(open(self.live))

    def backups(self):
        return sorted(f for f in os.listdir(os.path.dirname(self.live)) if ".bak-" in f)

    def run_it(self, inc, live=None, update=False, now=1_800_000_000):
        self.put(self.inc, inc)
        if live is not None:
            self.put(self.live, live)
        return T.install(self.inc, self.live, update, now=now)

    def test_fresh_public_install_gets_the_example(self):
        self.run_it(EXAMPLE)
        self.assertEqual(self.live_data(), EXAMPLE)
        self.assertEqual(self.backups(), [])

    def test_placeholder_takes_the_release_map_without_backup(self):
        for inc in (EXAMPLE, REAL):
            self.run_it(inc, PLACEHOLDER)
            self.assertEqual(self.live_data(), inc)
        self.assertEqual(self.backups(), [])   # an empty placeholder is not worth a backup

    def test_example_never_replaces_a_real_map(self):
        for update in (False, True):
            for ex in (EXAMPLE, OLD_EXAMPLE):
                msg = self.run_it(ex, REAL, update)
                self.assertEqual(self.live_data(), REAL, msg)
                self.assertIn("kept", msg)
        self.assertEqual(self.backups(), [])

    def test_real_map_replaced_only_with_update_and_backed_up(self):
        self.run_it(REAL2, REAL, update=False)
        self.assertEqual(self.live_data(), REAL)
        msg = self.run_it(REAL2, REAL, update=True)
        self.assertEqual(self.live_data(), REAL2)
        (bak,) = self.backups()
        self.assertRegex(bak, r"^topology\.json\.bak-\d{8}-\d{6}$")
        self.assertIn(bak, msg)
        self.assertEqual(json.load(open(os.path.join(os.path.dirname(self.live), bak))), REAL)

    def test_unchanged_map_is_not_rewritten_or_backed_up(self):
        self.assertEqual(self.run_it(REAL, REAL, update=True), "topology: unchanged")
        self.assertEqual(self.backups(), [])

    def test_real_map_replaces_an_example(self):
        self.run_it(REAL, EXAMPLE)
        self.assertEqual(self.live_data(), REAL)

    def test_broken_release_file_keeps_live_map(self):
        self.put(self.live, REAL)
        with open(self.inc, "w") as f:
            f.write("{not json")
        T.install(self.inc, self.live, True)
        self.assertEqual(self.live_data(), REAL)
        T.install(os.path.join(self.d, "absent.json"), self.live, True)
        self.assertEqual(self.live_data(), REAL)

    def test_backups_pruned_to_ten_and_foreign_backups_left(self):
        etc = os.path.dirname(self.live)
        open(os.path.join(etc, "topology.json.bak-rename-20261209"), "w").close()
        for i in range(12):
            self.run_it(REAL2 if i % 2 else REAL, None if i else REAL, update=True, now=1_800_000_000 + i * 60)
        own = [b for b in self.backups() if T.BAK.search(b)]
        self.assertEqual(len(own), T.KEEP)
        self.assertIn("topology.json.bak-rename-20261209", self.backups())

    def test_cli_and_planted_link_replaced_not_followed(self):
        target = os.path.join(self.d, "elsewhere.json")
        self.put(target, REAL)
        os.symlink(target, self.live)
        self.put(self.inc, REAL2)
        r = subprocess.run([sys.executable, "-I", TOOL, self.inc, self.live, "1"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.islink(self.live))
        self.assertEqual(self.live_data(), REAL2)
        self.assertEqual(json.load(open(target)), REAL)
        self.assertEqual(oct(os.stat(self.live).st_mode & 0o777), "0o640")


class InstallSh(unittest.TestCase):
    def test_install_sh_uses_the_tool(self):
        sh = open(os.path.join(ROOT, "deploy", "install.sh")).read()
        self.assertIn('lab-topology" "$SRC/deploy/topology.json" /etc/lab/topology.json "${LAB_TOPOLOGY_UPDATE:-0}"', sh)
        self.assertNotIn('install -o root -g lab -m 640 "$SRC/deploy/topology.json"', sh)


if __name__ == "__main__":
    unittest.main()

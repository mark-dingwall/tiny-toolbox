"""Tests for the shared modules, and for the commands finding them once installed."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO / "shared"))
import claude_paths
from load_script import load_script

TOOLS = ("cccp", "claude-mv", "prex")


class TestClaudePaths(unittest.TestCase):
    def test_punctuation(self):
        self.assertEqual(claude_paths.slugify("/Users/x/Documents/app.api_v2"), "-Users-x-Documents-app-api-v2")

    def test_non_ascii(self):
        self.assertEqual(claude_paths.slugify("/a/\u00e9x"), "-a--x")
        self.assertEqual(claude_paths.slugify("/a/\U0001F4C1x"), "-a---x")  # two UTF-16 units

    def test_length_cut(self):
        self.assertEqual(claude_paths.slugify("/" + "a" * 199), "-" + "a" * 199)  # exactly 200: not cut
        cut = claude_paths.slugify("/" + "a" * 200)
        self.assertTrue(cut.startswith("-" + "a" * 199 + "-"))
        self.assertEqual(claude_paths.raw_slug("/" + "a" * 200), "-" + "a" * 200)

    def test_long_path_matches_claude_code(self):
        # a folder name Claude Code 2.1.346 created for this path
        path = "/private/tmp/claude-501/s/069616968045/scratchpad/slugtest/" + "/".join(
            "segment-%02d-abcdefghij" % i for i in range(10))
        self.assertEqual(claude_paths.slugify(path), claude_paths.raw_slug(path)[:200] + "-6oyyzk")

    def test_js_string_hash(self):
        self.assertEqual(claude_paths.js_string_hash(""), 0)
        self.assertEqual(claude_paths.js_string_hash("hello"), 99162322)
        self.assertEqual(claude_paths.js_string_hash("polygenelubricants"), -(1 << 31))  # wraps to negative

    def test_base36(self):
        self.assertEqual([claude_paths.base36(n) for n in (0, 35, 36, 1 << 31)], ["0", "z", "10", "zik0zk"])


class TestCommands(unittest.TestCase):
    def test_tools_use_the_shared_rules(self):
        for tool in ("cccp", "claude-mv"):
            with self.subTest(tool):
                module = load_script("shared_check_" + tool.replace("-", "_"), REPO / tool / tool)
                self.assertIs(module.slugify, claude_paths.slugify)

    def test_installed_links_run_from_anywhere(self):
        with tempfile.TemporaryDirectory() as t:
            home, elsewhere = Path(t) / "home", Path(t) / "elsewhere"
            home.mkdir()
            elsewhere.mkdir()
            env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
            env["HOME"] = str(home)
            subprocess.run(["make", "-s", "install", "BIN=%s/bin" % t], cwd=REPO, env=env, check=True,
                           stdout=subprocess.DEVNULL)
            for tool in TOOLS:
                with self.subTest(tool):
                    link = Path(t) / "bin" / tool
                    self.assertEqual(link.resolve(), REPO / tool / tool)
                    p = subprocess.run([sys.executable, str(link), "--help"], cwd=elsewhere, env=env,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                    self.assertEqual(p.returncode, 0, p.stdout)
                    self.assertIn(tool, p.stdout)


if __name__ == "__main__":
    unittest.main()

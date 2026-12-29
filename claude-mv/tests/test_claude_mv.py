"""Tests for claude-mv. Everything happens in a temporary fake home folder."""
import contextlib
import shlex
import subprocess
import sys
import io
import signal
import unicodedata
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SHARED = str(ROOT.parent / "shared")
sys.path.insert(0, SHARED)
from load_script import load_script  # noqa: E402

cmv = load_script("claude_mv", ROOT / "claude-mv")


def snapshot(root: Path, skip=(".claude/backups",)) -> dict:
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        rel = str(Path(dirpath).relative_to(root))
        if any(rel == s or rel.startswith(s + "/") for s in skip):
            continue
        for name in dirnames + filenames:
            p = Path(dirpath) / name
            r = str(p.relative_to(root))
            if r in skip:
                continue
            out[r] = p.read_bytes() if p.is_file() and not p.is_symlink() else None
    return out


class FakeHome(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="cmv-")).resolve()
        self.addCleanup(shutil.rmtree, self.home)
        self.docs = self.home / "Documents"
        self.env = cmv.Env(self.home)
        self.env.projects.mkdir(parents=True)
        self.config = {"numStartups": 1, "projects": {}}
        self.write_config()
        os.chmod(self.env.config, 0o600)
        patcher = mock.patch.object(cmv, "running_sessions", return_value=([], True))
        self.running = patcher.start()
        self.addCleanup(patcher.stop)

    def write_config(self):
        self.env.config.write_text(json.dumps(self.config, indent=2))

    def repo(self, rel: str, sessions=("s1",), memory=None, config=True) -> Path:
        """A folder with Claude Code sessions recorded for it, like Claude would leave them."""
        path = self.docs / rel
        path.mkdir(parents=True, exist_ok=True)
        folder = self.env.projects / cmv.slugify(str(path))
        folder.mkdir(exist_ok=True)
        for s in sessions:
            rec = {"type": "user", "cwd": str(path), "message": {"content": "hi"}}
            (folder / (s + ".jsonl")).write_text(json.dumps(rec) + "\n" + json.dumps(rec) + "\n")
        if memory is not None:
            (folder / "memory").mkdir(exist_ok=True)
            (folder / "memory" / "MEMORY.md").write_text(memory)
        if config:
            self.config["projects"][str(path)] = {"hasTrustDialogAccepted": True}
            self.write_config()
        return path

    def run_cmv(self, *args) -> (int, str):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cmv.main([str(a) for a in args], home=self.home)
        return code, out.getvalue() + err.getvalue()

    def folders(self):
        return sorted(d.name for d in self.env.projects.iterdir())

    def keys(self):
        return list(json.loads(self.env.config.read_text())["projects"])

    def slug(self, rel):
        return cmv.slugify(str(self.docs / rel))

    def assert_refused(self, args, expect):
        before = snapshot(self.home)
        code, out = self.run_cmv("--apply", *args)
        self.assertEqual(code, 1, out)
        self.assertIn(expect, out)
        self.assertEqual(snapshot(self.home), before)


class TestMove(FakeHome):
    def test_moves_folder_sessions_memory_and_settings(self):
        self.repo("shop", memory="- note")
        code, out = self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")
        self.assertEqual(code, 0, out)
        self.assertTrue((self.docs / "repos" / "shop").is_dir())
        self.assertFalse((self.docs / "shop").exists())
        self.assertEqual(self.folders(), [self.slug("repos/shop")])
        new = self.env.projects / self.slug("repos/shop")
        self.assertTrue((new / "s1.jsonl").exists())
        self.assertEqual((new / "memory" / "MEMORY.md").read_text(), "- note")
        self.assertEqual(self.keys(), [str(self.docs / "repos" / "shop")])
        self.assertEqual(json.loads(self.env.config.read_text())["numStartups"], 1)
        self.assertEqual(self.env.config.stat().st_mode & 0o777, 0o600)

    def test_backup_and_record(self):
        self.repo("shop")
        self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")
        (backup,) = list(self.env.backups.iterdir())
        self.assertTrue((backup / ".claude.json").exists())
        self.assertTrue((backup / "projects" / self.slug("shop") / "s1.jsonl").exists())
        self.assertFalse(backup.name.endswith(".partial"))
        (record,) = json.loads((backup / "moves.json").read_text())["moves"]
        self.assertEqual(record["to"], str(self.docs / "repos" / "shop"))

    def test_similar_name_is_left_alone(self):
        self.repo("app")
        self.repo("app-api")
        code, out = self.run_cmv("--apply", self.docs / "app", self.docs / "repos")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.folders(), sorted([self.slug("app-api"), self.slug("repos/app")]))
        self.assertIn(str(self.docs / "app-api"), self.keys())

    def test_subfolder_sessions_move_too(self):
        self.repo("shop")
        self.repo("shop/web", sessions=("s2",))
        code, out = self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.folders(), sorted([self.slug("repos/shop"), self.slug("repos/shop/web")]))
        self.assertIn(str(self.docs / "repos" / "shop" / "web"), self.keys())

    def test_path_known_only_from_config(self):
        path = self.repo("shop", sessions=(), memory="m")
        code, out = self.run_cmv("--apply", path, self.docs / "repos")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.folders(), [self.slug("repos/shop")])

    def test_dry_run_changes_nothing(self):
        self.repo("shop", memory="m")
        before = snapshot(self.home, skip=())
        code, out = self.run_cmv(self.docs / "shop", self.docs / "repos")
        self.assertEqual(code, 0, out)
        self.assertIn("Dry run", out)
        self.assertIn(self.slug("repos/shop"), out)
        self.assertEqual(snapshot(self.home, skip=()), before)

    def test_several_at_once(self):
        self.repo("a")
        self.repo("b", config=False)
        self.repo("c", sessions=(), config=False)  # empty session folder, named exactly after c
        code, out = self.run_cmv("--apply", self.docs / "a", self.docs / "b", self.docs / "c", self.docs / "repos")
        self.assertEqual(code, 0, out)
        self.assertEqual(sorted(os.listdir(self.docs / "repos")), ["a", "b", "c"])
        self.assertEqual(self.folders(), sorted([self.slug("repos/a"), self.slug("repos/b"), self.slug("repos/c")]))

    def test_surrogate_in_config_is_kept(self):
        self.repo("shop")
        raw = self.env.config.read_text().replace('"numStartups": 1', '"numStartups": 1, "name": "x\\ud83d"')
        self.env.config.write_text(raw)
        code, out = self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(self.env.config.read_text())["name"], "x\ud83d")


class TestOtherState(FakeHome):
    def test_github_repo_paths_updated(self):
        self.repo("shop")
        self.config["githubRepoPaths"] = {"org/shop": [str(self.docs / "shop")], "org/other": [str(self.docs / "other")]}
        self.write_config()
        code, out = self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")
        self.assertEqual(code, 0, out)
        self.assertIn("githubRepoPaths: 1 path(s)", out)
        repos = json.loads(self.env.config.read_text())["githubRepoPaths"]
        self.assertEqual(repos, {"org/shop": [str(self.docs / "repos" / "shop")], "org/other": [str(self.docs / "other")]})
        self.assertNotIn("check afterwards", out)

    def test_history_updated_other_lines_untouched(self):
        self.repo("shop")
        other = '{"display":"x — y","project":"%s","timestamp":1}\n' % (self.docs / "shop-2")
        mine = json.dumps({"display": "hi", "project": str(self.docs / "shop" / "web"), "timestamp": 2},
                          separators=(",", ":")) + "\n"
        self.env.history.write_text(other + mine)
        code, out = self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")
        self.assertEqual(code, 0, out)
        self.assertIn("prompt history: 1 entries", out)
        lines = self.env.history.read_text().splitlines(keepends=True)
        self.assertEqual(lines[0], other)
        self.assertEqual(json.loads(lines[1])["project"], str(self.docs / "repos" / "shop" / "web"))

    def test_symlinked_config_stays_a_link(self):
        self.repo("shop")
        real = self.home / "dotfiles" / "claude.json"
        real.parent.mkdir()
        shutil.move(str(self.env.config), str(real))
        self.env.config.symlink_to(real)
        code, out = self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")
        self.assertEqual(code, 0, out)
        self.assertTrue(self.env.config.is_symlink())
        self.assertEqual(list(json.loads(real.read_text())["projects"]), [str(self.docs / "repos" / "shop")])


class TestPaths(FakeHome):
    def test_dest_through_symlink_uses_real_path(self):
        self.repo("shop")
        (self.docs / "real").mkdir()
        (self.home / "link").symlink_to(self.docs / "real")
        code, out = self.run_cmv("--apply", self.docs / "shop", self.home / "link")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.folders(), [self.slug("real/shop")])
        self.assertEqual(self.keys(), [str(self.docs / "real" / "shop")])

    def test_src_through_symlinked_parent_finds_data(self):
        self.repo("shop")
        (self.home / "D").symlink_to(self.docs)
        code, out = self.run_cmv("--apply", self.home / "D" / "shop", self.docs / "repos")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.folders(), [self.slug("repos/shop")])

    def test_relative_paths(self):
        self.repo("shop")
        cwd = os.getcwd()
        os.chdir(self.docs)
        try:
            code, out = self.run_cmv("--apply", "shop/", "repos")
        finally:
            os.chdir(cwd)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.folders(), [self.slug("repos/shop")])

    def test_case_typed_differently(self):
        self.repo("shop")
        if not (self.docs / "SHOP").exists():
            self.skipTest("file system is case-sensitive")
        (self.docs / "repos").mkdir()
        code, out = self.run_cmv("--apply", self.docs / "SHOP", self.docs / "Repos")
        self.assertEqual(code, 0, out)
        self.assertEqual(os.listdir(self.docs / "repos"), ["shop"])
        self.assertEqual(self.folders(), [self.slug("repos/shop")])
        self.assertEqual(self.keys(), [str(self.docs / "repos" / "shop")])


class TestMerge(FakeHome):
    def test_merges_into_existing_session_folder(self):
        self.repo("shop", memory="old")
        new = self.env.projects / self.slug("repos/shop")
        (new / "memory").mkdir(parents=True)
        (new / "s9.jsonl").write_text("")
        (new / "memory" / "other.md").write_text("x")
        code, out = self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")
        self.assertEqual(code, 0, out)
        self.assertEqual(sorted(p.name for p in new.iterdir()), ["memory", "s1.jsonl", "s9.jsonl"])
        self.assertEqual(sorted(p.name for p in (new / "memory").iterdir()), ["MEMORY.md", "other.md"])

    def test_collision_stops_everything(self):
        self.repo("shop", memory="old")
        new = self.env.projects / self.slug("repos/shop")
        (new / "memory").mkdir(parents=True)
        (new / "memory" / "MEMORY.md").write_text("clash")
        self.assert_refused([self.docs / "shop", self.docs / "repos"], "memory/MEMORY.md")


class TestRefusals(FakeHome):
    def test_destination_exists(self):
        self.repo("shop")
        (self.docs / "repos" / "shop").mkdir(parents=True)
        self.assert_refused([self.docs / "shop", self.docs / "repos"], "already exists")

    def test_one_bad_source_stops_all(self):
        self.repo("shop")
        self.assert_refused([self.docs / "shop", self.docs / "nope", self.docs / "repos"], "doesn't exist")

    def test_into_itself(self):
        self.repo("shop")
        self.assert_refused([self.docs / "shop", self.docs / "shop" / "inner"], "into itself")

    def test_nested_sources(self):
        self.repo("a")
        self.repo("a/b", sessions=("s2",))
        self.assert_refused([self.docs / "a", self.docs / "a" / "b", self.docs / "repos"], "inside")

    def test_same_source_twice(self):
        self.repo("a")
        self.assert_refused([self.docs / "a", self.docs / "a", self.docs / "repos"], "given twice")

    def test_target_folder_also_moving(self):
        # ~/Documents/repos/a and ~/Documents/repos-a share a slug
        self.repo("a")
        self.repo("repos-a", sessions=("s2",))
        self.assert_refused([self.docs / "a", self.docs / "repos-a", self.docs / "repos"], "also being moved")

    def test_folder_shared_by_two_paths(self):
        self.repo("app/api")
        self.repo("app-api", sessions=("s2",))  # same session folder as app/api
        self.assert_refused([self.docs / "app", self.docs / "repos"], "holds sessions of")

    def test_two_folders_one_target(self):
        self.repo("x/shop")
        self.repo("y/shop")
        self.assert_refused([self.docs / "x" / "shop", self.docs / "y" / "shop", self.docs / "repos"],
                            "more than one folder would move")

    def test_claude_running_inside(self):
        path = self.repo("shop")
        self.running.return_value = ([("123", str(path / "web"))], True)
        self.assert_refused([path, self.docs / "repos"], "pid 123")

    def test_settings_key_taken(self):
        self.repo("shop")
        self.config["projects"][str(self.docs / "repos" / "shop")] = {}
        self.write_config()
        self.assert_refused([self.docs / "shop", self.docs / "repos"], "already has settings")

    def test_other_disk(self):
        self.repo("shop")
        with mock.patch.object(cmv, "device", side_effect=lambda p: 1 if "shop" in p else 2):
            self.assert_refused([self.docs / "shop", self.docs / "repos"], "another disk")

    def test_unreadable_config_is_one_line(self):
        self.repo("shop")
        self.env.config.write_text("{broken")
        self.assert_refused([self.docs / "shop", self.docs / "repos"], "can't read")

    def test_no_session_check_possible_is_noted(self):
        self.repo("shop")
        self.running.return_value = ([], False)
        code, out = self.run_cmv(self.docs / "shop", self.docs / "repos")
        self.assertIn("couldn't check for running", out)


class TestUndo(FakeHome):
    def assert_undone(self, before, code, out, expect_code=1):
        self.assertEqual(code, expect_code, out)
        self.assertIn("every change was undone", out)
        self.assertEqual(snapshot(self.home), before)

    def test_failed_rename_undoes_earlier_moves(self):
        self.repo("a", memory="m")
        self.repo("b")
        new = self.env.projects / self.slug("repos/a")
        (new / "memory").mkdir(parents=True)
        (new / "memory" / "other.md").write_text("x")  # so a's session folder is merged, not renamed
        before = snapshot(self.home)
        real = os.rename

        def flaky(a, b):
            if str(a) == str(self.docs / "b"):
                raise OSError(18, "Cross-device link")
            return real(a, b)

        with mock.patch.object(cmv.os, "rename", side_effect=flaky):
            code, out = self.run_cmv("--apply", self.docs / "a", self.docs / "b", self.docs / "repos")
        self.assert_undone(before, code, out)

    def test_failed_config_write_undoes_moves(self):
        self.repo("shop")
        before = snapshot(self.home)
        with mock.patch.object(cmv, "write_atomic", side_effect=OSError(28, "No space left on device")):
            code, out = self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")
        self.assert_undone(before, code, out)

    def test_ctrl_c_undoes(self):
        self.repo("shop")
        before = snapshot(self.home)
        with mock.patch.object(cmv, "write_config", side_effect=KeyboardInterrupt):
            code, out = self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")
        self.assert_undone(before, code, out, 130)

    def test_history_failure_does_not_undo(self):
        self.repo("shop")
        self.env.history.write_text('{"project":"%s"}\n' % (self.docs / "shop"))
        with mock.patch.object(cmv, "write_history", side_effect=OSError("disk")):
            code, out = self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")
        self.assertEqual(code, 0, out)
        self.assertIn("prompt history not updated", out)
        self.assertEqual(self.folders(), [self.slug("repos/shop")])


class TestReport(FakeHome):
    def test_old_path_in_memory_shown_in_dry_run(self):
        path = self.repo("shop", memory="see %s/README.md and %s." % (self.docs / "shop", self.docs / "shop"))
        code, out = self.run_cmv(path, self.docs / "repos")
        self.assertEqual(code, 0, out)
        self.assertIn("MEMORY.md mentions", out)
        self.assertIn("2 time(s)", out)

    def test_home_relative_mention(self):
        path = self.repo("shop", memory="see ~/Documents/shop/x")
        code, out = self.run_cmv(path, self.docs / "repos")
        self.assertIn("1 time(s)", out)

    def test_similar_path_is_not_reported(self):
        path = self.repo("app", memory="see %s/x and %s.md" % (self.docs / "app-api", self.docs / "app"))
        code, out = self.run_cmv("--apply", path, self.docs / "repos")
        self.assertEqual(code, 0, out)
        self.assertNotIn("mentions", out)

    def test_config_mention_outside_keys(self):
        path = self.repo("shop")
        self.config["projects"][str(path)]["mcpServers"] = {"x": {"args": [str(path / "server.js")]}}
        self.write_config()
        code, out = self.run_cmv(path, self.docs / "repos")
        self.assertIn("~/.claude.json still mentions", out)


class TestEdgeCases(FakeHome):
    def test_dry_run_wording(self):
        self.repo("shop")
        self.config["githubRepoPaths"] = {"o/shop": [str(self.docs / "shop")]}
        self.write_config()
        code, out = self.run_cmv(self.docs / "shop", self.docs / "repos")
        self.assertIn("githubRepoPaths: 1 path(s) in ~/.claude.json to update", out)

    def test_unrelated_duplicate_repo_paths_kept(self):
        self.repo("shop")
        self.config["githubRepoPaths"] = {"o/x": ["/u/a", "/u/a"]}
        self.write_config()
        self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")
        self.assertEqual(json.loads(self.env.config.read_text())["githubRepoPaths"], {"o/x": ["/u/a", "/u/a"]})

    def test_unicode_form_typed_differently(self):
        nfd = unicodedata.normalize("NFD", "café")
        self.repo(nfd)
        if nfd not in os.listdir(self.docs):
            self.skipTest("file system doesn't keep the NFD form")
        code, out = self.run_cmv("--apply", self.docs / unicodedata.normalize("NFC", "café"), self.docs / "repos")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.folders(), [self.slug("repos/" + nfd)])
        self.assertEqual(os.listdir(self.docs / "repos"), [nfd])

    def test_case_sensitive_volume_keeps_typed_name(self):
        with mock.patch.object(cmv.os, "listdir", return_value=["App"]), \
             mock.patch.object(cmv.os.path, "lexists", return_value=False):
            self.assertEqual(cmv.on_disk_name("/x", "app"), "app")
        with mock.patch.object(cmv.os, "listdir", return_value=["App"]), \
             mock.patch.object(cmv.os.path, "lexists", return_value=True):
            self.assertEqual(cmv.on_disk_name("/x", "app"), "App")

    def test_two_sources_differing_in_case(self):
        self.repo("a/App")
        self.repo("b/app", sessions=("s2",))
        self.assert_refused([self.docs / "a" / "App", self.docs / "b" / "app", self.docs / "repos"],
                            "more than one folder would move")

    def test_same_slug_before_and_after(self):
        path = self.repo("My Projects/app")
        (self.docs / "My-Projects").mkdir()
        code, out = self.run_cmv("--apply", path, self.docs / "My-Projects")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.folders(), [self.slug("My-Projects/app")])  # same name as before
        self.assertEqual(self.keys(), [str(self.docs / "My-Projects" / "app")])

    def test_note_when_target_folder_belongs_to_another_path(self):
        self.repo("x/app")
        self.repo("y-app", sessions=("s2",))  # same session folder name as y/app
        code, out = self.run_cmv(self.docs / "x" / "app", self.docs / "y")
        self.assertIn("also holds sessions of ~/Documents/y-app", out)

    def test_move_back_finds_subfolder_via_history(self):
        self.repo("shop")
        self.repo("shop/web", sessions=("s2",), config=False)
        self.env.history.write_text('{"project":"%s"}\n' % (self.docs / "shop" / "web"))
        self.assertEqual(self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")[0], 0)
        code, out = self.run_cmv("--apply", self.docs / "repos" / "shop", self.docs)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.folders(), sorted([self.slug("shop"), self.slug("shop/web")]))

    def test_history_append_during_rewrite_kept(self):
        self.repo("shop")
        self.env.history.write_text('{"project":"%s"}\n' % (self.docs / "shop"))
        real = cmv.history_line_changes

        def and_append(lines, renames):
            out = real(lines, renames)
            if len(lines) == 1 and out:  # the write, not the plan: a session appends meanwhile
                with open(self.env.history, "a") as f:
                    f.write('{"project":"/elsewhere"}\n')
            return out

        with mock.patch.object(cmv, "history_line_changes", side_effect=and_append):
            code, out = self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")
        self.assertEqual(code, 0, out)
        lines = self.env.history.read_text().splitlines()
        self.assertEqual([json.loads(l)["project"] for l in lines], [str(self.docs / "repos" / "shop"), "/elsewhere"])

    def test_unreadable_history_is_a_note(self):
        self.repo("shop")
        self.env.history.write_text("{}\n")
        os.chmod(self.env.history, 0)
        self.addCleanup(os.chmod, self.env.history, 0o600)
        if os.access(self.env.history, os.R_OK):
            self.skipTest("running as root")
        code, out = self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")
        self.assertEqual(code, 0, out)
        self.assertIn("prompt history can't be read", out)

    def test_no_false_leftover_for_similar_destination(self):
        path = self.repo("app")
        code, out = self.run_cmv(path, self.docs / "app old")
        self.assertEqual(code, 0, out)
        self.assertNotIn("still mentions", out)

    def test_quoted_tilde_refused(self):
        self.repo("shop")
        self.assert_refused([self.docs / "shop", "~/Archive"], "didn't expand")

    def test_slugify_emoji_counts_twice(self):
        self.assertEqual(cmv.slugify("/a/\U0001F4C1x"), "-a---x")

    def test_slugify_long_path_matches_claude_code(self):
        # a folder name Claude Code 2.1.346 created for this path
        path = "/private/tmp/claude-501/s/069616968045/scratchpad/slugtest/" + "/".join(
            "segment-%02d-abcdefghij" % i for i in range(10))
        self.assertEqual(cmv.slugify(path),
                         "-private-tmp-claude-501-s-069616968045-scratchpad-slugtest-segment-00-abcdefghij-segment-01-"
                         "abcdefghij-segment-02-abcdefghij-segment-03-abcdefghij-segment-04-abcdefghij-segment-05-"
                         "abcdefghij-segment-0-6oyyzk")
        self.assertEqual(cmv.slugify("/" + "a" * 199), "-" + "a" * 199)  # exactly 200: not cut


class TestInterrupts(FakeHome):
    def test_interrupt_mid_step_is_undone(self):
        self.repo("shop", memory="m")
        before = snapshot(self.home)
        real = os.rename
        fired = []

        def rename_then_interrupt(a, b):
            real(a, b)
            if ".claude/projects" in str(a) and not fired:
                fired.append(1)
                raise KeyboardInterrupt  # after the rename happened, before the call returned

        with mock.patch.object(cmv.os, "rename", side_effect=rename_then_interrupt):
            code, out = self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")
        self.assertEqual(code, 130, out)
        self.assertIn("every change was undone", out)
        self.assertEqual(snapshot(self.home), before)

    def test_real_signal_is_held_until_a_safe_point(self):
        self.repo("shop")
        before = snapshot(self.home)
        real = os.rename

        def rename_and_signal(a, b):
            real(a, b)
            if str(b).endswith("repos/shop"):
                os.kill(os.getpid(), signal.SIGINT)  # Ctrl-C in the middle of the run

        with mock.patch.object(cmv.os, "rename", side_effect=rename_and_signal):
            code, out = self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")
        self.assertEqual(code, 128 + signal.SIGINT, out)
        self.assertIn("SIGINT", out)
        self.assertIn("every change was undone", out)
        self.assertEqual(snapshot(self.home), before)
        self.assertIs(signal.getsignal(signal.SIGINT), signal.default_int_handler)

    def test_failed_backup_leaves_nothing(self):
        self.repo("shop")
        with mock.patch.object(cmv.shutil, "copytree", side_effect=OSError(28, "No space left on device")):
            code, out = self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")
        self.assertEqual(code, 1, out)
        self.assertIn("nothing was moved", out)
        self.assertEqual(list(self.env.backups.iterdir()), [])


class TestMovingAgain(FakeHome):
    def test_after_same_slug_move_the_next_move_finds_sessions(self):
        path = self.repo("My Projects/app")
        (self.docs / "My-Projects").mkdir()
        self.assertEqual(self.run_cmv("--apply", path, self.docs / "My-Projects")[0], 0)
        # the sessions still record ~/Documents/My Projects/app, which no longer exists
        code, out = self.run_cmv("--apply", self.docs / "My-Projects" / "app", self.docs / "repos")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.folders(), [self.slug("repos/app")])

    def test_after_same_slug_move_and_a_new_session_there(self):
        path = self.repo("My Projects/app")
        (self.docs / "My-Projects").mkdir()
        self.assertEqual(self.run_cmv("--apply", path, self.docs / "My-Projects")[0], 0)
        self.repo("My-Projects/app", sessions=("s2",), config=False)  # Claude used in the new place
        code, out = self.run_cmv("--apply", self.docs / "My-Projects" / "app", self.docs / "repos")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.folders(), [self.slug("repos/app")])

    def test_subfolder_with_only_a_cwd_survives_two_moves(self):
        self.repo("shop")
        self.repo("shop/web", sessions=("s2",), config=False)  # no settings key, no history
        self.assertEqual(self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")[0], 0)
        code, out = self.run_cmv("--apply", self.docs / "repos" / "shop", self.docs / "archive")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.folders(), sorted([self.slug("archive/shop"), self.slug("archive/shop/web")]))

    def test_stale_history_entry_does_not_refuse(self):
        self.repo("x/a/b")
        self.env.history.write_text('{"project":"%s"}\n' % (self.docs / "x" / "a-b"))  # long gone, same slug
        code, out = self.run_cmv("--apply", self.docs / "x", self.docs / "repos")
        self.assertEqual(code, 0, out)

    def test_slug_prefix_for_long_paths(self):
        long = "/" + "a" * 250
        self.assertTrue(cmv.slugify(long + "/sub").startswith(cmv.slug_prefix(long)))
        self.assertEqual(cmv.slug_prefix("/x/app"), "-x-app-")


class TestMessages(FakeHome):
    def test_already_in_destination(self):
        path = self.repo("shop")
        self.assert_refused([path, self.docs], "is already in")

    def test_git_worktrees_flagged(self):
        path = self.repo("shop")
        (path / ".git" / "worktrees" / "feature").mkdir(parents=True)
        code, out = self.run_cmv(path, self.docs / "repos")
        self.assertIn("worktree repair", out)

    def test_usage_line(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            cmv.main(["--help"], home=self.home)
        self.assertIn("usage: claude-mv [--apply] SRC... DEST_DIR", out.getvalue())


class TestSignalEdges(FakeHome):
    def test_ignored_signal_stays_ignored(self):
        self.repo("shop")
        old = signal.signal(signal.SIGHUP, signal.SIG_IGN)
        self.addCleanup(signal.signal, signal.SIGHUP, old)
        real = os.rename

        def rename_and_hangup(a, b):
            real(a, b)
            os.kill(os.getpid(), signal.SIGHUP)

        with mock.patch.object(cmv.os, "rename", side_effect=rename_and_hangup):
            code, out = self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")
        self.assertEqual(code, 0, out)
        self.assertIs(signal.getsignal(signal.SIGHUP), signal.SIG_IGN)
        self.assertIs(signal.getsignal(signal.SIGTERM), signal.SIG_DFL)
        self.assertEqual(self.folders(), [self.slug("repos/shop")])

    def test_signal_during_commit_finishes_and_says_so(self):
        self.repo("shop")
        real = cmv.write_atomic

        def write_and_interrupt(path, data):
            os.kill(os.getpid(), signal.SIGINT)
            real(path, data)

        with mock.patch.object(cmv, "write_atomic", side_effect=write_and_interrupt):
            code, out = self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")
        self.assertEqual(code, 128 + signal.SIGINT, out)
        self.assertIn("it was completed first", out)
        self.assertEqual(self.keys(), [str(self.docs / "repos" / "shop")])

    def test_sigterm_during_backup_leaves_no_partial(self):
        self.repo("shop")
        before = snapshot(self.home)
        real = shutil.copytree

        def copy_and_terminate(*args, **kw):
            os.kill(os.getpid(), signal.SIGTERM)
            return real(*args, **kw)

        with mock.patch.object(cmv.shutil, "copytree", side_effect=copy_and_terminate):
            code, out = self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")
        self.assertEqual(code, 128 + signal.SIGTERM, out)
        self.assertIn("nothing was moved", out)
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(list(self.env.backups.iterdir()), [])

    def test_undo_restores_a_merged_folders_mode(self):
        self.repo("shop", memory="m")
        old = self.env.projects / self.slug("shop")
        os.chmod(old, 0o700)
        new = self.env.projects / self.slug("repos/shop")
        (new / "memory").mkdir(parents=True)
        (new / "memory" / "other.md").write_text("x")
        with mock.patch.object(cmv, "write_atomic", side_effect=OSError(28, "No space left on device")):
            code, out = self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")
        self.assertEqual(code, 1, out)
        self.assertEqual(old.stat().st_mode & 0o777, 0o700)


class TestRound4(FakeHome):
    def test_settings_key_alone_is_not_sessions(self):
        self.repo("x/my.app")
        (self.docs / "x" / "my-app").mkdir()  # same slug, only a settings key left
        self.config["projects"][str(self.docs / "x" / "my-app")] = {}
        self.write_config()
        code, out = self.run_cmv("--apply", self.docs / "x" / "my.app", self.docs / "repos")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.folders(), [self.slug("repos/my.app")])

    def test_undone_run_leaves_no_record(self):
        self.repo("shop")
        self.repo("shop/web", sessions=("s2",), config=False)  # cwd only
        with mock.patch.object(cmv, "write_atomic", side_effect=OSError(28, "No space left on device")):
            code, out = self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")
        self.assertEqual(code, 1, out)
        self.assertIn("its backup was removed", out)
        self.assertEqual(list(self.env.backups.iterdir()), [])
        self.assertEqual(self.run_cmv("--apply", self.docs / "shop", self.docs / "archive")[0], 0)
        code, out = self.run_cmv("--apply", self.docs / "archive" / "shop", self.docs / "final")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.folders(), sorted([self.slug("final/shop"), self.slug("final/shop/web")]))

    def test_past_moves_order_and_partial(self):
        def record(name, at, frm, to):
            d = self.env.backups / name
            d.mkdir(parents=True)
            (d / "moves.json").write_text(json.dumps({"at": at, "moves": [{"from": frm, "to": to}]}))
        record("b", "2026-01-01T00:00:00+00:00", "/a", "/b")      # earlier, though named later
        record("a", "2026-01-02T00:00:00+00:00", "/b", "/c")
        record("z.partial", "2026-01-03T00:00:00+00:00", "/c", "/d")  # never ran
        moves = cmv.past_moves(self.env)
        self.assertEqual(moves, [("/a", "/b"), ("/b", "/c")])
        self.assertEqual(cmv.follow("/a/x", moves), "/c/x")

    def test_nested_worktree_flagged_submodule_not(self):
        root = self.docs / "projects"
        (root / "repo" / ".git" / "worktrees" / "wt").mkdir(parents=True)
        (root / "sub").mkdir(parents=True)
        (root / "sub" / ".git").write_text("gitdir: ../.git/modules/sub\n")
        code, out = self.run_cmv(root, self.docs / "archive")
        self.assertIn("~/Documents/projects/repo has git worktrees", out)
        self.assertNotIn("projects/sub", out)

    def test_long_path_note_not_contradictory(self):
        long = "x" * 210
        (self.docs / long).mkdir(parents=True)
        (self.env.projects / cmv.slugify(str(self.docs / long))).mkdir()  # nothing recorded
        code, out = self.run_cmv(self.docs / long, self.docs / "repos")
        self.assertEqual(code, 0, out)
        self.assertNotIn("no recorded path", out)

    def test_signal_on_top_of_a_failure(self):
        self.repo("shop")

        def fail_with_sigterm(path, data):
            os.kill(os.getpid(), signal.SIGTERM)
            raise OSError(13, "Permission denied")

        with mock.patch.object(cmv, "write_atomic", side_effect=fail_with_sigterm):
            code, out = self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")
        self.assertEqual(code, 128 + signal.SIGTERM, out)
        self.assertIn("SIGTERM also arrived", out)

    def test_closed_stdout_is_not_a_traceback(self):
        self.repo("shop")

        class Closed(io.StringIO):
            def write(self, s):
                raise BrokenPipeError(32, "Broken pipe")

            def flush(self):
                raise BrokenPipeError(32, "Broken pipe")

        with contextlib.redirect_stdout(Closed()), contextlib.redirect_stderr(io.StringIO()):
            code = cmv.main(["--apply", str(self.docs / "shop"), str(self.docs / "repos")], home=self.home)
        self.assertEqual(code, 0)
        self.assertEqual(self.folders(), [self.slug("repos/shop")])


class TestExitBySignal(unittest.TestCase):
    """A held-back signal must end the process by that signal, so an enclosing shell script stops."""

    def child(self, code, ignore_sigint=False):
        prog = ("import sys; sys.path.insert(0, %r); from load_script import load_script; m = load_script('m', %r); "
                "m.main = lambda: %d; m.run()" % (SHARED, str(ROOT / "claude-mv"), code))
        pre = (lambda: signal.signal(signal.SIGINT, signal.SIG_IGN)) if ignore_sigint else None
        return subprocess.run([sys.executable, "-c", prog], preexec_fn=pre).returncode

    def test_dies_by_sigint(self):
        self.assertEqual(self.child(130), -signal.SIGINT)

    def test_dies_by_sigterm(self):
        self.assertEqual(self.child(128 + signal.SIGTERM), -signal.SIGTERM)

    def test_plain_exit_codes(self):
        self.assertEqual(self.child(0), 0)
        self.assertEqual(self.child(1), 1)

    def test_ignored_sigint_just_exits(self):
        self.assertEqual(self.child(130, ignore_sigint=True), 130)


class TestRound5(FakeHome):
    def test_shared_session_folder_notes(self):
        self.repo("x/my.app", memory="m")
        (self.docs / "x" / "my-app").mkdir()
        self.config["projects"][str(self.docs / "x" / "my-app")] = {}
        self.write_config()
        code, out = self.run_cmv(self.docs / "x" / "my.app", self.docs / "repos")
        self.assertIn("~/Documents/x/my-app shares session folder", out)
        code, out = self.run_cmv(self.docs / "x" / "my-app", self.docs / "repos")
        self.assertEqual(code, 0, out)
        self.assertIn("~/Documents/x/my-app's settings or history move, but session folder", out)
        code, out = self.run_cmv(self.docs / "x" / "my.app", self.docs / "x" / "my-app", self.docs / "repos")
        self.assertNotIn("shares session folder", out)  # both move: the same-slug pair stays together

    def test_stuck_undo_is_recorded_in_the_backup(self):
        self.repo("shop")
        with mock.patch.object(cmv, "write_atomic", side_effect=OSError(28, "No space left on device")), \
             mock.patch.object(cmv.Journal, "undo", return_value=["rename a b (busy)"]):
            code, out = self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")
        self.assertEqual(code, 1, out)
        self.assertIn("could NOT be undone", out)
        (backup,) = list(self.env.backups.iterdir())
        self.assertIn("rename a b (busy)", (backup / "UNDO-FAILED.txt").read_text())
        self.assertIn("also in UNDO-FAILED.txt", out)
        self.assertFalse((backup / "moves.json").exists())
        self.assertEqual(cmv.past_moves(self.env), [])

    def test_stuck_undo_on_a_full_disk_still_hides_the_record(self):
        self.repo("shop")
        real_write = Path.write_text

        def no_space(path, *a, **k):
            if path.name == "UNDO-FAILED.txt":
                raise OSError(28, "No space left on device")
            return real_write(path, *a, **k)

        with mock.patch.object(cmv, "write_atomic", side_effect=OSError(28, "No space left on device")), \
             mock.patch.object(cmv.Journal, "undo", return_value=["rename a b (busy)"]), \
             mock.patch.object(Path, "write_text", no_space):
            code, out = self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")
        self.assertIn("moves.undo-failed.json", out)
        self.assertNotIn("UNDO-FAILED.txt", out)
        self.assertEqual(cmv.past_moves(self.env), [])

    def test_backup_that_cannot_be_removed_says_so(self):
        self.repo("shop")
        with mock.patch.object(cmv, "write_atomic", side_effect=OSError(28, "No space left on device")), \
             mock.patch.object(cmv.shutil, "rmtree"):
            code, out = self.run_cmv("--apply", self.docs / "shop", self.docs / "repos")
        self.assertIn("could not be fully removed", out)
        self.assertEqual(cmv.past_moves(self.env), [])  # its moves.json went first


class TestRealProcess(FakeHome):
    """claude-mv as a real process with a fake HOME: pipes, closed descriptors, shell loops."""

    def cmd(self, *args, patch=""):
        prog = ("import sys, os, signal; sys.path.insert(0, %r); from load_script import load_script; "
                "m = load_script('m', %r); m.running_sessions = lambda env: ([], True); %s m.run()"
                % (SHARED, str(ROOT / "claude-mv"), patch))
        return [sys.executable, "-c", prog] + [str(a) for a in args]

    def env_vars(self):
        return dict(os.environ, HOME=str(self.home))

    def test_broken_stdout_keeps_stderr(self):
        self.repo("shop")
        (self.docs / "repos" / "shop").mkdir(parents=True)  # refused
        r, w = os.pipe()
        os.close(r)  # nobody reads stdout
        p = subprocess.run(self.cmd("--apply", self.docs / "shop", self.docs / "repos"), stdout=w,
                           stderr=subprocess.PIPE, text=True, env=self.env_vars())
        os.close(w)
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("nothing changed", p.stderr)
        self.assertNotIn("Traceback", p.stderr)

    def test_broken_stdout_on_success(self):
        self.repo("shop")
        r, w = os.pipe()
        os.close(r)
        p = subprocess.run(self.cmd("--apply", self.docs / "shop", self.docs / "repos"), stdout=w,
                           stderr=subprocess.PIPE, text=True, env=self.env_vars())
        os.close(w)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("Traceback", p.stderr)
        self.assertEqual(self.folders(), [self.slug("repos/shop")])

    def test_broken_stderr_keeps_exit_code(self):
        self.repo("shop")
        (self.docs / "repos" / "shop").mkdir(parents=True)  # refused, so stderr is written
        r, w = os.pipe()
        os.close(r)
        p = subprocess.run(self.cmd(self.docs / "shop", self.docs / "repos"), stdout=subprocess.DEVNULL,
                           stderr=w, env=self.env_vars())
        os.close(w)
        self.assertEqual(p.returncode, 1)

    def test_closed_stdout_descriptor(self):
        self.repo("shop")
        args = " ".join(shlex.quote(a) for a in self.cmd(self.docs / "shop", self.docs / "repos"))
        p = subprocess.run(["bash", "-c", args + " >&-"], stderr=subprocess.PIPE, text=True, env=self.env_vars())
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("Traceback", p.stderr)

    def test_ctrl_c_stops_an_enclosing_shell_loop(self):
        self.repo("a")
        self.repo("b", sessions=("s2",))
        # Ctrl-C at a terminal goes to the whole process group: the shell and claude-mv both get it
        patch = ("real = m.write_atomic; "
                 "m.write_atomic = lambda p, d: (os.killpg(os.getpgrp(), signal.SIGINT), real(p, d)); ")
        one = " ".join(shlex.quote(a) for a in self.cmd("--apply", "DIR", self.docs / "repos", patch=patch))
        one = one.replace(" DIR ", ' "$d" ')
        script = "for d in %s %s; do %s; done; echo LOOP CONTINUED" % (
            shlex.quote(str(self.docs / "a")), shlex.quote(str(self.docs / "b")), one)
        p = subprocess.run(["bash", "-c", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                           env=self.env_vars(), start_new_session=True,  # its own group, away from the tests
                           preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))  # as at a terminal
        self.assertNotIn("LOOP CONTINUED", p.stdout)
        self.assertEqual(p.returncode, -signal.SIGINT, p.stderr)  # the shell itself stopped by Ctrl-C
        self.assertIn("it was completed first", p.stderr)
        self.assertTrue((self.docs / "repos" / "a").is_dir())   # the move in progress finished
        self.assertTrue((self.docs / "b").is_dir())             # the loop stopped before the next one


class TestRunningSessions(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="cmv-")).resolve()
        self.addCleanup(shutil.rmtree, self.home)
        self.env = cmv.Env(self.home)

    def test_finds_native_install_by_ps_name(self):
        ps = "  101 claude\n  102 /Users/x/.local/share/claude/versions/2.1.345\n  103 zsh\n  104 /usr/bin/claudette\n"
        lsof = "p101\nfcwd\nn/Users/x/a\np102\nfcwd\nn/Users/x/b\n"
        calls = []

        def fake_run(cmd, **kw):
            calls.append(cmd)
            return mock.Mock(stdout=ps if cmd[0] == "ps" else lsof, returncode=0)

        with mock.patch.object(cmv.subprocess, "run", side_effect=fake_run):
            found, checked = cmv.running_sessions(self.env)
        self.assertEqual(found, [("101", "/Users/x/a"), ("102", "/Users/x/b")])
        self.assertTrue(checked)
        self.assertIn("101,102", calls[1])

    def test_registry_live_and_dead(self):
        self.env.sessions.mkdir(parents=True)
        (self.env.sessions / "1.json").write_text(json.dumps({"pid": os.getpid(), "cwd": "/w/live"}))
        (self.env.sessions / "2.json").write_text(json.dumps({"pid": 999999, "cwd": "/w/dead"}))
        with mock.patch.object(cmv.subprocess, "run", side_effect=OSError):
            found, checked = cmv.running_sessions(self.env)
        self.assertEqual(found, [(str(os.getpid()), "/w/live")])
        self.assertTrue(checked)

    def test_nothing_could_be_checked(self):
        with mock.patch.object(cmv.subprocess, "run", side_effect=OSError):
            self.assertEqual(cmv.running_sessions(self.env), ([], False))

    def test_no_claude_running(self):
        with mock.patch.object(cmv.subprocess, "run", return_value=mock.Mock(stdout="  1 launchd\n", returncode=0)):
            self.assertEqual(cmv.running_sessions(self.env), ([], True))


class TestHelpers(unittest.TestCase):
    def test_slugify(self):
        self.assertEqual(cmv.slugify("/Users/x/Documents/app.api_v2"), "-Users-x-Documents-app-api-v2")

    def test_count_path(self):
        self.assertEqual(cmv.count_path("/x/app /x/app/ /x/app. /x/app-api /x/app.md", "/x/app"), 3)


if __name__ == "__main__":
    unittest.main()

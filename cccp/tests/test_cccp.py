"""Tests for cccp. All transcript data here is made up."""
import contextlib
import datetime as dt
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT.parent / "shared"))
from load_script import load_script  # noqa: E402

cccp = load_script("cccp", ROOT / "cccp")

HOME = Path("/Users/tester")
CWD = "/Users/tester/code/shop"
TS = "2026-12-01T01:00:00.000Z"


# --- record builders ---------------------------------------------------------

def human(text, ts=TS, cwd=CWD):
    return {"type": "user", "origin": {"kind": "human"}, "timestamp": ts, "cwd": cwd,
            "message": {"role": "user", "content": text}}


def plain(text, **extra):
    rec = {"type": "user", "timestamp": TS, "cwd": CWD, "message": {"role": "user", "content": text}}
    rec.update(extra)
    return rec


def said(text, ts=TS, cwd=CWD, tools=()):
    content = [{"type": "text", "text": text}] if text else []
    for i, (name, inp) in enumerate(tools):
        content.append({"type": "tool_use", "id": inp.pop("_id", "tu_%s_%d" % (name, i)), "name": name, "input": inp})
    return {"type": "assistant", "timestamp": ts, "cwd": cwd, "message": {"role": "assistant", "content": content}}


def call(name, tid, **inp):
    inp["_id"] = tid
    return said("", tools=[(name, inp)])


def result(tid, text, is_error=False, tur=None):
    rec = {"type": "user", "timestamp": TS, "cwd": CWD, "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": tid, "content": text, "is_error": is_error}]}}
    if tur is not None:
        rec["toolUseResult"] = tur
    return rec


def peer(aid, report=None, body=None):
    origin = {"kind": "peer", "from": aid, "senderTaskId": aid, "handbackToolUseId": "toolu_own_" + aid}
    if report:
        origin["handbackReportText"] = report
    if body:
        origin["body"] = body
    return {"type": "user", "isMeta": True, "origin": origin, "timestamp": TS, "cwd": CWD,
            "message": {"role": "user", "content": "Another Claude session sent a message: ..."}}


def notification(tid, result_text=None, summary="Agent finished"):
    body = "<task-notification>\n<task-id>%s</task-id>\n<status>completed</status>\n<summary>%s</summary>\n" % (tid, summary)
    if result_text is not None:
        body += "<result>%s</result>\n" % result_text
    body += "</task-notification>"
    return {"type": "user", "origin": {"kind": "task-notification"}, "timestamp": TS, "cwd": CWD,
            "message": {"role": "user", "content": body}}


def queued(kind, prompt="", **origin):
    origin["kind"] = kind
    return {"type": "attachment", "timestamp": TS, "cwd": CWD,
            "attachment": {"type": "queued_command", "prompt": prompt, "origin": origin, "humanTurn": kind == "human"}}


def md(records, **kw):
    conv = cccp.Conversation(records, **kw)
    return cccp.render_items(conv.build())


# --- conversation rendering ---------------------------------------------------

class TestMessages(unittest.TestCase):
    def test_me_and_claude_sections_with_local_time(self):
        out = md([human("hello <system-reminder>noise</system-reminder>"), said("hi there")])
        stamp = cccp.parse_ts(TS).strftime("%H:%M")
        self.assertIn("## Me (%s)\n\nhello" % stamp, out)
        self.assertIn("## Claude\n\nhi there", out)
        self.assertNotIn("noise", out)

    def test_queued_human_attachment_is_me(self):
        out = md([said("working"), queued("human", "also check the wiki")])
        self.assertIn("## Me", out)
        self.assertIn("also check the wiki", out)

    def test_slash_command_and_bash_with_output(self):
        out = md([
            plain("<command-name>/clear</command-name>\n<command-message>clear</command-message>\n<command-args>UV-1</command-args>"),
            plain("<bash-input>ls</bash-input>"),
            plain("<bash-stdout>a.txt\nb.txt</bash-stdout><bash-stderr>warn</bash-stderr>"),
        ])
        self.assertIn("/clear UV-1", out)
        self.assertIn("!ls\n\n```\na.txt\nb.txt\nwarn\n```", out)
        self.assertEqual(out.count("## Me"), 1)

    def test_local_command_stdout_is_a_quote_not_me(self):
        out = md([plain("<command-name>/mcp</command-name>"),
                  plain("<local-command-stdout>Reconnected.</local-command-stdout>")])
        self.assertIn("> output: Reconnected.", out)
        self.assertNotIn("Me (", out.split("> output")[1])

    def test_slash_command_in_system_record(self):
        out = md([{"type": "system", "subtype": "local_command", "timestamp": TS,
                   "content": "<command-name>/btw</command-name>\n<command-args>why is it slow?</command-args>"},
                  {"type": "system", "subtype": "local_command", "timestamp": TS,
                   "content": "<local-command-stdout>\x1b[1mBecause.\x1b[22m</local-command-stdout>"}])
        self.assertIn("## Me", out)
        self.assertIn("/btw why is it slow?", out)
        self.assertIn("> output: Because.", out)

    def test_slash_command_with_human_origin(self):
        out = md([human("<command-message>statusline</command-message>\n<command-name>/statusline</command-name>")])
        self.assertIn("/statusline", out)

    def test_prose_mentioning_command_tag_keeps_its_text(self):
        out = md([human("Why does <command-name>/foo</command-name> break? Long explanation here.")])
        self.assertIn("Long explanation here.", out)

    def test_first_prompt_skips_commands(self):
        conv = cccp.Conversation([plain("<command-name>/clear</command-name>"), human("real question")])
        conv.build()
        self.assertEqual(conv.first_prompt, "real question")
        self.assertEqual(conv.first_any, "/clear")

    def test_headings_in_replies_are_demoted(self):
        out = md([said("# Title\n## Part\n```\n## not a heading\n```\n#### small")])
        self.assertIn("#### Title\n#### Part", out)
        self.assertIn("```\n## not a heading\n```", out)
        self.assertEqual([l for l in out.splitlines() if l.startswith("## ")], ["## Claude", "## not a heading"])

    def test_pasted_image_not_marked_twice(self):
        rec = human("")
        rec["message"]["content"] = [{"type": "text", "text": "[Image #1] look"}, {"type": "image", "source": {}}]
        self.assertNotIn("[image]", md([rec]))

    def test_image_placeholder(self):
        rec = human("")
        rec["message"]["content"] = [{"type": "image", "source": {}}, {"type": "text", "text": "see this"}]
        self.assertIn("see this\n\n[image]", md([rec]))

    def test_interrupt_and_meta_dropped(self):
        out = md([plain("[Request interrupted by user]"), plain("caveat", isMeta=True)])
        self.assertEqual(out.strip(), "")

    def test_rejected_plan_with_and_without_words(self):
        rej = cccp.REJECTED + " The tool use was rejected."
        out = md([
            call("ExitPlanMode", "p1", plan="Plan A"),
            result("p1", rej + " To tell you how to proceed, the user said:\nreview it first", is_error=True),
            call("ExitPlanMode", "p2", plan="Plan B"),
            result("p2", rej + " STOP what you are doing.", is_error=True),
            call("ExitPlanMode", "p3", plan="Plan C"),
            result("p3", "User has approved your plan. You can now start coding."),
        ])
        self.assertIn("### Plan (rejected)\n\nPlan A", out)
        self.assertIn("(rejected plan) review it first", out)
        self.assertIn("> plan rejected", out)
        self.assertIn("### Plan (approved)\n\nPlan C", out)

    def test_failed_bash_is_not_me(self):
        out = md([call("Bash", "b1", command="false", description="Fail"),
                  result("b1", "Exit code 1", is_error=True)])
        self.assertNotIn("## Me", out)

    def test_question_answers(self):
        tur = {"questions": [{"question": "Which?"}], "answers": {"Which?": "Python"}}
        out = md([call("AskUserQuestion", "q1", questions=[]), result("q1", "answered", tur=tur)])
        self.assertIn("**Q:** Which?\n\n**A:** Python", out)

    def test_compaction(self):
        out = md([{"type": "system", "subtype": "compact_boundary"},
                  plain("Summary of earlier work", isCompactSummary=True)])
        self.assertIn("(context compacted)", out)
        self.assertIn("<details>", out)
        self.assertIn("Summary of earlier work", out)

    def test_tool_lines_and_collapse(self):
        recs = [call("Read", "r1", file_path=CWD + "/src/a.ts")]
        recs += [call("Bash", "b%d" % i, command="git log -S cart%d" % i, description="Search history") for i in range(5)]
        recs += [call("Bash", "c%d" % i, command="rg foo%d" % i, description="Find foo %d" % i) for i in range(4)]
        recs += [call("Grep", "g%d" % i, pattern="foo%d" % i) for i in range(2)]
        recs += [call("Bash", "d1", command="echo `date`")]
        out = md(recs)
        self.assertIn("> Read: src/a.ts", out)
        self.assertIn("> Bash ×5: Search history: `git log -S cart0` (first of 5)", out)
        self.assertIn("> Bash: Find foo 0: `rg foo0`\n> Bash: Find foo 1: `rg foo1`", out)
        self.assertIn("> Grep: foo0\n> Grep: foo1\n> Bash: `` echo `date` ``", out)


class TestReports(unittest.TestCase):
    def launch(self, aid, desc, tid):
        return [call("Agent", tid, description=desc, prompt="go", run_in_background=True),
                result(tid, "Async agent launched successfully.",
                       tur={"status": "async_launched", "agentId": aid, "description": desc})]

    def test_foreground_report(self):
        out = md([call("Agent", "t1", description="Look", prompt="go"),
                  result("t1", "delivered", tur={"agentId": "a1", "description": "Look",
                                                 "handbackReport": {"text": "found it", "toolUseId": "x"}})])
        self.assertIn("→ report below", out)
        self.assertIn("### Report: Look\n\nfound it", out)

    def test_peer_handback_matched_by_agent_id_and_notification_ignored(self):
        out = md(self.launch("a1", "Review", "t1") + [
            peer("a1", report="[harness: subagent output matched x]\nall good"),
            notification("a1", "all good (again)"),
        ])
        self.assertIn("(background)", out)
        self.assertIn("### Report: Review\n\nall good", out)
        self.assertEqual(out.count("### Report"), 1)
        self.assertNotIn("harness", out)

    def test_queued_peer_attachment_report(self):
        out = md(self.launch("a2", "Gaps", "t2") + [
            queued("peer", "<agent-message from=\"a2\">\n  indented preamble", **{
                "from": "a2", "handbackReportText": "the gaps"})])
        self.assertIn("### Report: Gaps\n\nthe gaps", out)
        self.assertNotIn("preamble", out)

    def test_foreground_report_also_queued_as_peer_shown_once(self):
        out = md([call("Agent", "t1", description="Fetch", prompt="go"),
                  result("t1", "delivered", tur={"agentId": "a1", "description": "Fetch",
                                                 "handbackReport": {"text": "the page", "toolUseId": "x"}}),
                  queued("peer", "", **{"from": "a1", "handbackReportText": "the page"})])
        self.assertEqual(out.count("### Report: Fetch"), 1)

    def test_unmatched_report_label_from_agent_meta_or_summary(self):
        out = md([notification("zz9", "hello")], agent_desc={"zz9": "Side review"})
        self.assertIn("### Report: Side review", out)
        out = md([notification("zz8", "hi", summary='Agent "Quick look" finished')])
        self.assertIn("### Report: Quick look", out)

    def test_continued_agent_reports_twice(self):
        out = md(self.launch("a3", "Twice", "t3") + [peer("a3", report="first"), peer("a3", report="second")])
        self.assertEqual(out.count("### Report: Twice"), 2)

    def test_notification_report_last_one_wins_and_interim_skipped(self):
        out = md(self.launch("a4", "Bg", "t4") + [
            notification("a4", "This agent has not reported yet: waiting"),
            notification("a4", "early result"),
            notification("a4", "final result"),
        ])
        self.assertIn("### Report: Bg\n\nfinal result", out)
        self.assertNotIn("early result", out)
        self.assertNotIn("not reported yet", out)

    def test_unmatched_report_is_shown(self):
        out = md([notification("zz9", "side agent says hi", summary="Agent \"x\" finished")])
        self.assertIn("side agent says hi", out)

    def test_peer_message_without_report(self):
        out = md([peer("a5", body="quick question")])
        self.assertIn("### Message from agent", out)
        self.assertIn("quick question", out)

    def test_plain_notification_line(self):
        out = md([notification("bx1", None, summary="Background command done")])
        self.assertIn("> [notification: Background command done]", out)

    def test_workflow_result_from_json(self):
        wf = {"taskId": "w1", "workflowName": "audit", "result": {"verdict": "ok"}}
        out = md([call("Workflow", "wfc", script="..."),
                  result("wfc", "Workflow launched", tur={"status": "async_launched", "taskId": "w1",
                                                          "workflowName": "audit", "summary": "Audit all"}),
                  notification("w1", "truncated…")], workflows={"w1": wf})
        self.assertIn("> Workflow audit: Audit all (background)", out)
        self.assertIn("### Workflow result: audit", out)
        self.assertIn("**verdict:** ok", out)
        self.assertNotIn("truncated", out)


# --- helpers ------------------------------------------------------------------

class TestHelpers(unittest.TestCase):
    def test_parse_ts_z_on_39(self):
        self.assertIsNotNone(cccp.parse_ts("2026-12-02T01:09:39.353Z"))

    def test_out_name(self):
        self.assertEqual(cccp.out_name(str(HOME), HOME), "home")
        self.assertEqual(cccp.out_name(CWD, HOME), "code-shop")
        self.assertEqual(cccp.out_name("/tmp/x", HOME), "root-tmp-x")

    def test_lenient_jsonl(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.jsonl"
            p.write_text('{"a": 1}\nnot json\n{"b": 2')
            self.assertEqual(cccp.load_jsonl(p), [{"a": 1}])

    def test_index_links_with_spaces(self):
        self.assertEqual(cccp.md_link("t", "a b/c d.md"), "[t](<a b/c d.md>)")


# --- whole builds ---------------------------------------------------------------

def write_jsonl(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n")


class BuildCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.home = self.tmp / "home"
        self.src = self.home / ".claude" / "projects"
        self.dst = self.home / "Documents" / "claude-transcripts"
        shop = str(self.home / "code" / "shop")
        proj = self.src / cccp.slugify(shop)
        # session starts in a subfolder, then moves: the folder name must still come from the matching cwd
        write_jsonl(proj / "s1.jsonl", [
            human("fix the cart", ts="2026-12-01T01:00:00Z", cwd=shop + "/web"),
            said("on it", ts="2026-12-01T01:01:00Z", cwd=shop),
            {"type": "custom-title", "customTitle": "Cart fix"},
        ])
        write_jsonl(proj / "s2.jsonl", [human("second", ts="2026-12-02T01:00:00Z", cwd=shop)])
        (proj / "s2").mkdir()
        (proj / "s2" / "custom-title.json").write_text(json.dumps({"customTitle": "From file"}))
        for aid in ("aaaa1111x", "bbbb2222y"):  # same description, different agents
            write_jsonl(proj / "s1" / "subagents" / ("agent-%s.jsonl" % aid), [plain("do it"), said("done")])
            (proj / "s1" / "subagents" / ("agent-%s.meta.json" % aid)).write_text(
                json.dumps({"agentType": "general-purpose", "description": "Same job"}))
        (proj / "memory").mkdir()
        (proj / "memory" / "note.md").write_text("remember this")
        write_jsonl(self.src / cccp.slugify(str(self.home)) / "h1.jsonl", [human("hi", cwd=str(self.home))])

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_build(self, minute):
        return cccp.build(src=self.src, dst=self.dst, home=self.home, now=dt.datetime(2026, 12, 3, 9, minute, 0))


class TestBuild(BuildCase):
    def test_empty_session_skipped(self):
        proj = self.src / cccp.slugify(str(self.home / "code" / "shop"))
        write_jsonl(proj / "empty.jsonl", [{"type": "permission-mode", "permissionMode": "default"}])
        self.run_build(0)
        self.assertFalse(any("(empty)" in p.name for p in (self.dst / "code-shop").glob("*.md")))

    def test_projects_with_same_name_kept_apart(self):
        other = self.src / "-other-folder-name"
        write_jsonl(other / "o1.jsonl", [human("hey", cwd=str(self.home / "code" / "shop"))])
        self.run_build(0)
        self.assertEqual(len(list(self.dst.glob("code-shop*"))), 2)

    def test_moved_folder_named_from_claude_json(self):
        # after claude-mv: the session folder carries the new slug, its sessions still the old cwd
        new = str(self.home / "work" / "shop")
        old_folder = self.src / cccp.slugify(str(self.home / "code" / "shop"))
        old_folder.rename(self.src / cccp.slugify(new))
        Path(new).mkdir(parents=True)
        (Path(new) / "CLAUDE.md").write_text("repo rules")
        (self.home / ".claude.json").write_text(json.dumps({"projects": {new: {}}}))
        self.run_build(0)
        self.assertFalse((self.dst / "code-shop").exists())
        self.assertEqual((self.dst / "work-shop" / "CLAUDE.md").read_text(), "repo rules")
        self.assertEqual(len(list((self.dst / "work-shop").glob("*.md"))), 3)

    def test_matching_cwd_beats_claude_json_key(self):
        shop = str(self.home / "code" / "shop")
        other = self.home / "code-shop"  # same slug as code/shop, an existing folder
        other.mkdir()
        (self.home / ".claude.json").write_text(json.dumps({"projects": {str(other): {}}}))
        self.run_build(0)
        self.assertTrue((self.dst / "code-shop").is_dir())
        p = [x for x in cccp.discover_projects(self.src, self.home) if x.folder.name == cccp.slugify(shop)][0]
        self.assertEqual(p.path, shop)

    def test_shared_slug_prefers_existing_key(self):
        new = self.home / "work" / "shop"
        new.mkdir(parents=True)
        folder = self.src / cccp.slugify(str(self.home / "code" / "shop"))
        folder.rename(self.src / cccp.slugify(str(new)))
        stale = str(self.home / "work-shop")  # same slug, gone, listed first so order alone can't pass
        (self.home / ".claude.json").write_text(json.dumps({"projects": {stale: {}, str(new): {}}}))
        p = [x for x in cccp.discover_projects(self.src, self.home) if x.folder.name == cccp.slugify(str(new))][0]
        self.assertEqual(p.path, str(new))

    def test_malformed_claude_json_is_ignored(self):
        for text in ('{"projects": 5}', "[1]", "{broken"):
            (self.home / ".claude.json").write_text(text)
            self.assertEqual(cccp.known_project_paths(self.home), {})

    def test_slugify_matches_claude_code(self):
        self.assertEqual(cccp.slugify("/a/\U0001F4C1x"), "-a---x")
        path = "/private/tmp/claude-501/s/069616968045/scratchpad/slugtest/" + "/".join(
            "segment-%02d-abcdefghij" % i for i in range(10))
        self.assertTrue(cccp.slugify(path).endswith("-segment-0-6oyyzk"))
        self.assertEqual(len(cccp.slugify(path)), 207)

    def test_index_points_at_old_readme(self):
        self.run_build(0)
        self.assertIn("`.old/README.md`", (self.dst / "INDEX.md").read_text())

    def test_layout_titles_agents_index(self):
        self.run_build(0)
        shop = self.dst / "code-shop"
        names = sorted(p.name for p in shop.glob("*.md"))
        self.assertEqual(len(names), 2)
        self.assertEqual(names, ["2026-12-01 s1.md", "2026-12-02 s2.md"])
        self.assertTrue((shop / "2026-12-01 s1.md").read_text().startswith("# Cart fix\n"))
        self.assertTrue((shop / "2026-12-02 s2.md").read_text().startswith("# From file\n"))
        agents = list(shop.glob("*/agents/*.md"))
        self.assertEqual(len(agents), 2)
        self.assertTrue((self.dst / "home").is_dir())
        self.assertEqual((shop / "memory" / "note.md").read_text(), "remember this")
        index = (self.dst / "INDEX.md").read_text()
        self.assertIn("code-shop/", index)
        self.assertIn("](<code-shop/", index)
        self.assertIn("Ignore `.old/`", index)

    def test_rotation_cull_and_first_run_without_built_at(self):
        legacy = self.dst / "recipe-vault"
        legacy.mkdir(parents=True)
        (legacy / "x.md").write_text("old cct output")
        past = time.mktime(dt.datetime(2026, 12, 2, 8, 0, 0).timetuple())
        os.utime(legacy, (past, past))

        self.run_build(0)
        self.run_build(5)
        olds = sorted(p.name for p in (self.dst / ".old").iterdir())
        self.assertEqual(olds, ["2026-12-02T08-00-00", "2026-12-03T09-00-00"])
        self.assertTrue((self.dst / ".old" / "2026-12-02T08-00-00" / "recipe-vault" / "x.md").exists())
        self.assertTrue((self.dst / ".old" / "2026-12-03T09-00-00" / "INDEX.md").exists())
        self.assertEqual((self.dst / ".built-at").read_text().strip(), "2026-12-03T09-05-00")

        gone = cccp.cull(self.dst, 1)
        self.assertEqual([p.name for p in gone], ["2026-12-02T08-00-00"])
        self.assertEqual([p.name for p in (self.dst / ".old").iterdir()], ["2026-12-03T09-00-00"])
        with self.assertRaises(ValueError):
            cccp.cull(self.dst, -1)
        self.assertEqual(cccp.cull(self.dst, 5), [])
        self.assertEqual(len(cccp.cull(self.dst, 0)), 1)
        self.assertEqual(list((self.dst / ".old").iterdir()), [])

    def test_bad_built_at_falls_back_to_mtime(self):
        self.run_build(0)
        (self.dst / ".built-at").write_text("../../escape")
        self.run_build(5)
        self.assertEqual([p.parent for p in (self.dst / ".old").iterdir()], [self.dst / ".old"])
        self.assertFalse((self.tmp / "escape").exists())

    def test_interrupted_move_says_where_files_are(self):
        self.run_build(0)
        (self.dst / "code-shop" / "marker.txt").write_text("from build 1")
        real_move, calls = shutil.move, []

        def flaky(a, b):
            calls.append(a)
            if len(calls) == 3:
                raise OSError("disk hiccup")
            return real_move(a, b)
        err = io.StringIO()
        cccp.shutil.move = flaky
        try:
            with contextlib.redirect_stderr(err), self.assertRaises(OSError):
                self.run_build(5)
        finally:
            cccp.shutil.move = real_move
        self.assertIn("previous output:", err.getvalue())
        self.assertIn("new output:", err.getvalue())
        # nothing lost: the first build's marker is in the output or .old, and the new tree is kept
        marked = [p for p in self.dst.rglob("marker.txt") if ".building-" not in str(p)]
        self.assertEqual(len(marked), 1)
        self.assertEqual(len(list(self.dst.glob(".building-*"))), 1)

    def test_failed_build_leaves_output_untouched(self):
        self.run_build(0)
        before = (self.dst / "INDEX.md").read_text()
        original = cccp.render_index
        cccp.render_index = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
        try:
            with self.assertRaises(RuntimeError):
                self.run_build(5)
        finally:
            cccp.render_index = original
        self.assertEqual((self.dst / "INDEX.md").read_text(), before)
        self.assertEqual(list(self.dst.glob(".building-*")), [])
        self.assertFalse((self.dst / ".old").exists())


class TestMain(BuildCase):
    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        old = cccp.SRC, cccp.DST, cccp.HOME
        cccp.SRC, cccp.DST, cccp.HOME = self.src, self.dst, self.home
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                try:
                    code = cccp.main(list(argv))
                except SystemExit as exc:
                    code = exc.code
        finally:
            cccp.SRC, cccp.DST, cccp.HOME = old
        return code, out.getvalue(), err.getvalue()

    def test_build_and_cull(self):
        code, out, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("2 projects", out)
        code, out, _ = self.run_main("--cull", "0")
        self.assertEqual(code, 0)
        self.assertIn("0 old build(s) deleted", out)

    def test_negative_cull_is_an_error(self):
        code, _, err = self.run_main("--cull", "-1")
        self.assertEqual(code, 2)
        self.assertIn("0 or more", err)

    def test_missing_source(self):
        shutil.rmtree(self.src)
        code, _, err = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("no transcripts", err)


if __name__ == "__main__":
    unittest.main()

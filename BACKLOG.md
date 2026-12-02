# Backlog

Nits and ideas from code review that weren't worth doing yet. None of them lose data or break the output.

## Features

- A `--watch` argument that keeps cccp running and auto-updating `~/Documents/claude-transcripts` in realtime.
- A config (gitignored, with .example template) file that moves hardcoded things (e.g. output directory) into user-editable settings.

## Output

- If total size of `.old` is > 100MB (or whatever is set in config, once that is implemented), consider suggesting a `--cull`.
- **Compaction summaries are large.** Each is 15–27 KB and repeats the transcript, and an LLM reader still reads `<details>` blocks. Consider cutting them to the first N lines.
- **Rejected plans are kept in full.** There are 11 so far, often nearly the same as the plan approved after them. Consider a short diff or only their first lines.
- **Workflow agents are sorted by agent id.** Journal order or phase order would read better, in the workflow file and in the session header.
- **The session header lists subagent links on one long line.** 13 links in 1a2b3c4d. A bulleted list would read better.
- **INDEX has no "worked in" column.** A session started in `~` that worked in a repo can't be found from the index by the repo's name.
- **Agent prompts start with harness boilerplate.** About 600 characters of "[Workflow harness — …]" come before the real task. Strip or shorten that preamble.
- **Fork agents are labelled wrongly** (for example 5e6f7a8b). The parent's inherited question and answer show as the prompt and reply, and the fork's real instruction (`<fork-boilerplate>`, after the first reply) is dropped.
- **The `/code-review` side agent shows no prompt** (9c0d1e2f). Its prompt is an `isMeta` record.
- **`render_value`:** multi-line strings nested inside lists aren't indented, so nested lists can break. Code in them is then unfenced, so `demote()` turns `#` comments into `####` (for example in the proschi-continuity-audit workflow result).
- **`demote()` fence tracking is simple.** It toggles on any line starting with three backticks, so a four-backtick fence around a three-backtick block confuses it. It ignores `~~~` fences and headings indented 1–3 spaces. This only affects how code is displayed; nothing is lost.
- **`local_command` records holding only `<local-command-stderr>`** are dropped.
- **First messages starting with `/`** (for example a pasted path) are treated as commands when choosing the title and first message.
- **Not rendered:** `away_summary` (75) and `scheduled_task_fire` (1) records are dropped. Check whether either is worth showing.

## Build

- **Stale `.building-*` folders** left by a crash are never removed, and `du()` counts them. `--cull` could clean them up.
- **No lock against two runs at once.** Two concurrent rotations could nest folders or fail partway. No data would be lost. An `fcntl.flock` on `dst/.lock` would prevent it.
- **`cull` prints only after deleting.** A failed `rmtree` shows a traceback and nothing about what was already deleted. Print each deletion as it happens.
- **Local-time folder names repeat** for one hour a year when daylight saving ends, so `cull` could keep the wrong build. This is negligible.

## Code

- **A failed `old_dir.mkdir` in `rotate()`** still prints "previous output: <old_dir>", even though nothing was moved there.
- **Skipping an empty session** also skips any subagents or workflows it has, without saying so. This hasn't happened in the real data.
- **Tests:** `test_bad_built_at`'s parent check is vacuous; the escape check is the one that matters. The `cccp.shutil.move` patch is process-wide; `mock.patch.object` would read better.
- **Tests use `SourceFileLoader.load_module()`,** which is deprecated in newer Pythons. Switch to `importlib.util.spec_from_loader` plus `module_from_spec` when moving past 3.9.
- **Style differs from prex.** prex uses f-strings and `os.path`; cccp uses `%`-formatting and pathlib. It's harmless.

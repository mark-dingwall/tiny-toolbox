# claude-mv

Move folders and take their Claude Code sessions, memory and settings with them.

Claude Code keeps four things per folder, all keyed by the folder's absolute path:

- **sessions and memory:** `~/.claude/projects/<slug of the path>/`
- **settings** (trust, allowed tools, MCP servers): `~/.claude.json` → `projects["<path>"]`
- **GitHub checkouts:** `~/.claude.json` → `githubRepoPaths`
- **prompt history:** `~/.claude/history.jsonl` → each entry's `project`

A plain `mv` leaves all of them behind. `/resume` and `claude --continue` then don't find the folder's sessions, its memory is gone and Claude asks to trust it again. `claude-mv` moves them together. It is standard-library Python 3.9+ with no dependencies.

## Install

```sh
make test
make install   # links ~/.local/bin/claude-mv to this folder's script
```

## Use

```sh
claude-mv SRC... DEST_DIR            # dry run: shows what would move, changes nothing
claude-mv --apply SRC... DEST_DIR    # does it
```

It works like `mv SRC... DEST_DIR`: each SRC moves *into* DEST_DIR, which is created if it's missing. To rename a folder in place, move it into a new parent folder and rename it there by hand.

Already moved a folder with plain `mv`? Move it back first, then use `claude-mv`.

Quit any Claude Code session running inside a folder being moved: `claude-mv` refuses while one is. Sessions running elsewhere can stay open, because Claude Code re-reads `~/.claude.json` under a lock before it saves.

## What it does

1. Checks everything before changing anything. If any check fails, nothing changes. It refuses when:
   - a SRC is missing, is not a folder, or is already in DEST_DIR
   - the destination already exists, or two SRCs would land on the same name (ignoring case, as macOS does)
   - a SRC is inside another SRC
   - a path starts with a quoted `~`, which the shell didn't expand
   - `~/.claude.json` can't be read
   - merging into an existing session folder would overwrite a file
   - the move would cross to another disk
   - a session runs inside a SRC
   - two session folders or settings entries would land on the same name
   - a session folder holds sessions of a moved path and of one that isn't moved
2. Backs up `~/.claude.json`, `history.jsonl` and the affected session folders to `~/.claude/backups/claude-mv/<time>/`. It also writes a `moves.json` record there: each folder, session folder, settings key and `githubRepoPaths` entry that moves. The backup is built aside and renamed into place, so it is either complete or absent.
3. Moves each folder into DEST_DIR.
4. Renames the session folder of the moved folder and of each subfolder that has sessions of its own. If a session folder with the new name already exists, the two are merged.
5. Updates the moved paths in `~/.claude.json`: `projects` keys and `githubRepoPaths`.
6. Updates the `project` of moved entries in `history.jsonl`, keeping lines that other sessions append meanwhile. This is best effort: if the file can't be read or written, you get a note and everything else stays done.
7. Lists what will still point at the old path, for you to fix by hand: memory files, other parts of `~/.claude.json` (such as MCP server arguments), and git worktrees in SRC or a few levels below it, which record absolute paths (`git worktree repair` fixes them). The dry run shows these too.

If anything in steps 3–5 fails, or you press Ctrl-C, close the terminal or kill the process, every change is undone in reverse. From the backup on, signals are held back until the step in progress finishes, so no step is cut in half and the undo itself can't be interrupted (`kill -9` can't be held back). Signals that were already ignored, as under `nohup`, stay ignored. Writing `~/.claude.json` is the commit point: once it is written, the move is complete, and a signal that arrives later is reported after the run finishes.

If a run fails or is interrupted and everything was undone, its backup is removed too, since nothing changed.

Exit codes: 0 when done or for a clean dry run, 1 when something was refused or failed, and 2 for a usage error. When interrupted, `claude-mv` finishes or undoes the step in progress, then ends by that same signal (status 128 + its number, 130 for Ctrl-C), so a shell script or loop that ran it stops too.

Paths are matched the way Claude Code records them: symlinks resolved and spelled as on disk, in case and Unicode form. On macOS, `~/documents/App` therefore finds the data of `~/Documents/app`. On a case-sensitive disk only the exact name is used. A SRC that is itself a symlink moves as a link, like `mv`.

A session folder's path is worked out in two tiers. First come the `cwd`s its sessions recorded, followed through earlier `claude-mv` moves: they say whose sessions the folder holds. Only when none of those paths exists any more, as after a plain move, do `~/.claude.json` keys and the prompt history stand in. A path counts only if its slug is exactly the folder's name, and paths that still exist win over ones that don't. With no recorded path at all, an exact slug match is used. Slugs follow Claude Code's rules, including its 200-character cut with a hash. When two folders' paths share a slug (`my.app` and `my-app`), Claude Code gives them one session folder; `claude-mv` moves it with the folder whose sessions it holds and notes what the other one loses. Slug prefixes are never used, so moving `app` leaves `app-api` alone. The session `.jsonl` files are left as they are, because Claude Code resumes them fine with old `cwd` values.

## Undo

The backup's `moves.json` lists each folder, session folder, settings key and `githubRepoPaths` entry that moved.

1. Move each folder back.
2. For each session folder: if `merged` is false, rename it back. If `merged` is true, delete the merged folder and copy both the old and the new folder back from the backup's `projects/`.
3. Restore the `projects` keys and `githubRepoPaths` in `~/.claude.json` by hand, or copy the backup's `.claude.json` back with every Claude Code session quit. Copying it back also discards anything Claude saved since the move.
4. Copy the backup's `history.jsonl` back the same way, or leave it: it holds your past prompts (up-arrow recall).

After undoing by hand, delete that backup's `moves.json`: later runs read it as a move that happened.

If a run stopped and could not undo everything, it says what is left, and its backup is kept with the record renamed to `moves.undo-failed.json` (so later runs ignore it) and the list in `UNDO-FAILED.txt`. Finish those changes by hand using the steps above.

Running `claude-mv --apply` the other way also works when no session folder was merged. Later runs read earlier backups' `moves.json`, so a folder can be moved again and its session folders are still found.

Backups hold full copies of the session folders. Delete them from `~/.claude/backups/claude-mv/` once you're happy with the move. Keep `moves.json` (or the whole backup folder) if you might move the same folders again.

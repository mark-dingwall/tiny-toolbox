# cccp

> **CCCP: Your prompts are being watched. For your own good, comrade.** ☭👁️

**C**opy-**C**onvert-**C**laude-**P**rompts. `cccp` turns every Claude Code transcript in `~/.claude/projects` into readable markdown in `~/Documents/claude-transcripts/`. The Claude desktop app, in voice mode for example, can then read and talk about past sessions. It can't read `~/.claude` itself.

Everything stays on your machine. `cccp` only reads local files and writes local files. It's one Python script with no dependencies beyond the standard library.

## Install

Requires Python 3.9+ (the `python3` that comes with macOS is fine).

```sh
make install   # links ~/.local/bin/cccp to this folder's script
make test
```

## Use

```sh
cccp              # rebuild everything
cccp --cull N     # delete old builds in .old/, keeping the N newest
```

Every run rebuilds all projects from scratch. The previous build moves to `.old/<when it was built>/`, so nothing is overwritten until you cull it. A build that fails leaves the current output alone.

To use it with Claude desktop, give the app access to `~/Documents/claude-transcripts` and start with `INDEX.md`.

## Output

```
~/Documents/claude-transcripts/
├── INDEX.md                         every project and session, newest first, plus "how to read these files"
├── _global/CLAUDE.md                your global Claude Code instructions
├── Documents-recipe-vault/          one folder per project, named by its path under ~ ("home" for ~ itself)
│   ├── CLAUDE.md                    the repo's own CLAUDE.md, if it has one
│   ├── memory/*.md                  Claude Code's saved memories for the project
│   ├── 2026-12-02 1a2b3c4d.md       a session: start date + id (stable across builds); title on line 1
│   └── 2026-12-02 1a2b3c4d/
│       ├── agents/<label> (<id>).md       each subagent's own transcript
│       └── workflows/<name> (<id>).md     each workflow: phases, agents, result
├── .built-at
└── .old/<timestamp>/                previous builds
```

## What a session file contains

The focus is the conversation:

- **`## Me (HH:MM)`**: what you typed. This includes messages typed while Claude was busy, `/slash` commands, `!shell` commands with their output, and your reasons for rejecting a plan.
- **`## Claude`**: Claude's replies.
- **`> Tool: what`**: one terse line per tool call, such as ``> Bash: Search history: `git log -S cart` `` or `> Read: src/cart.ts`. Shell commands show both the description and the command itself. When more than 3 calls in a row have the same tool and description, they become one line (`> Bash ×7: …`).
- **Kept in full**:
  - plans Claude proposed, and whether they were approved or rejected
  - questions Claude asked and your answers
  - the final report of every subagent and workflow, whichever way it was delivered
- **Left out**:
  - tool output
  - thinking
  - system reminders
  - attachments
  - Claude Code's bookkeeping records

Known quirk: if you edited or rewound a message, both versions can appear, because records are rendered in file order.

## Privacy

Transcripts contain whatever Claude Code read, including code and command output. `cccp` copies that text into `~/Documents/claude-transcripts`. If your Documents folder syncs to iCloud or similar, the transcripts go with it.

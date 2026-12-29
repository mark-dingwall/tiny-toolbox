# tiny-toolbox

Small command-line tools for working with LLM agents. Each has its own folder, README and tests.

| Tool | What it does |
|---|---|
| [cccp](cccp/README.md) | Turns Claude Code transcripts into readable markdown |
| [claude-mv](claude-mv/README.md) | Moves folders along with their Claude Code sessions, memory and settings |
| [prex](prex/README.md) | A local index of your Proschi diagrams |

They're Python 3.9+ scripts that use only the standard library. `prex` also needs the `proschi` CLI and viewer.

## Install

```sh
make test
make install   # links every tool into ~/.local/bin
```

The links point into this checkout, so edits take effect straight away. If you move the checkout, run `make install` again. To work on one tool, run `make test` or `make install` in its folder.

## Shared code

`shared/claude_paths.py` holds Claude Code's rules for naming session folders, used by `cccp` and `claude-mv`. `shared/load_script.py` lets tests import a command that has no `.py` extension.

Move code there when a second tool needs it. Run the root `make test` after changing it, because it runs every tool's tests.

## Add a tool

1. Make a folder with the command, a `README.md`, a `Makefile` and `tests/`. Copy the `Makefile` from another tool and change the name.
2. Add it to `TOOLS` in the root `Makefile` and in `shared/tests/test_shared.py`, and to the table above.

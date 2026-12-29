# prex

A local index of your [Proschi](https://proschi.app/) diagrams. Run `prex` and a page opens listing every `.proschi` file in your folders. Each one shows a small picture of the diagram, its title, where it lives, its use cases and whether it passes `proschi check`. Click one to open it in the Proschi viewer.

Everything stays on your machine. prex serves the Proschi web viewer from your disk on 127.0.0.1 and builds viewer links itself, so a diagram never goes to proschi.app. That matters when diagrams describe internal systems.

It's one Python script with no dependencies beyond the standard library.

## Install

Requires Python 3.9+, the [`proschi` CLI](https://www.npmjs.com/package/proschi) (`npm install -g proschi`) and a copy of the Proschi web viewer. By default that's the one bundled with the `codebase-to-proschi` Claude skill.

```sh
make install   # links ~/.local/bin/prex to this folder's script
make test
```

## Use

```sh
prex                 # open the index (starts the server if it isn't running)
prex ~/code/thing    # also list a folder, for this view
prex --all           # list everything, ignoring [exclude] and .gitignore
prex --status        # is it running, and what does it scan
prex --stop          # stop the server
```

On the page:
- Type to filter by title, path or use case.
- `/` jumps to the search box, ↑ and ↓ move between diagrams, and Enter opens one.
- The list is rebuilt every time you load the page, so new and edited diagrams show up straight away.

## Configure

The first run creates `~/.config/prex/config` from `config.example`:

- **`[dirs]`:** the folders to scan, recursively.
- **`[exclude]`:** what to skip. A bare name (such as `node_modules`) skips that name anywhere; a path skips everything under it. Folders you pass on the command line are scanned even if they're under an excluded path.
- **`[options]`:**
  - `gitignore`: skip files git ignores.
  - `viewer`: where the Proschi web viewer lives.
  - `thumbnails`: draw diagram pictures.

## How it works

- **The server:** `prex` starts a small server on 127.0.0.1:8766 in the background, and opens it in your browser.
- **The index:** each load scans the folders, runs one `proschi check` over all the files, and reads titles and use cases straight from the source.
- **Pictures:** `proschi render` draws them on first view, and they're cached in `~/.cache/prex`.
- **Opening a diagram:** a click builds a viewer link containing the diagram and every file it pulls in (`system … from` and `import`), then redirects to the viewer on the same server.

### Versions

If you keep earlier copies of a diagram, name them `<name>.<label>.proschi`, for example `checkout.pre-review1.proschi` next to `checkout.proschi`. prex shows them under the main diagram's card as "N other versions" instead of as separate cards.

- **Where copies can live:** in any folder of the same repo, or the same scanned folder if there's no repo.
- **Several files with the same name:** if there's more than one `<name>.proschi`, a copy goes with the one in its own folder. If none is there, it gets its own card.
- **Labels:** a label may contain dots, and names that already have dots work (`my.service.old.proschi` folds under `my.service.proschi`).
- **Copies newer than the main file:** these are marked "newer".
- **Searching:** finds copies by label or path, and opens the list when a copy is what matched.
- **Git-ignored folders:** copies in them only appear with `prex --all`.

Only `.proschi` files inside folders prex scans can be opened. Requests addressed to any other hostname are refused, which blocks DNS rebinding.

## Limitations

- **Port:** fixed at 8766. If something else holds it, prex says so and stops.
- **Counts:** node counts are approximate; they come from the source text, not a full parse.
- **Unusual characters:** a diagram with characters outside the Basic Multilingual Plane (such as emoji) may not open exactly as written.
- **The viewer:** prex shows whatever version of the Proschi viewer you point it at. The copy bundled with `codebase-to-proschi` plays several replies that close together outermost-first.

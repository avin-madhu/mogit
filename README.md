# mogit

A branch-first git TUI, built with [Textual](https://textual.textualize.io/).

![mogit](docs/screenshot.svg)

## What it does

- **Branch status at a glance.** Every branch shows where it stands against its upstream
  (`✓ synced`, `↑2 to push`, `↓3 to pull`, diverged, `gone`, `local only`) and against
  your base branch (`+4 -2`, or a `merged` pill when it is safe to delete).
- **Fast branch actions.** Switch, create, rename, delete, fetch, pull, push, merge and
  rebase are one key each. Undo brings deleted branches back.
- **Three views.** Local branches, remote branches, and a Cleanup tab.
- **Cleanup tab.** Lists the local branches that are merged into the base branch or have
  no branch on any remote, and deletes them in bulk.
- **Detail pane.** Divergence bar, diff size, and the commits that are not in the base
  branch yet.
- **Themes.** Eight colour themes with a live preview; your choice is remembered.
- **Art tile.** A rotating 3D shape drawn in shaded ASCII, for fun. It can be enlarged or
  switched off.

The full reference is in the [guide](docs/guide.md): every feature, command and key.

## Install

Needs Python 3.13+ and git 2.23+ (2.41+ for the ahead/behind-base column).

With pip, straight from GitHub:

```
pip install "git+https://github.com/avin-madhu/mogit.git"
```

With [uv](https://docs.astral.sh/uv/), as a global command in its own environment:

```
uv tool install git+https://github.com/avin-madhu/mogit.git
```

From a checkout:

```
git clone https://github.com/avin-madhu/mogit.git
cd mogit
uv run mogit --demo
```

On a network that inspects TLS traffic, set `UV_NATIVE_TLS=1` before uv commands, or add
`--use-feature=truststore` to pip commands.

## Commands

| Command | What it does |
| --- | --- |
| `mogit` | Open the repository in the current directory |
| `mogit path/to/repo` | Open another repository |
| `mogit --demo` | Open a throwaway repository with branches in every state |
| `mogit --theme NAME` | Use a theme for this run: `midnight`, `mocha`, `dracula`, `nord`, `gruvbox`, `neon`, `phosphor`, `paper` |
| `mogit --no-art` | Hide the art tile for this run |
| `mogit --version` | Print the version |

## Keys

| Key | Action |
| --- | --- |
| `↑` `↓` / `j` `k`, `g` `G` | Move, first / last |
| `tab` / `shift+tab` | Next / previous view |
| `1` `2` `3` | Local / Remote / Cleanup |
| `/` | Filter (fuzzy; `esc` clears) |
| `enter` | Switch to the branch (remote branches get a tracking local branch) |
| `-` | Switch to the previous branch |
| `n` | New branch from the highlighted one |
| `r` | Rename |
| `d` | Delete the highlighted branch, or all marked ones |
| `u` | Undo the last delete |
| `space` | Mark / unmark for bulk delete |
| `x` | Mark every merged or gone branch |
| `a` | Cleanup view: mark everything |
| `f` | Fetch all remotes and prune |
| `p` | Pull the current branch, or fast-forward another without switching |
| `P` | Push (sets upstream on the first push) |
| `m` / `b` | Merge highlighted into current / rebase current onto highlighted |
| `A` | Abort a merge or rebase in progress |
| `t` | Theme picker |
| `v` / `V` | Art tile: small, large, off / next shape |
| `s` `i` `y` `R` | Sort, toggle side column, copy name, refresh |
| `?` | Help |
| `q` | Quit |

## Cleaning up branches

![The Cleanup tab](docs/cleanup.svg)

Press `3` for the Cleanup tab. It lists local branches that are **merged** into the base
branch, and branches with **no branch on a remote** (the remote branch was deleted, or
the branch was never pushed). Merged branches come first because deleting them loses
nothing.

A typical clean-up is `3` `f` `x` `d` `y`: open the tab, fetch, mark every merged or gone
branch, delete, confirm. `a` marks everything in the list, including branches whose
commits exist only on your machine; the delete dialog turns red for those. `u` undoes the
delete. [More in the guide.](docs/guide.md#cleaning-up-branches)

## Themes

![The theme picker](docs/themes.svg)

Press `t`, move through the list to preview each theme on the whole app, and press
`enter` to keep one. The choice is saved for next time.

## Art tile

![The art tile, enlarged](docs/art.svg)

The tile under the details plays a rotating 3D shape: a commit graph, a trefoil knot, a
torus or a double helix. `V` (or a click) changes the shape. `v` cycles the tile between
small, large and off. It pauses whenever it is not visible.

## Safety

- Deleting asks once, and the dialog turns red when the branch has commits that are not
  merged or not pushed.
- `u` restores deleted local branches (with their upstream) for as long as mogit stays
  open.
- If local changes block a switch, mogit offers to stash them first.
- Deleting a remote branch always asks, and the base branch cannot be deleted from the
  remote view.
- mogit never force-pushes.

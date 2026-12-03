# mogit
<p align="center">
  <img src="https://drive.google.com/file/d/1a2GmjdNhhboZ7f6eAPurZnTvWhZzYVRa/view?usp=drivesdk" alt="mogit logo" width="800">
</p>

A branch-first git TUI, built with [Textual](https://textual.textualize.io/).

![mogit](docs/screenshot.svg)

## What it does

- **Branch status at a glance.** Every branch shows where it stands against its upstream
  (`✓ synced`, `↑2 to push`, `↓3 to pull`, diverged, `gone`, `local only`) and against
  your base branch (`+4 -2`, or a `merged` pill when it is safe to delete).
- **Fast branch actions.** Switch, create, rename, delete, fetch, pull, push, merge and
  rebase are one key each. Undo brings deleted branches back.
- **Stage and commit.** The Changes tab lists what is staged and what is not, with a
  diff of each file. Stage or unstage with `space`, commit with `c` and a message.
- **Ten tabs.** Changes, Local, Remote, Cleanup, Graph, Stash, Tags, Worktrees, Reflog and
  Run, one number key each.
- **Commit graph.** Every branch and commit drawn as coloured lanes, with a details tile
  for the highlighted commit. Double-click a commit (or press `enter`) and your files
  move to that version; `-` brings you back.
- **Cleanup tab.** Lists the local branches that are merged into the base branch or have
  no branch on any remote, and deletes them in bulk.
- **Detail pane.** Divergence bar, diff size, and the commits that are not in the base
  branch yet.
- **3D graph.** The same graph as a rotating tower of helix lanes, one key away.
- **Diffs, blame and search.** Read any branch, commit, stash or your uncommitted changes
  as a unified or side-by-side diff; blame a file with an age heat bar; search every
  commit by message, author, code or file name.
- **History tools.** Amend the last commit with a checklist of files, squash, reorder,
  reword or drop commits in a visual history editor, and resolve merge conflicts block
  by block.
- **Stash, tags, worktrees, reflog.** Each has its own tab: apply and diff stashes, create
  and push tags, open another worktree in mogit, and undo back to any point in the reflog.
- **Run tab.** Start your backend and frontend from mogit and watch their logs side by
  side, with errors counted, URLs detected and a problems-only filter.
- **Pins, insights, auto-fetch.** Pin branches to the top, see branch statistics, and let
  mogit fetch in the background and tell you what changed.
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
| `0` | Changes: stage files and commit |
| `1` … `9` | Local / Remote / Cleanup / Graph / Stash / Tags / Worktrees / Reflog / Run |
| `c` | Commit (in the Graph: cherry-pick the commit) |
| `/` | Filter (fuzzy; `esc` clears) |
| `enter` | Switch to the branch (remote branches get a tracking local branch) |
| `-` | Go back to where you were before |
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
| `h`, `[` `]` | Graph: jump to where you are, previous / next branch tip |
| `z` | Graph: 3D view on or off (`←` `→` turn, `space` pauses) |
| `o` / `O` | Diff of the highlighted branch, commit, stash or tag / your uncommitted changes |
| `B` / `F` | Blame a file / search all commits |
| `e` / `E` | Amend the last commit / edit history (squash, reorder, reword, drop) |
| `C` | Resolve merge conflicts |
| `*` / `I` | Pin a branch to the top / branch insights |
| `S` / `T` | Stash your changes now / tag the highlighted commit |
| `W` | Background fetch: off, every 5, 15 or 30 minutes |
| `A` | Abort a merge, rebase or cherry-pick in progress |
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

## The commit graph

![The Graph tab](docs/graph.svg)

Press `4` for the Graph tab. Each line of work has its own lane and colour, pills name
the branches and tags, and the commits that are in your checked-out code are bright while
the rest are dimmed. The tile on the right shows the highlighted commit: full id, author,
date, message, parents, the branches that contain it and the files it changed.

Click a commit to select it. Double-click it, press `enter`, or click **Go here** in the
tile to move your files to that commit. If a branch points at the commit, mogit switches
to that branch; otherwise it checks out the commit on its own (detached), without moving
any branch. `-` takes you back. `n` starts a new branch from the commit, `c`
cherry-picks it, and `s` chooses between all branches, local branches and the current
branch. [More in the guide.](docs/guide.md#the-commit-graph)

![The 3D graph](docs/graph3d.svg)

Press `z` for the same graph in 3D: a turning tower where the first lane is the spine
and every branch winds around it as a helix. It is only a different view, so every key,
click and the commit tile work the same. `←` `→` turn it, `space` pauses it, `z` goes
back to the flat graph.

## Staging and committing

![The Changes tab](docs/changes.svg)

Press `0` (or click the change counts in the top bar) for the Changes tab. Files are
grouped under **Staged**, which goes into the next commit, and **Not staged**; the side
pane shows the highlighted file's diff. `space` stages or unstages a file, `enter` on a
group heading stages or unstages the whole group, `a` does everything at once, and `d`
discards a file's changes. The list follows edits you make in your editor.

`c` opens the commit dialog from any tab except the Graph: a summary line, an optional
description, and the files that go in. If nothing is staged it offers to commit every
change. Closing the dialog keeps what you wrote for next time.
[More in the guide.](docs/guide.md#staging-and-committing)

## Run and watch

![The Run tab](docs/run.svg)

Press `9` for the Run tab. Add the commands you use to start your project (`n` offers what
it finds: npm, pnpm, yarn or bun scripts, Django, FastAPI, Flask, Go, Cargo, docker
compose and Procfile entries), then start them with `enter`, or all at once with `a`.
Each service shows its state, uptime, the address it is listening on and how many errors
and warnings it has printed. The log pane follows the highlighted service, or every
service together on the **All logs** row, and stays pinned to the newest line until you
scroll up. `w` shows only errors and warnings, `/` filters, `o` opens the URL, `r`
restarts. Services keep running while you use the other tabs, and mogit stops them when
you quit. [More in the guide.](docs/guide.md#run-and-watch)

## Tools for everyday work

- `o` opens a diff for whatever is highlighted: what a branch would bring in, a commit, a
  stash or a tag. `O` shows your uncommitted changes. In the diff, `s` switches to side by
  side, `]` `[` jump between hunks and `b` blames the file.
- `B` blames a file. `enter` on a line shows its commit in the graph, `p` blames the
  version before it.
- `F` searches every commit by message, author, code (`git log -S`) or file name; `tab`
  changes what is searched.
- `e` amends the last commit: edit the message, tick files to add or remove. It warns
  when the commit is already pushed.
- `E` opens the history editor for the commits on your branch: `s` squash, `f` fixup,
  `d` drop, `r` reword, `J` `K` reorder, `enter` rewrites. Your changes are stashed and
  restored around it.
- `C` (or a merge that stops on conflicts) opens the conflict resolver: keep ours, theirs
  or both for each block, then `c` to continue.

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
- The history editor and amend warn before rewriting commits that are already pushed.
- "Undo to here" in the reflog uses `git reset --keep`, so uncommitted changes are never
  thrown away.
- mogit never force-pushes.

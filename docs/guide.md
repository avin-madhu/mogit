# mogit guide

Everything mogit can do, and the command or key for each thing.

- [Install](#install)
- [Commands](#commands)
- [The screen](#the-screen)
- [Reading branch status](#reading-branch-status)
- [Views: Local, Remote, Cleanup, Graph](#views-local-remote-cleanup-graph)
- [Working with branches](#working-with-branches)
- [Syncing with the remote](#syncing-with-the-remote)
- [Cleaning up branches](#cleaning-up-branches)
- [The commit graph](#the-commit-graph)
- [Themes](#themes)
- [The art tile](#the-art-tile)
- [Settings file](#settings-file)
- [Safety](#safety)
- [Every key](#every-key)
- [Troubleshooting](#troubleshooting)

## Install

mogit needs Python 3.13 or newer and git 2.23 or newer. Git 2.41 or newer adds the
ahead/behind-base column; on older versions that column is left empty.

| You want | Command |
| --- | --- |
| Install from GitHub with pip | `pip install "git+https://github.com/avin-madhu/mogit.git"` |
| Install from GitHub with uv, as a global command | `uv tool install git+https://github.com/avin-madhu/mogit.git` |
| Add it to a uv project | `uv add git+https://github.com/avin-madhu/mogit.git` |
| Install from a local checkout | `pip install .` or `uv tool install .` |
| Run from source without installing | `uv run mogit` (inside the checkout) |
| Update a uv tool install | `uv tool upgrade mogit` |
| Update a pip install | `pip install --upgrade --force-reinstall "git+https://github.com/avin-madhu/mogit.git"` |

On a network that inspects TLS traffic, set `UV_NATIVE_TLS=1` before uv commands, or add
`--use-feature=truststore` to pip commands, so the system certificate store is trusted.

## Commands

```
mogit [path] [--demo] [--theme NAME] [--no-art] [--version] [-h]
```

| Command | What it does |
| --- | --- |
| `mogit` | Open the repository in the current directory. Works from any subfolder. |
| `mogit path/to/repo` | Open another repository. |
| `mogit --demo` | Build a throwaway repository with branches in every state and open it. Nothing in your own repositories is touched. The folder it leaves behind is printed when you quit. |
| `mogit --theme NAME` | Use a theme for this run only: `midnight`, `mocha`, `dracula`, `nord`, `gruvbox`, `neon`, `phosphor` or `paper`. Press `t` inside mogit to pick one and keep it. |
| `mogit --no-art` | Hide the rotating 3D art tile for this run only. Press `v` inside mogit to turn it off for good. |
| `mogit --version` | Print the version. |
| `mogit -h` | Print the command-line help. |

If the folder is not a git repository, mogit prints git's message and exits with status 1.

## The screen

```
 mogit   repo  ›  ● current-branch  ↑2 to push   ~1 modified  ?1 untracked     base origin/main
╭ Local 9 │ Remote 7 │ Cleanup 3 ───────────────────╮ ╭ Details ─────────────────────╮
│  BRANCH             UPSTREAM      VS MAIN    AGE  │ │ name, last commit            │
│ ▌● feature/login    ↑2 to push    +4         25m  │ │ upstream status              │
│    feature/search   ↑2 ↓1         +3 -2       5d  │ │ divergence from base         │
│    fix/typo         gone          merged      4w  │ │ commits not in base          │
│                                                   │ ╰──────────────────────────────╯
│                                                   │ ╭ commit graph ────────────────╮
│                                                   │ │ rotating 3D art              │
╰───────────────────────────────────── sort: recent ╯ ╰──────────────────────────────╯
 enter Switch  n New  d Delete  space Mark  f Fetch  p Pull  P Push  / Filter  tab Views  t Theme
```

- **Top bar**: repository name, current branch and its upstream status, working-tree
  counts (`!` conflicted, `+` staged, `~` modified, `?` untracked), stash count (`≡`), a
  pill while a merge or rebase is in progress, and the base branch on the right. While
  git is working, the right side shows a spinner and what is running.
- **Branch list**: one row per branch. The tabs in its title are the four views.
- **Details**: everything about the highlighted branch. `J` and `K` scroll it, `i` hides
  the whole side column.
- **Art tile**: a rotating 3D shape. See [The art tile](#the-art-tile).
- **Footer**: the most used keys. `?` shows all of them.

Below 96 columns the side column is hidden and the list takes the full width. Below 24
rows the art tile is hidden and the details take its space.

## Reading branch status

### Upstream column

Where the branch stands against the remote branch it tracks.

| Shows | Meaning |
| --- | --- |
| `✓ synced` | Identical to its upstream. |
| `↑2 to push` | 2 commits here that the upstream does not have. |
| `↓3 to pull` | 3 commits on the upstream that are not here yet. |
| `↑2 ↓1` | Diverged: both sides have commits the other lacks. |
| `gone` | It tracked a remote branch that has since been deleted. Usually a merged pull request. |
| `○ local only` | It has no upstream. Nothing has been pushed with tracking. |

The counts come from your last fetch. Press `f` to bring them up to date.

### Vs base column

Where the branch stands against the base branch. The base is the remote's default
branch (`origin/HEAD`); if that is not set, mogit looks for `main`, `master`, `develop`
or `trunk`. The column header names it, for example `VS MAIN`.

| Shows | Meaning |
| --- | --- |
| `base` | This is the base branch. |
| `merged` | Every commit on this branch is already in the base. Deleting it loses nothing. |
| `+4` | 4 commits that are not in the base yet. |
| `+3 -2` | 3 commits not in the base, and the base has moved on by 2. |

A branch that was squash-merged or rebase-merged on the server does not count as
`merged`, because its own commits never reached the base. It normally shows `gone`
instead, once the remote branch is deleted and you fetch.

### Markers and the detail pane

| Marker | Meaning |
| --- | --- |
| `●` (green) | The branch you are on. |
| `◆` (yellow) | Marked for bulk delete. |
| `✓` (Remote view) | You already have a local branch tracking this remote branch. |
| `worktree` pill | Checked out in another worktree; it cannot be switched to or deleted from here. |

The detail pane adds the last commit, a divergence bar against the base, the size of the
diff against the base (files, insertions, deletions) and the commit list. Commits with a
green `●` are not in the base yet.

## Views: Local, Remote, Cleanup, Graph

| Key | Action |
| --- | --- |
| `tab` | Next view |
| `shift+tab` | Previous view |
| `1` `2` `3` `4` | Jump to Local, Remote, Cleanup, Graph |

- **Local**: your local branches. The current branch is always first.
- **Remote**: branches on your remotes, with the author of the last commit. `enter`
  checks one out as a local tracking branch. `d` deletes it on the remote.
- **Cleanup**: local branches that are candidates for deletion. See
  [Cleaning up branches](#cleaning-up-branches).
- **Graph**: every branch and commit drawn as a graph, with a tile of details for the
  highlighted commit. `enter` or a double-click moves your files to that commit. See
  [The commit graph](#the-commit-graph).

In every view:

| Key | Action |
| --- | --- |
| `↑` `↓` or `j` `k` | Move |
| `g` / `G` (or `home` / `end`) | First / last |
| `pageup` / `pagedown` | Move a page |
| `/` | Filter. Fuzzy, space-separated words must all match. `enter` keeps the filter and returns to the list, `esc` clears it. |
| `s` | Sort by most recent commit, or by name (in the Graph: which branches are drawn) |
| `i` | Show or hide the side column |
| `J` / `K` | Scroll the detail pane |
| `R` | Re-read everything from git |
| `y` | Copy the branch name to the clipboard (in the Graph: the commit id) |

mogit also refreshes by itself when its terminal window regains focus.

## Working with branches

| Key | Action | Git command it runs |
| --- | --- | --- |
| `enter` | Switch to the highlighted branch. On a remote branch, create a local branch tracking it (or switch to the one you already have). | `git switch <name>` / `git switch --create <name> --track <remote>/<name>` |
| `-` | Switch back to the previous branch | `git switch -` |
| `n` | New branch starting from the highlighted one, and switch to it | `git switch --create <new> --no-track <start>` |
| `r` | Rename the highlighted local branch | `git branch --move <old> <new>` |
| `d` | Delete the highlighted branch, or every marked one | `git branch --delete --force <name>` |
| `u` | Undo the last delete: branches come back at the same commit, with their upstream | `git branch <name> <sha>` |
| `y` | Copy the name | |

Double-clicking a row also switches to it.

**When local changes block a switch**, mogit shows git's message and offers
*Stash & continue*. Saying yes runs `git stash push --include-untracked`, then switches.
Your changes stay in the stash; `git stash pop` brings them back. If the switch still
fails, mogit pops the stash again so nothing moves.

**Deleting** always asks first. The dialog lists each branch and turns red when a branch
has commits that are not merged into the base, was never pushed, or has lost its remote
branch. The checked-out branch and branches checked out in other worktrees are skipped.

## Syncing with the remote

| Key | Action | Git command it runs |
| --- | --- | --- |
| `f` | Fetch every remote and drop remote branches that no longer exist | `git fetch --all --prune` |
| `p` on the current branch | Pull, fast-forward only | `git pull --ff-only` |
| `p` on another branch | Fast-forward it from its upstream without switching to it | `git fetch <remote> <branch>:<branch>` |
| `P` | Push the highlighted branch. The first push goes to `origin` (or your only remote) and sets the upstream. | `git push --set-upstream <remote> <name>` |
| `m` | Merge the highlighted branch into the current one, after a confirmation | `git merge --no-edit <name>` |
| `b` | Rebase the current branch onto the highlighted one, after a confirmation | `git rebase <name>` |
| `A` | Abort a merge, rebase, cherry-pick or revert that is in progress | `git merge --abort` and so on |

mogit never force-pushes and never pulls with a merge. If a pull cannot fast-forward, or
a push is rejected, git's message is shown and nothing changes.

Git never prompts inside mogit. If a remote needs a password and no credential helper
supplies it, the operation fails with git's message; run the command once in a normal
terminal to sign in.

## Cleaning up branches

The **Cleanup** tab (`3`, or `tab` twice) lists the local branches you most likely no
longer need:

- branches that are **merged** into the base branch, and
- branches that have **no branch on any remote**: either the remote branch was deleted
  (`gone`), or the branch was never pushed (`○ local only`).

It never lists the base branch, the branch you are on, or a branch checked out in
another worktree.

Merged branches come first, because deleting them loses nothing. The title shows how
many there are, and the bottom border counts `merged` branches and those `with unmerged
work`. The detail pane starts with a clean-up verdict for the highlighted branch:

- `✓ safe to delete · merged into origin/main`
- `! deleting loses work · 3 commits not in origin/main`, followed by
  `this machine has the only copy` when no remote has the branch.

| Key | Action |
| --- | --- |
| `f` | Fetch first, so `gone` reflects what the remote looks like now |
| `x` | Mark every merged or gone branch |
| `a` | Mark every branch in the list. Press again to clear. |
| `space` | Mark or unmark the highlighted branch |
| `d` | Delete the marked branches, or the highlighted one when nothing is marked |
| `u` | Undo the last delete |
| `esc` | Clear the marks |

A typical clean-up is `3`, `f`, `x`, `d`, `y`.

![The Cleanup tab](cleanup.svg)

`x` also works in the Local view, where it marks the merged and gone branches in place.

Branches that were never pushed and are not merged exist only on your machine. `a`
includes them, so read the red lines in the delete dialog before confirming. If you
delete one by mistake, `u` brings it back for as long as mogit stays open; after that,
`git reflog` still has the commit for a while.

## The commit graph

The **Graph** tab (`4`, or `tab` until it is selected) draws your branches and their
commits as coloured lines, newest at the top. It uses the same layout as the other tabs:
the list on the left, a tile with everything about the highlighted commit on the right.

![The Graph tab](graph.svg)

### Reading it

- Each line of work has its own lane and colour. `●` is a commit, `○` is a merge commit.
  A line that bends into another (`╯`) is where a branch started; a line that leaves a
  merge (`╮`) is the branch that was merged in.
- Pills name the branches and tags that point at a commit. The green pill with `●` is the
  branch you are on. A grey remote name joined to a branch pill (`main` `origin`) means
  the remote's copy is on the same commit; a remote branch on a different commit gets its
  own grey pill (`origin/main`). Tags are yellow.
- Commits that are part of the code you have checked out are bright. Everything else is
  dimmed, so you can see at a glance what your files contain and what they do not.

### The commit tile

For the highlighted commit: the full commit id, author and email, date, the full message,
the branches and tags that point at it, where it stands relative to your checkout
(`in your current code · 7 commits back`, `3 commits ahead`, or on another line of
work), its parents, every branch that contains it, and the files it changed with their
line counts. A merge commit is compared with its first parent, which shows what the merge
brought in.

The tile has three buttons you can click: **Go here**, **Branch** and **Copy id**.
Clicking a parent's id jumps to that commit.

### Going to a commit

| Key or click | Action |
| --- | --- |
| click | Highlight a commit |
| double-click, `enter`, or the **Go here** button | Move your files to that commit |
| `-` | Come back to where you were |
| `h` | Put the cursor on the commit you are on |
| `[` / `]` | Jump to the previous / next commit that has a branch or tag |

What "go to" does depends on what is on the commit:

- **A branch points at it**: mogit switches to that branch (`git switch`). A remote-only
  branch is checked out as a local tracking branch.
- **Several branches point at it**: mogit asks which one, and also offers the commit on
  its own.
- **No branch points at it**: mogit checks out the commit itself (`git switch --detach`).
  Your files now match that commit and you are on no branch. The top bar shows
  `detached` and the commit id. No branch is moved and nothing is lost: `-` takes you
  back, or `enter` on any branch.

If local changes are in the way, mogit offers to stash them first, as it does when
switching branches.

If you want to keep working from an old commit, press `n` to start a branch there. A
commit made while on no branch is easy to lose once you switch away.

### The 3D view

Press `z` in the Graph tab to see the same graph in 3D, and `z` again to go back to the
flat one. From any other tab, `z` opens the Graph tab in 3D. Your choice is remembered.

![The 3D graph](graph3d.svg)

The history becomes a slowly turning tower. The first lane is the spine; every other lane
winds around it as a helix, leaving the spine where the branch started and curving back
in where it was merged. Newest commits are at the top, under the spire; the first commit
stands on the floor at the bottom.

- Solid coloured lines are your branches, in the same colours as the flat graph. The side
  that faces you is drawn heavier and brighter; the far side fades.
- `●` is a commit and `○` a merge, each with a small ring around it. Branch and tag pills
  sit next to their commits; those at the back of the tower are dimmed.
- The bright ring with the two tilted, dashed rings marks the highlighted commit. Its id
  and message are shown next to it and on the bottom line.
- The dotted cage, the dust and the flares running up the lines are decoration.

Everything works as in the flat graph: the same keys, the same commit tile on the right,
the same filter. In addition:

| Key or click | Action |
| --- | --- |
| click a commit or its label | Highlight it |
| double-click | Go to it |
| mouse wheel | Move up and down the history |
| `←` / `→` | Turn the tower by hand |
| `space` | Pause or resume the rotation |
| `z` | Back to the flat graph |

The 3D view only animates while you are looking at it, and stops when the terminal loses
focus.

### Other things you can do on a commit

| Key | Action |
| --- | --- |
| `n` | New branch from this commit, and switch to it |
| `c` | Cherry-pick: copy this commit onto the branch you are on |
| `m` | Merge this commit (or the branch on it) into the current branch |
| `b` | Rebase the current branch onto this commit |
| `y` | Copy the full commit id |
| `d` / `r` | Delete / rename the local branch that points at this commit |
| `p` / `P` | Pull / push the branch you are on |
| `s` | Choose what is drawn: all branches, local branches only, or just the current branch |
| `/` | Filter by message, author, commit id or branch name |

The graph shows the newest 2,000 commits. While a filter is active the lanes are hidden,
because the commits between the matches are missing.

## Themes

Press `t` to open the theme picker.

| Key | Action |
| --- | --- |
| `↑` `↓` or `j` `k` | Move. The whole app is repainted in that theme as a live preview. |
| `enter` | Keep the theme. It is saved and used the next time you start mogit. |
| `esc` | Go back to the theme you had |

| Theme | Look |
| --- | --- |
| `midnight` | Deep blue. The default. |
| `mocha` | Soft pastels on warm dark |
| `dracula` | Purple and pink on slate |
| `nord` | Cool arctic blues |
| `gruvbox` | Retro earth tones |
| `neon` | Synthwave glow |
| `phosphor` | Green CRT terminal |
| `paper` | Light, for bright rooms |

`mogit --theme nord` uses a theme for one run without changing the saved one.

![The theme picker](themes.svg)

Themes need a terminal with 24-bit colour, which Windows Terminal, the VS Code terminal,
iTerm2, kitty, WezTerm and most modern terminals have.

## The art tile

The tile under the details plays a rotating 3D shape, drawn in shaded ASCII and coloured
from the active theme.

| Key | Action |
| --- | --- |
| `V` | Next shape. Clicking the tile does the same. |
| `v` | Cycle the tile: small, large, off. Large takes the place of the details. |

| Shape | What it is |
| --- | --- |
| commit graph | A trunk of commits with branches that leave it and merge back |
| trefoil knot | A knotted tube, coloured all the way round the accent colours |
| torus | A shaded ring |
| double helix | Two strands joined by paired rungs |

The shape and the size are saved. The long shapes (commit graph, double helix) lie on
their side in the small tile and stand upright in the large one.

The tile is purely decorative. It pauses when it is hidden, when the window is too small
to show it, and while the terminal is in the background, so it costs nothing when you
are not looking at it. `mogit --no-art` hides it for one run.

![The art tile, enlarged](art.svg)

## Settings file

mogit keeps five settings in a small JSON file:

```json
{
  "theme": "midnight",
  "art": "tile",
  "shape": "branches",
  "graph": "all",
  "graph_view": "flat"
}
```

| Setting | Values | Changed by |
| --- | --- | --- |
| `theme` | a theme name from the table above | `t` |
| `art` | `tile`, `big` or `off` | `v` |
| `shape` | `branches`, `knot`, `donut` or `helix` | `V` |
| `graph` | `all`, `local` or `current` | `s` in the Graph tab |
| `graph_view` | `flat` or `3d` | `z` |

| System | Location |
| --- | --- |
| Windows | `%APPDATA%\mogit\config.json` |
| macOS and Linux | `$XDG_CONFIG_HOME/mogit/config.json`, or `~/.config/mogit/config.json` |

Set the `MOGIT_CONFIG_DIR` environment variable to keep the file somewhere else. Deleting
the file resets everything to the defaults. Nothing is ever written into your repository.

## Safety

- Deleting asks once, and the dialog turns red when a branch has commits that are not
  merged or not pushed.
- `u` restores deleted local branches, with their upstream, for as long as mogit stays
  open.
- If local changes block a switch, mogit offers to stash them first and tells you where
  they went.
- Deleting a remote branch always asks, says that it removes the branch for everyone, and
  refuses to delete the base branch.
- Going to a commit never moves or deletes a branch. `-` brings you back.
- Merge, rebase, cherry-pick and abort ask before they run.
- mogit never force-pushes, never rewrites history unless you ask for a rebase, and never
  runs a network command you did not press a key for.

## Every key

| Key | Action |
| --- | --- |
| `↑` `↓` / `j` `k` | Move |
| `g` `G` / `home` `end` | First / last |
| `pageup` `pagedown` | Move a page |
| `tab` / `shift+tab` | Next / previous view |
| `1` `2` `3` `4` | Local / Remote / Cleanup / Graph |
| `/` | Filter (`esc` clears) |
| `s` | Sort: recent or name. Graph: all, local or current branch |
| `i` | Show or hide the side column |
| `J` `K` | Scroll the detail pane |
| `enter` | Switch to the branch. Graph: go to the commit |
| `-` | Go back to where you were before |
| `n` | New branch from the highlighted one |
| `r` | Rename |
| `d` | Delete the highlighted branch, or all marked ones |
| `u` | Undo the last delete |
| `y` | Copy the branch name. Graph: the commit id |
| `space` | Mark or unmark |
| `x` | Mark every merged or gone branch |
| `a` | Cleanup view: mark everything, or clear |
| `esc` | Clear the filter, then the marks |
| `f` | Fetch all remotes and prune |
| `p` | Pull the current branch, or fast-forward another |
| `P` | Push (sets the upstream on the first push) |
| `m` | Merge the highlighted branch into the current one |
| `b` | Rebase the current branch onto the highlighted one |
| `c` | Graph: cherry-pick the commit onto the current branch |
| `h` | Graph: jump to the commit you are on |
| `[` `]` | Graph: previous / next branch tip |
| `z` | Graph: 3D view on or off |
| `←` `→` / `space` | 3D graph: turn it by hand / pause the rotation |
| `A` | Abort a merge, rebase or cherry-pick in progress |
| `R` | Refresh |
| `t` | Theme picker |
| `v` | Art tile: small, large, off |
| `V` | Next 3D shape |
| `?` | Help |
| `q` | Quit |

In dialogs: `y` or `enter` confirms, `n` or `esc` cancels.

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `mogit: … is not inside a git working tree` | Start mogit inside a repository, or pass its path. |
| The Vs base column is empty | Your git is older than 2.41, or the repository has no base branch mogit can find. Run `git remote set-head origin --auto` to record the remote's default branch. |
| `gone` or the push/pull counts look out of date | Press `f`. They reflect the last fetch. |
| A fetch, pull or push fails asking for a username | Git cannot prompt inside mogit. Run the same command once in a normal terminal to sign in, then try again. |
| Colours look wrong or washed out | The terminal does not support 24-bit colour, or `NO_COLOR` is set in the environment. |
| Box corners or arrows show as `?` | Use a font with good Unicode coverage, such as Cascadia Code or JetBrains Mono. |
| The art tile is missing | The window is under 96 columns or 24 rows, the side column is hidden (`i`), or the tile is off (press `v`). |
| uv reports `invalid peer certificate` | Set `UV_NATIVE_TLS=1`. |

# mogit

A branch-first git TUI, built with [Textual](https://textual.textualize.io/).

![mogit](docs/screenshot.svg)

Every branch shows where it stands at a glance:

- **Upstream** — `✓ synced`, `↑2 to push`, `↓3 to pull`, diverged (`↑2 ↓1`), `gone` (deleted on the remote) or `local only`
- **Vs base** — commits ahead/behind your default branch, or a `merged` pill when it is safe to delete
- **Detail pane** — divergence bar, diff size, and the commits that are not in the base branch yet

## Run

Needs Python 3.13+, [uv](https://docs.astral.sh/uv/) and git 2.23+ (2.41+ for the ahead/behind-base column).

```
uv run mogit                # the repository in the current directory
uv run mogit path/to/repo
uv run mogit --demo         # a throwaway repo with branches in every state
```

To get a `mogit` command on your PATH:

```
uv tool install .
```

### Install straight from the git repository

Without cloning, once the project is pushed somewhere (replace the URL with the real one):

```
uv tool install git+https://github.com/YOUR-NAME/mogit.git
mogit                       # run it inside any repository
uv tool upgrade mogit       # pick up new commits later
```

Or clone it and run from source:

```
git clone https://github.com/YOUR-NAME/mogit.git
cd mogit
uv run mogit --demo
```

uv downloads Python 3.13 by itself if it is missing. On a network that inspects TLS traffic, set
`UV_NATIVE_TLS=1` first so uv trusts the system certificate store.

## Keys

| Key | Action |
| --- | --- |
| `↑` `↓` / `j` `k`, `g` `G` | move, first / last |
| `tab` | local ⇄ remote branches |
| `/` | filter (fuzzy; `esc` clears) |
| `enter` | switch to the branch (remote branches get a tracking local branch) |
| `-` | switch to the previous branch |
| `n` | new branch from the selected one |
| `r` | rename |
| `d` | delete the selected branch, or all marked ones |
| `u` | undo the last delete |
| `space` | mark / unmark for bulk delete |
| `x` | mark every merged or gone branch |
| `f` | fetch all remotes and prune |
| `p` | pull the current branch, or fast-forward another without switching |
| `P` | push (sets upstream on first push) |
| `m` / `b` | merge selected into current / rebase current onto selected |
| `A` | abort a merge or rebase in progress |
| `s` `i` `y` `R` | sort, toggle detail pane, copy name, refresh |
| `?` | help |

## Safety

- Deleting asks once, and the dialog turns red when the branch has commits that are not merged or not pushed.
- `u` restores deleted local branches (with their upstream) for as long as mogit stays open.
- If local changes block a switch, mogit offers to stash them first.
- Deleting a remote branch always asks, and the base branch cannot be deleted from the remote view.

"""Thin, synchronous wrapper around the git CLI.

Everything here blocks, so the UI calls it from worker threads.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

SEP = "\x1f"
_NETWORK_TIMEOUT = 180
_LOCAL_TIMEOUT = 60

_BASE_CANDIDATES = ("main", "master", "develop", "trunk")
GRAPH_SCOPES = ("all", "local", "current")  # which branches the commit graph follows
GRAPH_LIMIT = 2000  # newest commits drawn in the graph


class GitError(Exception):
    """A git command failed. ``str(error)`` is the message git printed."""


@dataclass
class Branch:
    name: str  # short name: "feature/x" or "origin/feature/x"
    ref: str  # full ref name
    is_remote: bool
    is_current: bool
    sha: str
    subject: str
    author: str
    timestamp: int
    upstream: str = ""  # short upstream name, local branches only
    upstream_gone: bool = False
    ahead: int = 0  # commits not on upstream
    behind: int = 0  # upstream commits not here
    base_ahead: int | None = None  # commits not on the base branch
    base_behind: int | None = None
    worktree: str = ""  # path, when checked out in a *different* worktree
    remote: str = ""  # remote this branch lives on / tracks
    is_base: bool = False
    tracked_by: str = ""  # remote branches: local branch tracking it

    @property
    def leaf(self) -> str:
        """Name without the remote prefix ("origin/x" -> "x")."""
        if self.is_remote and self.remote:
            return self.name[len(self.remote) + 1 :]
        return self.name

    @property
    def merged(self) -> bool:
        return self.base_ahead == 0 and not self.is_base

    @property
    def stale(self) -> bool:
        """Safe-to-clean-up candidate: fully merged, or its upstream was deleted."""
        return not self.is_base and not self.is_current and (self.merged or self.upstream_gone)

    def no_remote(self, on_remote: set[str]) -> bool:
        """True when no remote has this branch: its upstream was deleted, or it was never pushed.

        ``on_remote`` holds the names of every remote branch, so a branch that
        exists on the remote but was never set to track it still counts as pushed.
        """
        if self.is_remote:
            return False
        if self.upstream_gone:
            return True
        return not self.upstream and self.name not in on_remote

    @property
    def upstream_leaf(self) -> str:
        if self.upstream and self.remote and self.upstream.startswith(self.remote + "/"):
            return self.upstream[len(self.remote) + 1 :]
        return self.upstream


@dataclass
class Commit:
    sha: str
    short: str
    subject: str
    author: str
    timestamp: int
    unique: bool = False  # not reachable from the base branch


@dataclass
class Detail:
    commits: list[Commit] = field(default_factory=list)
    files: int | None = None
    insertions: int = 0
    deletions: int = 0


@dataclass
class GraphCommit:
    """One commit as the graph needs it: identity, parents and the refs sitting on it."""

    sha: str
    short: str
    parents: tuple[str, ...]
    subject: str
    author: str
    timestamp: int
    refs: tuple[str, ...] = ()  # full names: refs/heads/x, refs/remotes/origin/x, refs/tags/v1
    head: bool = False  # HEAD is here
    head_ref: str = ""  # the checked-out branch's full ref, "" when HEAD is detached


@dataclass
class FileChange:
    status: str  # A, M, D, R, C or T
    path: str
    insertions: int | None = None  # None for binary files
    deletions: int | None = None


@dataclass
class CommitDetail:
    email: str = ""
    committer: str = ""
    committed: int = 0
    authored: int = 0
    body: str = ""
    contained: list[str] = field(default_factory=list)  # branches that include this commit
    files: list[FileChange] = field(default_factory=list)
    insertions: int = 0
    deletions: int = 0
    ahead: int | None = None  # commits leading here that the checkout does not have
    behind: int | None = None  # commits in the checkout that are not in this one


@dataclass
class RepoState:
    name: str
    root: Path
    head: str = ""  # current branch, "" when detached
    head_sha: str = ""
    detached: bool = False
    base: str = ""  # short name of the base ref, e.g. "origin/main"
    base_ref: str = ""
    staged: int = 0
    unstaged: int = 0
    untracked: int = 0
    conflicts: int = 0
    stashes: int = 0
    operation: str = ""  # "merge", "rebase", "cherry-pick", "revert", "bisect"
    remotes: list[str] = field(default_factory=list)
    branches: list[Branch] = field(default_factory=list)

    @property
    def dirty(self) -> bool:
        return bool(self.staged or self.unstaged or self.conflicts)

    @property
    def local(self) -> list[Branch]:
        return [b for b in self.branches if not b.is_remote]

    @property
    def remote(self) -> list[Branch]:
        return [b for b in self.branches if b.is_remote]

    @property
    def cleanup(self) -> list[Branch]:
        """Local branches worth deleting: merged into the base, or with no branch on a remote.

        Never includes the base branch, the checked-out branch, or one checked
        out in another worktree: git would refuse to delete those anyway.
        """
        on_remote = {b.leaf for b in self.branches if b.is_remote}
        found = []
        for branch in self.local:
            if branch.is_base or branch.is_current or branch.worktree:
                continue
            if branch.merged or branch.no_remote(on_remote):
                found.append(branch)
        return found

    def find(self, name: str) -> Branch | None:
        return next((b for b in self.branches if b.name == name), None)


def _run(cwd: Path, args: tuple[str, ...], *, check: bool, timeout: int) -> str:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"  # never block the UI on a tty prompt
    env["GIT_OPTIONAL_LOCKS"] = "0"  # background refreshes must not take locks
    env["LC_ALL"] = "C"  # stable, English messages
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        proc = subprocess.run(
            ["git", "-c", "color.ui=false", "-c", "core.quotepath=false", *args],
            cwd=cwd,
            env=env,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=flags,
        )
    except FileNotFoundError:
        raise GitError("git was not found on PATH") from None
    except subprocess.TimeoutExpired:
        raise GitError(f"git {args[0]} timed out after {timeout}s") from None
    if check and proc.returncode != 0:
        message = (proc.stderr.strip() or proc.stdout.strip()).strip()
        raise GitError(message or f"git {args[0]} failed (exit {proc.returncode})")
    return proc.stdout


class Repo:
    def __init__(self, root: Path, git_dir: Path) -> None:
        self.root = root
        self.git_dir = git_dir
        self.name = root.name
        self._meta: tuple[list[str], str] | None = None

    @classmethod
    def open(cls, path: str | os.PathLike[str] = ".") -> "Repo":
        start = Path(path).expanduser().resolve()
        if not start.is_dir():
            raise GitError(f"{start} is not a directory")
        try:
            out = _run(
                start,
                ("rev-parse", "--show-toplevel", "--absolute-git-dir"),
                check=True,
                timeout=_LOCAL_TIMEOUT,
            )
        except GitError as error:
            if "not found on PATH" in str(error):
                raise
            raise GitError(f"{start} is not inside a git working tree") from None
        top, git_dir = out.strip().splitlines()[:2]
        return cls(Path(top), Path(git_dir))

    def git(self, *args: str, check: bool = True, network: bool = False) -> str:
        return _run(
            self.root,
            args,
            check=check,
            timeout=_NETWORK_TIMEOUT if network else _LOCAL_TIMEOUT,
        )

    # ------------------------------------------------------------------ read

    def snapshot(self, *, fresh: bool = True) -> RepoState:
        """Read the whole repository state.

        Process startup dominates the cost, so the independent git calls run
        side by side. ``fresh=False`` reuses the remote list and base branch
        found earlier, which only change on fetch or remote edits.
        """
        state = RepoState(name=self.name, root=self.root)
        with ThreadPoolExecutor(max_workers=3) as pool:
            status = pool.submit(self._read_status, state)
            stash = pool.submit(self.git, "stash", "list", "--format=%gd", check=False)
            if fresh or self._meta is None:
                remotes = self.git("remote", check=False).split()
                state.remotes = remotes
                self._meta = (remotes, self._detect_base(state))
            state.remotes, state.base_ref = list(self._meta[0]), self._meta[1]
            state.base = _shorten(state.base_ref)
            state.branches = self._read_branches(state)
            status.result()
            state.stashes = len(stash.result().split())
        state.operation = self._operation()
        if state.base_ref and not any(b.ref == state.base_ref for b in state.branches):
            self._meta = None  # base branch vanished; re-detect next time
        return state

    def _read_status(self, state: RepoState) -> None:
        out = self.git("status", "--porcelain=v2", "--branch")
        for line in out.splitlines():
            if line.startswith("# branch.oid "):
                oid = line.split(" ", 2)[2]
                state.head_sha = "" if oid == "(initial)" else oid[:7]
            elif line.startswith("# branch.head "):
                head = line.split(" ", 2)[2]
                state.detached = head == "(detached)"
                state.head = "" if state.detached else head
            elif line.startswith(("1 ", "2 ")):
                xy = line.split(" ", 2)[1]
                state.staged += xy[0] != "."
                state.unstaged += xy[1] != "."
            elif line.startswith("u "):
                state.conflicts += 1
            elif line.startswith("? "):
                state.untracked += 1

    def _detect_base(self, state: RepoState) -> str:
        remotes = sorted(state.remotes, key=lambda r: r != "origin")
        for remote in remotes:
            ref = self.git(
                "symbolic-ref", "--quiet", f"refs/remotes/{remote}/HEAD", check=False
            ).strip()
            if ref:
                return ref
        candidates = [f"refs/remotes/{r}/{b}" for r in remotes for b in _BASE_CANDIDATES]
        candidates += [f"refs/heads/{b}" for b in _BASE_CANDIDATES]
        existing = set(
            self.git("for-each-ref", "--format=%(refname)", *candidates, check=False).split()
        )
        return next((ref for ref in candidates if ref in existing), "")

    def _operation(self) -> str:
        markers = {
            "rebase-merge": "rebase",
            "rebase-apply": "rebase",
            "MERGE_HEAD": "merge",
            "CHERRY_PICK_HEAD": "cherry-pick",
            "REVERT_HEAD": "revert",
            "BISECT_LOG": "bisect",
        }
        for marker, name in markers.items():
            if (self.git_dir / marker).exists():
                return name
        return ""

    def _read_branches(self, state: RepoState) -> list[Branch]:
        fields = [
            "%(refname)",
            "%(refname:short)",
            "%(objectname:short)",
            "%(HEAD)",
            "%(upstream:short)",
            "%(upstream:track,nobracket)",
            "%(committerdate:unix)",
            "%(authorname)",
            "%(contents:subject)",
            "%(worktreepath)",
            "%(upstream:remotename)",
        ]
        out = None
        if state.base_ref:
            # ahead-behind needs git >= 2.41; fall back quietly on older versions
            with_base = fields + [f"%(ahead-behind:{state.base_ref})"]
            try:
                out = self._for_each_ref(with_base)
            except GitError:
                out = None
        if out is None:
            out = self._for_each_ref(fields)

        here = os.path.normcase(os.path.normpath(str(self.root)))
        base_leaf = _leaf(state.base, state.remotes)
        branches: list[Branch] = []
        for line in out.splitlines():
            parts = line.split(SEP)
            if len(parts) < len(fields):
                continue
            ref, short, sha, head, upstream, track, when, author, subject, wt, up_remote = parts[:11]
            if ref.endswith("/HEAD") and ref.startswith("refs/remotes/"):
                continue
            is_remote = ref.startswith("refs/remotes/")
            branch = Branch(
                name=short,
                ref=ref,
                is_remote=is_remote,
                is_current=head == "*",
                sha=sha,
                subject=subject,
                author=author,
                timestamp=int(when or 0),
            )
            if is_remote:
                branch.remote = _remote_of(short, state.remotes)
                branch.is_base = ref == state.base_ref
            else:
                branch.upstream = upstream
                branch.remote = up_remote
                branch.upstream_gone = track == "gone"
                if match := re.search(r"ahead (\d+)", track):
                    branch.ahead = int(match.group(1))
                if match := re.search(r"behind (\d+)", track):
                    branch.behind = int(match.group(1))
                branch.is_base = ref == state.base_ref or (
                    state.base_ref.startswith("refs/remotes/") and short == base_leaf
                )
                if wt and os.path.normcase(os.path.normpath(wt)) != here:
                    branch.worktree = wt
            if len(parts) > 11 and parts[11].strip():
                ahead, _, behind = parts[11].strip().partition(" ")
                if ahead.isdigit() and behind.isdigit():
                    branch.base_ahead, branch.base_behind = int(ahead), int(behind)
            branches.append(branch)

        tracking = {b.upstream: b.name for b in branches if not b.is_remote and b.upstream}
        for branch in branches:
            if branch.is_remote:
                branch.tracked_by = tracking.get(branch.name, "")
        return branches

    def _for_each_ref(self, fields: list[str]) -> str:
        return self.git(
            "for-each-ref", "--format=" + "%1f".join(fields), "refs/heads", "refs/remotes"
        )

    def detail(self, ref: str, base_ref: str, limit: int = 40) -> Detail:
        detail = Detail()
        compare = bool(base_ref) and base_ref != ref
        with ThreadPoolExecutor(max_workers=3) as pool:
            log = pool.submit(
                self.git,
                "log", f"-n{limit}", "--format=%H%x1f%h%x1f%s%x1f%an%x1f%ct", ref, "--",
                check=False,
            )
            if compare:
                revs = pool.submit(
                    self.git, "rev-list", "-n500", f"{base_ref}..{ref}", check=False
                )
                diff = pool.submit(
                    self.git, "diff", "--shortstat", f"{base_ref}...{ref}", check=False
                )
            out = log.result()
            unique = set(revs.result().split()) if compare else set()
            stat = diff.result() if compare else ""
        for line in out.splitlines():
            parts = line.split(SEP)
            if len(parts) != 5:
                continue
            sha, short, subject, author, when = parts
            detail.commits.append(
                Commit(sha, short, subject, author, int(when or 0), unique=sha in unique)
            )
        if compare:
            if match := re.search(r"(\d+) files? changed", stat):
                detail.files = int(match.group(1))
            elif stat.strip() == "":
                detail.files = 0
            if match := re.search(r"(\d+) insertions?", stat):
                detail.insertions = int(match.group(1))
            if match := re.search(r"(\d+) deletions?", stat):
                detail.deletions = int(match.group(1))
        return detail

    def graph(self, scope: str = "all", limit: int = GRAPH_LIMIT) -> list[GraphCommit]:
        """The newest ``limit`` commits, children before parents, branch by branch."""
        tips = {
            "all": ("--branches", "--remotes", "HEAD"),
            "local": ("--branches", "HEAD"),
            "current": ("HEAD",),
        }.get(scope, ("HEAD",))
        out = self.git(
            "log", f"-n{limit}", "--topo-order", "--decorate=full",
            "--format=%H%x1f%h%x1f%P%x1f%an%x1f%ct%x1f%D%x1f%s", *tips, "--",
            check=False,  # a repository with no commits yet has nothing to show
        )
        commits: list[GraphCommit] = []
        for line in out.splitlines():
            parts = line.split(SEP, 6)
            if len(parts) != 7:
                continue
            sha, short, parents, author, when, decoration, subject = parts
            commit = GraphCommit(sha, short, tuple(parents.split()), subject, author, int(when or 0))
            refs: list[str] = []
            for name in decoration.split(", "):
                if name == "HEAD":
                    commit.head = True
                elif name.startswith("HEAD -> "):
                    commit.head = True
                    commit.head_ref = name[8:]
                    refs.append(commit.head_ref)
                elif name.startswith("tag: "):
                    refs.append(name[5:])
                elif name.startswith(("refs/heads/", "refs/remotes/")) and not name.endswith("/HEAD"):
                    refs.append(name)
            commit.refs = tuple(refs)
            commits.append(commit)
        return commits

    def commit_detail(self, sha: str, parents: tuple[str, ...]) -> CommitDetail:
        """Everything the commit pane shows that the graph does not already hold."""
        detail = CommitDetail()
        if parents:  # a merge is compared with its first parent: what it brought in
            diff_args = ("diff-tree", "-r", "-M", "--raw", "--numstat", parents[0], sha)
        else:
            diff_args = ("diff-tree", "-r", "-M", "--raw", "--numstat", "--root", "--no-commit-id", sha)
        with ThreadPoolExecutor(max_workers=4) as pool:
            show = pool.submit(
                self.git, "show", "-s", "--format=%ae%x1f%cn%x1f%ct%x1f%at%x1f%b", sha, "--",
                check=False,
            )
            contains = pool.submit(
                self.git, "for-each-ref", "--contains", sha, "--format=%(refname)",
                "refs/heads", "refs/remotes",
                check=False,
            )
            diff = pool.submit(self.git, *diff_args, check=False)
            apart = pool.submit(
                self.git, "rev-list", "--left-right", "--count", f"HEAD...{sha}", "--", check=False
            )
            parts = show.result().split(SEP, 4)
            refs = contains.result().split()
            changes = diff.result()
            counts = apart.result().split()
        if len(parts) == 5:
            detail.email, detail.committer = parts[0], parts[1]
            detail.committed, detail.authored = int(parts[2] or 0), int(parts[3] or 0)
            detail.body = parts[4].strip()
        detail.contained = [_shorten(ref) for ref in refs if not ref.endswith("/HEAD")]
        if len(counts) == 2 and counts[0].isdigit() and counts[1].isdigit():
            detail.behind, detail.ahead = int(counts[0]), int(counts[1])
        stats: list[tuple[int | None, int | None]] = []
        for line in changes.splitlines():
            if line.startswith(":"):
                meta, _, paths = line.partition("\t")
                status = meta.split()[-1][:1]
                detail.files.append(FileChange(status, paths.split("\t")[-1]))
            elif line[:1].isdigit() or line.startswith("-\t"):
                added, removed = line.split("\t", 2)[:2]
                stats.append((int(added), int(removed)) if added.isdigit() and removed.isdigit() else (None, None))
        for change, (added, removed) in zip(detail.files, stats):  # both lists are in the same order
            change.insertions, change.deletions = added, removed
            detail.insertions += added or 0
            detail.deletions += removed or 0
        return detail

    def valid_branch_name(self, name: str) -> bool:
        if not name or name.startswith("-"):
            return False
        try:
            self.git("check-ref-format", "--branch", name)
        except GitError:
            return False
        return True

    # ----------------------------------------------------------------- write

    def switch(self, name: str) -> str:
        self.git("switch", name)
        return f"Switched to {name}"

    def switch_tracking(self, remote_branch: str, local: str) -> str:
        self.git("switch", "--create", local, "--track", remote_branch)
        return f"Checked out {local}, tracking {remote_branch}"

    def switch_previous(self) -> str:
        self.git("checkout", "-")  # unlike "switch -", this also returns to a detached commit
        return "Back where you were"

    def checkout_commit(self, sha: str) -> str:
        """Move the working tree to a commit, on no branch (detached HEAD). No branch moves."""
        self.git("switch", "--detach", sha)
        return f"Now at {sha[:7]}"

    def cherry_pick(self, sha: str) -> str:
        self.git("cherry-pick", sha)
        return f"Cherry-picked {sha[:7]}"

    def stash_and_switch(self, switch) -> str:
        self.git("stash", "push", "--include-untracked", "-m", "mogit: auto-stash before switch")
        try:
            message = switch()
        except GitError:
            self.git("stash", "pop", check=False)
            raise
        return f"{message} · your changes are stashed (git stash pop brings them back)"

    def create(self, name: str, start: str, label: str = "") -> str:
        self.git("switch", "--create", name, "--no-track", start)
        return f"Created {name} from {label or start}"

    def rename(self, old: str, new: str) -> str:
        self.git("branch", "--move", old, new)
        return f"Renamed {old} to {new}"

    def delete(self, name: str) -> str:
        self.git("branch", "--delete", "--force", name)
        return f"Deleted {name}"

    def restore(self, name: str, sha: str, upstream: str = "") -> str:
        self.git("branch", name, sha)
        if upstream:
            self.git("branch", f"--set-upstream-to={upstream}", name, check=False)
        return f"Restored {name}"

    def delete_remote(self, remote: str, branch: str) -> str:
        self.git("push", remote, "--delete", branch, network=True)
        return f"Deleted {remote}/{branch} on the remote"

    def fetch(self) -> str:
        self.git("fetch", "--all", "--prune", network=True)
        return "Fetched all remotes"

    def pull(self) -> str:
        self.git("pull", "--ff-only", network=True)
        return "Pulled (fast-forward)"

    def fast_forward(self, branch: Branch) -> str:
        """Update a branch that is not checked out, without switching to it."""
        self.git(
            "fetch", branch.remote, f"{branch.upstream_leaf}:{branch.name}", network=True
        )
        return f"Updated {branch.name} from {branch.upstream}"

    def push(self, branch: Branch, default_remote: str) -> str:
        if branch.upstream and not branch.upstream_gone and branch.remote:
            self.git(
                "push",
                branch.remote,
                f"refs/heads/{branch.name}:refs/heads/{branch.upstream_leaf}",
                network=True,
            )
            return f"Pushed {branch.name} to {branch.upstream}"
        self.git("push", "--set-upstream", default_remote, branch.name, network=True)
        return f"Pushed {branch.name} to {default_remote} (upstream set)"

    def merge(self, name: str) -> str:
        self.git("merge", "--no-edit", name)
        return f"Merged {name}"

    def rebase(self, onto: str) -> str:
        self.git("rebase", onto)
        return f"Rebased onto {onto}"

    def abort(self, operation: str) -> str:
        self.git(operation, "--abort")
        return f"Aborted {operation}"


def _shorten(ref: str) -> str:
    for prefix in ("refs/heads/", "refs/remotes/"):
        if ref.startswith(prefix):
            return ref[len(prefix) :]
    return ref


def _remote_of(short: str, remotes: list[str]) -> str:
    matches = [r for r in remotes if short.startswith(r + "/")]
    if matches:
        return max(matches, key=len)
    return short.split("/", 1)[0]


def _leaf(short: str, remotes: list[str]) -> str:
    remote = _remote_of(short, remotes) if "/" in short else ""
    if remote and remote in remotes:
        return short[len(remote) + 1 :]
    return short


def relative_time(timestamp: int, *, long: bool = False) -> str:
    if not timestamp:
        return ""
    delta = max(0, int(time.time()) - timestamp)
    steps = (
        (60, "s", "second"),
        (3600, "m", "minute"),
        (86400, "h", "hour"),
        (604800, "d", "day"),
        (2629800, "w", "week"),
        (31557600, "mo", "month"),
    )
    previous = 1
    for limit, short, word in steps:
        if delta < limit:
            value = delta // previous
            break
        previous = limit
    else:
        value, short, word = delta // 31557600, "y", "year"
    if short == "s":
        return "just now" if long else "now"
    if long:
        return f"{value} {word}{'' if value == 1 else 's'} ago"
    return f"{value}{short}"

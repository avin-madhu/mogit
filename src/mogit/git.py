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


@dataclass
class Stash:
    index: int
    selector: str  # stash@{0}
    sha: str
    short: str
    message: str
    branch: str  # the branch it was made on
    timestamp: int


@dataclass
class Tag:
    name: str
    sha: str  # the commit it points at
    short: str
    annotated: bool
    message: str  # the tag's own message (annotated) or ""
    subject: str  # the commit's subject
    tagger: str
    timestamp: int


@dataclass
class Worktree:
    path: str
    head: str
    branch: str = ""  # short name, "" when detached
    bare: bool = False
    locked: str | None = None
    prunable: str | None = None
    current: bool = False
    main: bool = False
    changes: int | None = None  # files with changes, None when unknown
    subject: str = ""


@dataclass
class ReflogEntry:
    index: int
    selector: str  # HEAD@{3}
    sha: str
    short: str
    action: str  # checkout, commit, merge, reset, rebase, …
    message: str
    subject: str  # the commit's subject
    timestamp: int
    lost: bool = False  # on no branch or tag any more


@dataclass
class DiffLine:
    kind: str  # " ", "+", "-", "@" (hunk header) or "\\" (no newline)
    text: str
    old: int | None = None
    new: int | None = None


@dataclass
class FileDiff:
    path: str
    old_path: str = ""
    status: str = "M"
    lines: list[DiffLine] = field(default_factory=list)
    binary: bool = False
    insertions: int = 0
    deletions: int = 0
    truncated: bool = False


@dataclass
class BlameLine:
    sha: str
    author: str
    timestamp: int
    summary: str
    number: int
    text: str

    @property
    def uncommitted(self) -> bool:
        return self.sha.startswith("0000000")


@dataclass
class SearchHit:
    sha: str
    short: str
    subject: str
    author: str
    timestamp: int
    refs: str


@dataclass
class StatusFile:
    path: str
    index: str  # X of git status: staged change
    worktree: str  # Y of git status: unstaged change
    orig: str = ""

    @property
    def untracked(self) -> bool:
        return self.index == "?"

    @property
    def staged(self) -> bool:
        return self.index not in (" ", "?", "!")

    @property
    def modified(self) -> bool:
        return self.worktree not in (" ", "!") or self.untracked


@dataclass
class Conflict:
    path: str
    code: str  # UU, AA, DU, UD, AU, UA, DD

    @property
    def describe(self) -> str:
        return {
            "UU": "both changed",
            "AA": "both added",
            "DU": "deleted by us",
            "UD": "deleted by them",
            "AU": "added by us",
            "UA": "added by them",
            "DD": "both deleted",
        }.get(self.code, self.code)


EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
_DIFF_FILE_LINES = 4000
_DIFF_TOTAL_LINES = 60000
_REFLOG_ACTIONS = (
    "checkout", "commit (amend)", "commit (merge)", "commit (initial)", "commit", "merge", "pull",
    "rebase", "reset", "cherry-pick", "revert", "branch", "clone", "fetch",
)


def parse_diff(out: str) -> list[FileDiff]:
    """Unified diff text (with a/ b/ prefixes) to files, hunks and numbered lines."""
    files: list[FileDiff] = []
    current: FileDiff | None = None
    in_hunk = False
    old = new = 0
    total = 0
    for raw in out.split("\n"):
        line = raw.rstrip("\r")
        if line.startswith("diff --git "):
            rest = line[11:]
            path = rest
            if rest.startswith("a/") and " b/" in rest:
                path = rest[2:].split(" b/", 1)[1]
            current = FileDiff(path=_unquote(path))
            files.append(current)
            in_hunk = False
            continue
        if current is None:
            continue
        if line.startswith("@@"):
            match = re.match(r"@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", line)
            if match:
                old, new = int(match.group(1)), int(match.group(2))
            in_hunk = True
            if not current.truncated:
                current.lines.append(DiffLine("@", line))
            continue
        if not in_hunk:
            if line.startswith("new file mode"):
                current.status = "A"
            elif line.startswith("deleted file mode"):
                current.status = "D"
            elif line.startswith("rename from "):
                current.old_path, current.status = _unquote(line[12:]), "R"
            elif line.startswith("rename to "):
                current.path = _unquote(line[10:])
            elif line.startswith("copy from "):
                current.old_path, current.status = _unquote(line[10:]), "C"
            elif line.startswith("copy to "):
                current.path = _unquote(line[8:])
            elif line.startswith("new mode") and current.status == "M":
                current.status = "T"
            elif line.startswith("Binary files") or line.startswith("GIT binary patch"):
                current.binary = True
            elif line.startswith("+++ ") and line[4:] != "/dev/null":
                current.path = _unquote(line[4:])[2:] if line[4:].startswith(("b/", '"b/')) else line[4:]
            continue
        kind = line[:1]
        if kind not in ("+", "-", " ", "\\"):
            continue
        keep = not current.truncated
        if keep and (len(current.lines) >= _DIFF_FILE_LINES or total >= _DIFF_TOTAL_LINES):
            current.truncated = keep = False
        if kind == "+":
            current.insertions += 1
            if keep:
                current.lines.append(DiffLine("+", line[1:], None, new))
            new += 1
        elif kind == "-":
            current.deletions += 1
            if keep:
                current.lines.append(DiffLine("-", line[1:], old, None))
            old += 1
        elif kind == " ":
            if keep:
                current.lines.append(DiffLine(" ", line[1:], old, new))
            old += 1
            new += 1
        elif keep:
            current.lines.append(DiffLine("\\", line[2:]))
        total += keep
    return files


def _unquote(path: str) -> str:
    if len(path) >= 2 and path[0] == path[-1] == '"':
        path = path[1:-1].encode("latin-1", "backslashreplace").decode("unicode_escape", "replace")
        try:
            path = path.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return path


def _run(
    cwd: Path, args: tuple[str, ...], *, check: bool, timeout: int, env_extra: dict[str, str] | None = None
) -> str:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"  # never block the UI on a tty prompt
    env["GIT_OPTIONAL_LOCKS"] = "0"  # background refreshes must not take locks
    env["LC_ALL"] = "C"  # stable, English messages
    if env_extra:
        env.update(env_extra)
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

    def git(
        self, *args: str, check: bool = True, network: bool = False, env: dict[str, str] | None = None
    ) -> str:
        return _run(
            self.root,
            args,
            check=check,
            timeout=_NETWORK_TIMEOUT if network else _LOCAL_TIMEOUT,
            env_extra=env,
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
        detail.files = _changes(changes)
        detail.insertions = sum(change.insertions or 0 for change in detail.files)
        detail.deletions = sum(change.deletions or 0 for change in detail.files)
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

    def branch_at(self, name: str, start: str) -> str:
        """Create a branch without switching to it."""
        self.git("branch", name, start)
        return f"Created {name} at {start[:7]}"

    # ---------------------------------------------------------------- stash

    def stashes(self) -> list[Stash]:
        out = self.git("stash", "list", "--format=%gd%x1f%H%x1f%h%x1f%gs%x1f%ct", check=False)
        found: list[Stash] = []
        for index, line in enumerate(out.splitlines()):
            parts = line.split(SEP)
            if len(parts) != 5:
                continue
            selector, sha, short, subject, when = parts
            branch, message = "", subject
            if match := re.match(r"^(?:WIP on|On) ([^:]+): ?(.*)$", subject):
                branch, message = match.group(1), match.group(2)
                if subject.startswith("WIP on") and " " in message:
                    message = "WIP · " + message.split(" ", 1)[1]
            found.append(Stash(index, f"stash@{{{index}}}", sha, short, message, branch, int(when or 0)))
        return found

    def stash_files(self, selector: str) -> list[FileChange]:
        args = ("stash", "show", "-r", "-M", "--raw", "--numstat", selector)
        out = self.git(*args[:2], "--include-untracked", *args[2:], check=False)
        if not out.strip():
            out = self.git(*args, check=False)  # git before 2.32 has no --include-untracked here
        return _changes(out)

    def stash_push(self, message: str, *, untracked: bool = True) -> str:
        args = ["stash", "push"]
        if untracked:
            args.append("--include-untracked")
        if message:
            args += ["-m", message]
        out = self.git(*args)
        if "No local changes" in out:
            raise GitError("No local changes to stash")
        return f"Stashed your changes{f' as “{message}”' if message else ''}"

    def stash_apply(self, selector: str, *, pop: bool = False) -> str:
        self.git("stash", "pop" if pop else "apply", selector)
        return f"{'Popped' if pop else 'Applied'} {selector}"

    def stash_drop(self, selector: str) -> str:
        self.git("stash", "drop", selector)
        return f"Dropped {selector}"

    def stash_branch(self, name: str, selector: str) -> str:
        self.git("stash", "branch", name, selector)
        return f"Created {name} from {selector} and applied it"

    # ----------------------------------------------------------------- tags

    def tags(self) -> list[Tag]:
        fields = [
            "%(refname:short)", "%(objecttype)", "%(objectname)", "%(*objectname)",
            "%(contents:subject)", "%(*contents:subject)", "%(taggername)", "%(authorname)",
            "%(creatordate:unix)",
        ]
        out = self.git(
            "for-each-ref", "--sort=-creatordate", "--format=" + "%1f".join(fields), "refs/tags", check=False
        )
        found: list[Tag] = []
        for line in out.splitlines():
            parts = line.split(SEP)
            if len(parts) != len(fields):
                continue
            name, kind, sha, peeled, subject, peeled_subject, tagger, author, when = parts
            annotated = kind == "tag"
            target = peeled or sha
            found.append(
                Tag(
                    name=name,
                    sha=target,
                    short=target[:7],
                    annotated=annotated,
                    message=subject if annotated else "",
                    subject=peeled_subject if annotated else subject,
                    tagger=tagger if annotated else author,
                    timestamp=int(when or 0),
                )
            )
        return found

    def tag_create(self, name: str, target: str, message: str | None) -> str:
        if message is None:
            self.git("tag", name, target)
            return f"Tagged {target[:7]} as {name}"
        self.git("tag", "--annotate", name, "-m", message or name, target)
        return f"Tagged {target[:7]} as {name} (annotated)"

    def tag_delete(self, name: str) -> str:
        self.git("tag", "--delete", name)
        return f"Deleted tag {name}"

    def tag_push(self, name: str, remote: str) -> str:
        self.git("push", remote, f"refs/tags/{name}", network=True)
        return f"Pushed tag {name} to {remote}"

    def tag_delete_remote(self, name: str, remote: str) -> str:
        self.git("push", remote, "--delete", f"refs/tags/{name}", network=True)
        return f"Deleted tag {name} on {remote}"

    def valid_tag_name(self, name: str) -> bool:
        if not name or name.startswith("-"):
            return False
        try:
            self.git("check-ref-format", f"refs/tags/{name}")
        except GitError:
            return False
        return True

    # ------------------------------------------------------------ worktrees

    def worktrees(self) -> list[Worktree]:
        out = self.git("worktree", "list", "--porcelain", check=False)
        found: list[Worktree] = []
        here = os.path.normcase(os.path.normpath(str(self.root)))
        for block in out.strip().split("\n\n"):
            tree: Worktree | None = None
            for line in block.splitlines():
                key, _, value = line.partition(" ")
                if key == "worktree":
                    tree = Worktree(path=os.path.normpath(value), head="")
                elif tree is None:
                    continue
                elif key == "HEAD":
                    tree.head = value
                elif key == "branch":
                    tree.branch = _shorten(value)
                elif key == "bare":
                    tree.bare = True
                elif key == "locked":
                    tree.locked = value or "locked"
                elif key == "prunable":
                    tree.prunable = value or "its folder is gone"
            if tree is not None:
                tree.current = os.path.normcase(tree.path) == here
                tree.main = not found
                found.append(tree)

        def inspect(tree: Worktree) -> None:
            if tree.bare or tree.prunable or not Path(tree.path).is_dir():
                return
            status = _run(Path(tree.path), ("status", "--porcelain"), check=False, timeout=_LOCAL_TIMEOUT)
            tree.changes = len(status.splitlines())
            if tree.head:
                tree.subject = self.git("show", "-s", "--format=%s", tree.head, "--", check=False).strip()

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(inspect, found))
        return found

    def worktree_add(self, path: str, branch: str, *, create: bool, start: str = "") -> str:
        if create:
            args = ["worktree", "add", "-b", branch, path]
            if start:
                args.append(start)
        else:
            args = ["worktree", "add", path, branch]
        self.git(*args)
        return f"New worktree for {branch} at {path}"

    def worktree_remove(self, path: str, *, force: bool = False) -> str:
        self.git("worktree", "remove", *(["--force"] if force else []), path)
        return f"Removed the worktree at {path}"

    def worktree_prune(self) -> str:
        self.git("worktree", "prune")
        return "Pruned worktrees whose folders are gone"

    # --------------------------------------------------------------- reflog

    def reflog(self, limit: int = 400) -> list[ReflogEntry]:
        out = self.git(
            "reflog", f"-n{limit}", "--date=unix", "--format=%H%x1f%h%x1f%gd%x1f%gs%x1f%s", check=False
        )
        entries: list[ReflogEntry] = []
        for index, line in enumerate(out.splitlines()):
            parts = line.split(SEP)
            if len(parts) != 5:
                continue
            sha, short, selector, message, subject = parts
            when = re.search(r"\{(\d+)\}", selector)
            action, _, rest = message.partition(": ")
            if not rest:
                action, rest = "", message
            for known in _REFLOG_ACTIONS:
                if action.startswith(known):
                    action = known
                    break
            entries.append(
                ReflogEntry(index, f"HEAD@{{{index}}}", sha, short, action or "update", rest, subject,
                            int(when.group(1)) if when else 0)
            )
        if entries:
            oldest = min((e.timestamp for e in entries if e.timestamp), default=0)
            since = [f"--since={oldest - 86400 * 30}"] if oldest else []
            reachable = set(
                self.git("rev-list", "--branches", "--tags", "--remotes", *since, check=False).split()
            )
            if reachable:
                for entry in entries:
                    entry.lost = entry.sha not in reachable and not self._reachable(entry.sha)
        return entries

    def _reachable(self, sha: str) -> bool:
        """Slow path for an old commit the bounded walk above did not reach."""
        out = self.git("for-each-ref", "--count=1", "--contains", sha, "--format=%(refname)",
                       "refs/heads", "refs/tags", "refs/remotes", check=False)
        return bool(out.strip())

    def reset_keep(self, sha: str) -> str:
        """Move the current branch (or HEAD) to ``sha``, keeping local changes."""
        self.git("reset", "--keep", sha)
        return f"Moved back to {sha[:7]} · your uncommitted changes are kept"

    # ---------------------------------------------------------------- diffs

    def _diff(self, *args: str) -> list[FileDiff]:
        out = self.git(
            "-c", "diff.noprefix=false", "-c", "diff.mnemonicPrefix=false",
            "diff", "--no-color", "--no-ext-diff", "-M", "--src-prefix=a/", "--dst-prefix=b/", *args,
            check=False,
        )
        return parse_diff(out)

    def diff_commit(self, sha: str, parents: tuple[str, ...] = ()) -> list[FileDiff]:
        return self._diff(parents[0] if parents else EMPTY_TREE, sha, "--")

    def diff_parents(self, sha: str) -> tuple[str, ...]:
        return tuple(self.git("show", "-s", "--format=%P", sha, "--", check=False).split())

    def diff_merge_preview(self, ref: str) -> list[FileDiff]:
        """What merging ``ref`` would bring: its changes since it split from HEAD."""
        return self._diff(f"HEAD...{ref}", "--")

    def diff_worktree(self) -> list[FileDiff]:
        """Everything not committed yet, staged or not (untracked files are listed by status)."""
        has_head = bool(self.git("rev-parse", "--verify", "--quiet", "HEAD", check=False).strip())
        return self._diff(*(("HEAD",) if has_head else ("--cached",)), "--")

    def diff_stash(self, selector: str) -> list[FileDiff]:
        files = self._diff(f"{selector}^1", selector, "--")
        if self.git("rev-parse", "--verify", "--quiet", f"{selector}^3", check=False).strip():
            files += self._diff(EMPTY_TREE, f"{selector}^3", "--")  # the untracked files it saved
        return files

    # ------------------------------------------------------- files / blame

    def files(self, rev: str = "") -> list[str]:
        if rev:
            out = self.git("ls-tree", "-r", "--name-only", "-z", rev, check=False)
        else:
            out = self.git("ls-files", "-z", check=False)
        return [name for name in out.split("\0") if name]

    def blame(self, path: str, rev: str = "") -> list[BlameLine]:
        out = self.git("blame", "--porcelain", *([rev] if rev else []), "--", path)
        info: dict[str, dict[str, str]] = {}
        lines: list[BlameLine] = []
        sha = ""
        number = 0
        for line in out.split("\n"):
            if line.startswith("\t"):
                meta = info.get(sha, {})
                lines.append(
                    BlameLine(
                        sha=sha,
                        author=meta.get("author", ""),
                        timestamp=int(meta.get("author-time", "0") or 0),
                        summary=meta.get("summary", ""),
                        number=number,
                        text=line[1:].rstrip("\r"),
                    )
                )
                continue
            head = line.split(" ")
            if len(head) >= 3 and len(head[0]) == 40 and all(c in "0123456789abcdef" for c in head[0]):
                sha, number = head[0], int(head[2])
                info.setdefault(sha, {})
            elif sha and " " in line:
                key, _, value = line.partition(" ")
                info[sha][key] = value
        return lines

    # --------------------------------------------------------------- search

    def search(self, mode: str, text: str, limit: int = 300) -> list[SearchHit]:
        """Commits on any branch whose message, author, code or file path matches."""
        args = ["log", "--all", f"-n{limit}", "--decorate=short", "--format=%H%x1f%h%x1f%an%x1f%ct%x1f%D%x1f%s"]
        if mode == "author":
            args += ["-i", f"--author={text}"]
        elif mode == "code":
            args += [f"-S{text}"]
        elif mode == "file":
            args += ["--", f":(icase)*{text}*"]
        else:
            args += ["-i", "--fixed-strings", f"--grep={text}"]
        if mode != "file":
            args.append("--")
        out = self.git(*args, check=False)
        hits: list[SearchHit] = []
        for line in out.splitlines():
            parts = line.split(SEP, 5)
            if len(parts) == 6:
                sha, short, author, when, refs, subject = parts
                hits.append(SearchHit(sha, short, subject, author, int(when or 0), refs))
        return hits

    # ---------------------------------------------------------------- amend

    def status_files(self) -> list[StatusFile]:
        out = self.git("status", "--porcelain=v1", "-z", "--untracked-files=all")
        found: list[StatusFile] = []
        items = out.split("\0")
        index = 0
        while index < len(items):
            item = items[index]
            index += 1
            if len(item) < 4:
                continue
            x, y, path = item[0], item[1], item[3:]
            orig = ""
            if x in "RC":
                orig = items[index] if index < len(items) else ""
                index += 1
            found.append(StatusFile(path, x, y, orig))
        return found

    def head_message(self) -> str:
        return self.git("log", "-1", "--format=%B", "HEAD", "--", check=False).rstrip("\n")

    def head_files(self) -> list[FileChange]:
        parents = self.diff_parents("HEAD")
        out = self.git(
            "diff-tree", "-r", "-M", "--raw", "--numstat", "--no-commit-id",
            parents[0] if parents else EMPTY_TREE, "HEAD", check=False,
        )
        return _changes(out)

    def head_pushed(self) -> list[str]:
        """Remote branches that already contain HEAD: amending would rewrite shared history."""
        out = self.git("branch", "-r", "--contains", "HEAD", "--format=%(refname:short)", check=False)
        return [name for name in out.split() if not name.endswith("/HEAD")]

    # ------------------------------------------------------ stage / commit

    def has_head(self) -> bool:
        return bool(self.git("rev-parse", "--verify", "--quiet", "HEAD", check=False).strip())

    def numstat(self, *, staged: bool) -> dict[str, tuple[int | None, int | None]]:
        """Lines added and removed per file, staged or not (None for binary files)."""
        args = ["diff", "--numstat", "-z", "--no-color", "--no-ext-diff", "--no-renames"]
        if staged:
            if not self.has_head():
                args += ["--cached", EMPTY_TREE]
            else:
                args.append("--cached")
        out = self.git(*args, check=False)
        found: dict[str, tuple[int | None, int | None]] = {}
        for item in out.split("\0"):
            parts = item.split("\t", 2)
            if len(parts) == 3 and parts[2]:
                added, removed, path = parts
                found[path] = (None, None) if added == "-" else (int(added), int(removed))
        return found

    def stage(self, paths: list[str]) -> str:
        self.git("add", "-A", "--", *paths)
        return ""

    def unstage(self, paths: list[str]) -> str:
        if self.has_head():
            self.git("restore", "--staged", "--", *paths)
        else:
            self.git("rm", "--cached", "-r", "-q", "--", *paths)
        return ""

    def stage_all(self) -> str:
        self.git("add", "-A")
        return ""

    def unstage_all(self) -> str:
        if self.has_head():
            self.git("reset", "-q")
        else:
            self.git("rm", "--cached", "-r", "-q", "--", ".")
        return ""

    def discard(self, path: str, *, untracked: bool) -> str:
        """Throw away the unstaged edits to a file, or delete a file git does not track."""
        if untracked:
            self.git("clean", "-f", "-q", "--", path)
            return f"Deleted {path}"
        self.git("restore", "--worktree", "--", path)
        return f"Discarded the changes to {path}"

    def diff_file(self, path: str, *, staged: bool, untracked: bool = False) -> FileDiff | None:
        """One file's staged or unstaged changes; an untracked file shows as all new."""
        if untracked:
            target = self.root / path
            try:
                data = target.read_bytes()[: 2_000_000]
            except OSError:
                return None
            change = FileDiff(path, status="A")
            if b"\0" in data[:8000]:
                change.binary = True
                return change
            lines = data.decode("utf-8", errors="replace").splitlines()
            change.insertions = len(lines)
            change.truncated = len(lines) > _DIFF_FILE_LINES
            lines = lines[:_DIFF_FILE_LINES]
            change.lines = [DiffLine("@", f"@@ -0,0 +1,{len(lines)} @@ new file")]
            change.lines += [DiffLine("+", text, None, number) for number, text in enumerate(lines, 1)]
            return change
        args = ["--cached"] if staged else []
        if staged and not self.has_head():
            args.append(EMPTY_TREE)
        files = self._diff(*args, "--", path)
        return files[0] if files else None

    def commit(self, message: str, *, stage_all: bool = False) -> str:
        if stage_all:
            self.git("add", "-A")
        path = self.git_dir / "MOGIT_COMMIT_MSG"
        path.write_text(message.rstrip() + "\n", encoding="utf-8")
        try:
            self.git("commit", "--cleanup=strip", "-F", str(path))
        finally:
            path.unlink(missing_ok=True)
        short = self.git("rev-parse", "--short", "HEAD", check=False).strip()
        subject = message.strip().splitlines()[0]
        return f"Committed {short} · {subject}"

    def merge_message(self) -> str:
        """The message git prepared for a merge or cherry-pick in progress, without comments."""
        for name in ("MERGE_MSG", "SQUASH_MSG"):
            target = self.git_dir / name
            if target.exists():
                try:
                    text = target.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                return "\n".join(line for line in text.splitlines() if not line.startswith("#")).strip()
        return ""

    def amend(self, message: str, *, add: list[str], unstage: list[str], drop: list[str]) -> str:
        if drop:
            if not self.diff_parents("HEAD"):
                raise GitError("Files can't be taken out of the very first commit")
            self.git("reset", "-q", "HEAD~", "--", *drop)
        if unstage:
            self.git("restore", "--staged", "--", *unstage)
        if add:
            self.git("add", "--", *add)
        path = self.git_dir / "MOGIT_AMEND_MSG"
        path.write_text(message.rstrip() + "\n", encoding="utf-8")
        try:
            self.git("commit", "--amend", "--allow-empty", "--cleanup=strip", "-F", str(path))
        finally:
            path.unlink(missing_ok=True)
        return "Amended the last commit"

    # ------------------------------------------------- interactive rebase

    def rebase_range(self, base: str) -> list[GraphCommit]:
        """Commits after ``base`` up to HEAD, oldest first ("" means from the very first commit)."""
        spec = f"{base}..HEAD" if base else "HEAD"
        out = self.git("log", "--reverse", "-n1000", "--format=%H%x1f%h%x1f%P%x1f%an%x1f%ct%x1f%s", spec, "--")
        commits: list[GraphCommit] = []
        for line in out.splitlines():
            parts = line.split(SEP, 5)
            if len(parts) == 6:
                sha, short, parents, author, when, subject = parts
                commits.append(GraphCommit(sha, short, tuple(parents.split()), subject, author, int(when or 0)))
        return commits

    def merge_base(self, a: str, b: str) -> str:
        return self.git("merge-base", a, b, check=False).strip()

    def is_ancestor(self, ancestor: str, of: str = "HEAD") -> bool:
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        proc = subprocess.run(
            ["git", "merge-base", "--is-ancestor", ancestor, of],
            cwd=self.root, capture_output=True, stdin=subprocess.DEVNULL, creationflags=flags,
        )
        return proc.returncode == 0

    def interactive_rebase(self, base: str, plan: list[tuple[str, str, str | None]]) -> str:
        """Rewrite the commits after ``base`` following ``plan``: (action, sha, new message or None).

        Actions are pick, squash, fixup and drop. A new message is applied right after
        its commit (or after the squash that folds it in) with ``commit --amend``.
        """
        work = self.git_dir / "mogit-rebase"
        work.mkdir(exist_ok=True)
        for old in work.glob("*"):
            old.unlink()
        lines: list[str] = []
        for number, (action, sha, message) in enumerate(plan):
            lines.append(f"{action} {sha}")
            if message is not None and action != "drop":
                note = work / f"message-{number}.txt"
                note.write_text(message.rstrip() + "\n", encoding="utf-8")
                quoted = "'" + note.as_posix().replace("'", "'\\''") + "'"
                lines.append(f"exec git commit --amend --only --allow-empty --cleanup=strip -q -F {quoted}")
        if not any(action != "drop" for action, _, _ in plan):
            lines.append("noop")
        todo = work / "todo"
        todo.write_text("\n".join(lines) + "\n", encoding="utf-8")
        editor = "cp '" + todo.as_posix().replace("'", "'\\''") + "'"
        args = ["rebase", "--interactive", "--autostash", *(["--root"] if not base else [base])]
        self.git(*args, env={"GIT_SEQUENCE_EDITOR": editor, "GIT_EDITOR": "true"})
        return "History rewritten"

    # ------------------------------------------------------------ conflicts

    def conflicts(self) -> list[Conflict]:
        out = self.git("status", "--porcelain=v2", "-z")
        found: list[Conflict] = []
        for item in out.split("\0"):
            if item.startswith("u "):
                parts = item.split(" ", 10)
                if len(parts) == 11:
                    found.append(Conflict(parts[10], parts[1]))
        return found

    def take_side(self, conflict: Conflict, side: str) -> str:
        """Resolve a whole file with ``ours`` or ``theirs``; a side that deleted it deletes it."""
        deleted = (side == "ours" and conflict.code in ("DU", "DD")) or (
            side == "theirs" and conflict.code in ("UD", "DD")
        )
        if deleted:
            self.git("rm", "--quiet", "--", conflict.path)
        else:
            self.git("checkout", f"--{side}", "--", conflict.path)
            self.git("add", "--", conflict.path)
        return f"{conflict.path}: kept {side}"

    def mark_resolved(self, path: str) -> str:
        if (self.root / path).exists():
            self.git("add", "--", path)
        else:
            self.git("rm", "--quiet", "--cached", "--", path)
        return f"Marked {path} as resolved"

    def continue_operation(self, operation: str) -> str:
        self.git(operation, "--continue", env={"GIT_EDITOR": "true"})
        return f"Continued the {operation}"


def _changes(out: str) -> list[FileChange]:
    """Files from ``--raw --numstat`` output: the raw lines, then the counts in the same order."""
    files: list[FileChange] = []
    stats: list[tuple[int | None, int | None]] = []
    for line in out.splitlines():
        if line.startswith(":"):
            meta, _, paths = line.partition("\t")
            files.append(FileChange(meta.split()[-1][:1], paths.split("\t")[-1]))
        elif line[:1].isdigit() or line.startswith("-\t"):
            added, removed = line.split("\t", 2)[:2]
            stats.append((int(added), int(removed)) if added.isdigit() and removed.isdigit() else (None, None))
    for change, (added, removed) in zip(files, stats):
        change.insertions, change.deletions = added, removed
    return files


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

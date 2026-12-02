"""The main screen and application."""

from __future__ import annotations

import time
from typing import Callable

from rich.console import Group, RenderableType
from rich.style import Style
from rich.text import Text
from textual import events, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Footer, Input, Label, Static

from . import art, config, graph
from . import palette as p
from .art import ArtTile
from .git import GRAPH_LIMIT, GRAPH_SCOPES, Branch, CommitDetail, Detail, GitError, GraphCommit, Repo, RepoState
from .graph import GraphRow, RefLabel
from .orbit import OrbitView
from .render import commit_view, detail_view, empty_detail, fuzzy, ref_pill, topbar
from .screens import ChoiceScreen, ConfirmScreen, HelpScreen, PromptScreen, ThemeScreen
from .widgets import BranchList, CursorList, FilterInput, GraphList

_FOLLOW_HEAD = "\0head"
_NARROW = 96  # below this width the side column is hidden
_SHORT = 24  # below this height the art tile is hidden
VIEWS = ("local", "remote", "cleanup", "graph")
_SCOPE_LABELS = {"all": "all branches", "local": "local branches", "current": "current branch only"}
_JUST_COMMIT = "\0commit"  # the "no branch, just this commit" row of the go-to chooser
ART_MODES = ("tile", "big", "off")  # v cycles through these


def _plural(count: int, word: str) -> str:
    suffix = "" if count == 1 else ("es" if word.endswith("ch") else "s")
    return f"{count} {word}{suffix}"


def _delete_warnings(branch: Branch, base: str) -> list[str]:
    if branch.merged:
        return []
    warnings: list[str] = []
    if branch.is_base:
        warnings.append("this is your base branch")
    if branch.base_ahead:
        warnings.append(f"{_plural(branch.base_ahead, 'commit')} not merged into {base}")
    if not branch.upstream:
        warnings.append("never pushed · these commits exist only on this machine")
    elif branch.upstream_gone:
        warnings.append("its remote branch is gone · this is the only copy")
    elif branch.ahead:
        warnings.append(f"{_plural(branch.ahead, 'commit')} not pushed to {branch.upstream}")
    return warnings


def _delete_body(targets: list[Branch], skipped: list[Branch], base: str) -> tuple[RenderableType, bool]:
    parts: list[RenderableType] = []
    danger = False
    for branch in targets[:8]:
        line = Text(no_wrap=True, overflow="ellipsis")
        line.append(branch.name, style=Style(color=p.TEXT, bold=True))
        line.append(f"  {branch.sha}", style=p.BLUE)
        line.append(f"  {branch.subject}", style=p.MUTED)
        parts.append(line)
        warnings = _delete_warnings(branch, base)
        danger = danger or bool(warnings)
        if branch.merged:
            parts.append(Text(f"  ✓ merged into {base}", style=p.PURPLE))
        for warning in warnings:
            parts.append(Text(f"  ! {warning}", style=p.RED))
    if len(targets) > 8:
        parts.append(Text(f"… and {len(targets) - 8} more", style=p.MUTED))
    if skipped:
        names = ", ".join(b.name for b in skipped)
        parts += [Text(), Text(f"Skipping {names} (checked out)", style=p.YELLOW)]
    parts += [Text(), Text("u brings deleted branches back until you quit", style=p.FAINT)]
    return Group(*parts), danger


MAIN_CSS = """
MainScreen {
    background: $background;
    layout: vertical;
}
#topbar {
    height: 1;
    background: $panel;
    padding: 0 1 0 0;
}
#body {
    height: 1fr;
    padding: 1 1 0 1;
}
#left {
    width: 3fr;
    background: $surface;
    border: round $mogit-border;
    border-title-color: $mogit-muted;
    border-subtitle-color: $mogit-faint;
}
#left:focus-within {
    border: round $primary;
}
#side {
    width: 2fr;
    min-width: 38;
    margin-left: 1;
}
#right {
    height: 3fr;
    padding: 0 2;
    background: $surface;
    border: round $mogit-border;
    border-title-color: $mogit-muted;
    scrollbar-size-vertical: 1;
}
#art {
    height: 2fr;
    min-height: 8;
    background: $surface;
    border: round $mogit-border;
    border-title-color: $mogit-muted;
    border-subtitle-color: $mogit-faint;
}
#detail {
    height: auto;
    padding: 1 0;
}
#filterbar {
    display: none;
    height: 1;
    margin: 0 1 1 1;
    background: $panel;
}
#filterbar.-on {
    display: block;
}
#filterbar Label {
    width: 3;
    color: $primary;
    text-style: bold;
    padding: 0 1;
}
#filter {
    width: 1fr;
    background: $panel;
}
#commits, #orbit, MainScreen.-graph #branches {
    display: none;
}
MainScreen.-graph #commits {
    display: block;
}
MainScreen.-graph.-three #commits {
    display: none;
}
MainScreen.-graph.-three #orbit {
    display: block;
}
MainScreen.-narrow #side, MainScreen.-no-detail #side {
    display: none;
}
MainScreen.-short #art, MainScreen.-art-off #art {
    display: none;
}
MainScreen.-art-big #right {
    display: none;
}
MainScreen.-art-big #art {
    display: block;
    height: 1fr;
}
"""


class MainScreen(Screen[None]):
    BINDINGS = [
        Binding("enter", "switch", "Switch"),
        Binding("n", "new", "New"),
        Binding("d", "delete", "Delete"),
        Binding("space", "mark", "Mark"),
        Binding("f", "fetch", "Fetch"),
        Binding("p", "pull", "Pull"),
        Binding("P", "push", "Push"),
        Binding("slash", "filter", "Filter", key_display="/"),
        Binding("tab", "cycle_view(1)", "Views", priority=True),
        Binding("t", "theme", "Theme"),
        Binding("question_mark", "help", "Help", key_display="?"),
        Binding("q", "app.quit", "Quit"),
        Binding("shift+tab", "cycle_view(-1)", show=False, priority=True),
        Binding("1", "view('local')", show=False),
        Binding("2", "view('remote')", show=False),
        Binding("3", "view('cleanup')", show=False),
        Binding("4", "view('graph')", show=False),
        Binding("c", "cherry_pick", show=False),
        Binding("z", "three", show=False),
        Binding("r", "rename", show=False),
        Binding("minus", "previous", show=False),
        Binding("x", "mark_stale", show=False),
        Binding("a", "mark_all", show=False),
        Binding("v", "toggle_art", show=False),
        Binding("V", "next_shape", show=False),
        Binding("u", "undo", show=False),
        Binding("y", "copy", show=False),
        Binding("s", "sort", show=False),
        Binding("i", "toggle_detail", show=False),
        Binding("m", "merge", show=False),
        Binding("b", "rebase", show=False),
        Binding("A", "abort", show=False),
        Binding("R", "reload", show=False),
        Binding("J", "scroll_detail(4)", show=False),
        Binding("K", "scroll_detail(-4)", show=False),
        Binding("escape", "escape", show=False),
    ]

    def __init__(
        self,
        repo: Repo,
        *,
        art_mode: str = "tile",
        shape: str = art.DEFAULT_SHAPE,
        scope: str = "all",
        three: bool = False,
    ) -> None:
        super().__init__()
        self.repo = repo
        self.three = three  # draw the Graph tab in 3D
        self.scope = scope if scope in GRAPH_SCOPES else "all"  # which branches the graph follows
        self.graph_rows: list[GraphRow] = []
        self._known: dict[str, GraphCommit] = {}
        self._graph_sig: tuple | None = None  # the refs the loaded graph was drawn from
        self._graph_wanted: tuple | None = None  # the refs a load in flight will show
        self._pending_commit: str | None = _FOLLOW_HEAD  # where the graph cursor goes next
        self._commit_cache: dict[str, CommitDetail] = {}
        self.art_mode = art_mode if art_mode in ART_MODES else "tile"
        self._shape = shape
        self.state: RepoState | None = None
        self.view = "local"
        self.sort = "recent"
        self.filter_text = ""
        self.busy = ""
        self._frame = 0
        self._pending_focus: str | None = _FOLLOW_HEAD
        self._detail_cache: dict[tuple[str, str, str], Detail] = {}
        self._detail_timer = None
        self._undo: list[list[tuple[str, str, str]]] = []
        self._last_refresh = 0.0

    # ------------------------------------------------------------ layout

    def compose(self) -> ComposeResult:
        yield Static(id="topbar")
        with Horizontal(id="body"):
            with Vertical(id="left"):
                with Horizontal(id="filterbar"):
                    yield Label("/")
                    yield FilterInput(placeholder="type to filter", id="filter", compact=True)
                yield BranchList(id="branches")
                yield GraphList(id="commits")
                yield OrbitView(id="orbit")
            with Vertical(id="side"):
                with VerticalScroll(id="right", can_focus=False):
                    yield Static(id="detail")
                yield ArtTile(self._shape, id="art")
        yield Footer(show_command_palette=False)

    def on_mount(self) -> None:
        self.blist = self.query_one(BranchList)
        self.glist = self.query_one(GraphList)
        self.orbit = self.query_one(OrbitView)
        self.orbit.source = self.glist  # the 3D view draws the flat graph's rows and moves its cursor
        self.set_class(self.three, "-three")
        self.tile = self.query_one(ArtTile)
        self.query_one("#right").border_title = "Details"
        self.query_one("#detail", Static).auto_links = False  # buttons keep the colours mogit gives them
        self.blist.focus()
        self._update_chrome()
        self._update_art()
        self.set_interval(0.1, self._tick)
        self.refresh_state(True)

    def on_resize(self, event: events.Resize) -> None:
        self.set_class(event.size.width < _NARROW, "-narrow")
        self.set_class(event.size.height < _SHORT, "-short")
        self._update_topbar()
        self._update_art()

    def _update_art(self) -> None:
        """Lay out and label the art tile, and only animate it while it is on screen."""
        if not hasattr(self, "tile"):  # focus can arrive before on_mount has built the tile
            return
        mode = self.art_mode
        self.set_class(mode == "off", "-art-off")
        self.set_class(mode == "big", "-art-big")
        hidden = (
            mode == "off"
            or self.has_class("-narrow")
            or self.has_class("-no-detail")
            or (mode == "tile" and self.has_class("-short"))
        )
        self.tile.playing = not hidden and self.app.app_focus
        self.orbit.playing = self.view == "graph" and self.three and self.app.app_focus
        self.tile.border_title = art.label(self.tile.shape_name)
        self.tile.border_subtitle = "V next · v " + ("hide" if mode == "big" else "larger")

    def repaint(self) -> None:
        """Redraw everything hand-coloured, after the theme changed."""
        self._update_chrome()
        self._update_topbar()
        self.blist.refresh()
        self.glist.refresh()
        self.orbit.retheme()
        self.tile.retheme()
        if self.view == "graph":
            self._show_commit(self.glist.current)
        else:
            self._show_detail(self.blist.current)

    @property
    def lst(self) -> CursorList:
        """The list on screen: commits in the Graph tab, branches everywhere else."""
        return self.glist if self.view == "graph" else self.blist

    def focus_list(self) -> None:
        if self.view == "graph" and self.three:
            self.orbit.focus()
        else:
            self.lst.focus()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "mark" and self.view == "graph":
            return False  # nothing to mark in the graph: keep it out of the footer
        return True

    def _tick(self) -> None:
        if self.busy:
            self._frame += 1
            self._update_topbar()

    # ------------------------------------------------------- state / rows

    def _call(self, callback: Callable, *args) -> None:
        try:
            self.app.call_from_thread(callback, *args)
        except Exception:
            pass  # app is shutting down

    @work(thread=True, exclusive=True, group="refresh")
    def refresh_state(self, fresh: bool = False) -> None:
        try:
            state = self.repo.snapshot(fresh=fresh)
        except GitError as error:
            self._call(self.notify_error, str(error))
            return
        self._call(self._apply_state, state)

    def refresh_if_idle(self) -> None:
        """Cheap refresh for when the terminal regains focus."""
        if self.busy or time.monotonic() - self._last_refresh < 2:
            return
        self.refresh_state(False)

    def _apply_state(self, state: RepoState) -> None:
        self.state = state
        self._last_refresh = time.monotonic()
        keep = None
        if self._pending_focus == _FOLLOW_HEAD:
            keep = state.head
        elif self._pending_focus:
            keep = self._pending_focus
        self._pending_focus = None
        self._rebuild(keep)
        self._update_topbar()

    def _rebuild(self, keep: str | None = None) -> None:
        state = self.state
        if state is None:
            return
        if self.view == "graph":
            self._show_graph()
            self._ensure_graph()
            return
        remote = self.view == "remote"
        cleanup = self.view == "cleanup"
        rows = state.remote if remote else state.cleanup if cleanup else state.local
        if self.filter_text:
            rows = [b for b in rows if fuzzy(self.filter_text, b.name) is not None]
        if self.sort == "name":
            rows = sorted(rows, key=lambda b: b.name.lower())
        else:
            rows = sorted(rows, key=lambda b: -b.timestamp)
        if cleanup:
            rows.sort(key=lambda b: not b.merged)  # stable: the safe ones first
        else:
            rows.sort(key=lambda b: not b.is_current)  # stable: current branch first

        if self.filter_text:
            empty = f'No branches match "{self.filter_text}"'
        elif remote:
            empty = "No remote branches · f fetches"
        elif cleanup:
            empty = "Nothing to clean up · every other branch is unmerged and on a remote"
        else:
            empty = "No branches yet"
        if keep is None and self.blist.current is not None:
            keep = self.blist.current.name
        self.blist.set_rows(
            rows,
            remote_view=remote,
            base_label=state.base,
            query=self.filter_text,
            keep=keep,
            empty_message=empty,
        )
        self._update_chrome()

    def _update_chrome(self) -> None:
        left = self.query_one("#left")
        state = self.state
        counts = {
            "local": f" {len(state.local)}" if state else " 0",
            "remote": f" {len(state.remote)}" if state else " 0",
            "cleanup": f" {len(state.cleanup)}" if state else " 0",
            "graph": "",
        }
        on, off = f"bold {p.BLUE}", p.FAINT
        left.border_title = f" [{p.BORDER}]│[/] ".join(
            f"[{on if view == self.view else off}]{view.capitalize()}{counts[view]}[/]" for view in VIEWS
        )
        if self.view == "graph":
            notes = [f"showing {_SCOPE_LABELS[self.scope]}"]
            if self.three:
                notes.insert(0, f"[{p.BLUE}]3D[/]")
            if self._graph_sig is not None:
                total = len(self.graph_rows)
                notes.append(f"latest {total} commits" if total >= GRAPH_LIMIT else _plural(total, "commit"))
            if self.filter_text:
                notes.insert(0, f"{len(self.glist.rows)} shown")
            left.border_subtitle = " · ".join(notes)
            return
        notes = [f"sort: {self.sort}"]
        if self.view == "cleanup" and state:
            safe = sum(1 for b in self.blist.rows if b.merged)
            risky = len(self.blist.rows) - safe
            if risky:
                notes.insert(0, f"[{p.YELLOW}]{risky} with unmerged work[/]")
            if safe:
                notes.insert(0, f"[{p.PURPLE}]{safe} merged[/]")
        if self.filter_text and state:
            notes.insert(0, f"{len(self.blist.rows)} shown")
        if self.blist.marked:
            notes.insert(0, f"[{p.YELLOW}]◆ {len(self.blist.marked)} marked[/]")
        left.border_subtitle = " · ".join(notes)

    def _update_topbar(self) -> None:
        self.query_one("#topbar", Static).update(
            topbar(self.state, self.repo.name, self.busy, self._frame, self.size.width < _NARROW)
        )

    def notify_error(self, message: str) -> None:
        self.notify(message.strip(), title="git", severity="error", timeout=10, markup=False)

    # ------------------------------------------------------------ detail

    def _detail_key(self, branch: Branch) -> tuple[str, str, str]:
        base_sha = ""
        if self.state and self.state.base:
            base = self.state.find(self.state.base)
            base_sha = base.sha if base else ""
        return (branch.ref, branch.sha, base_sha)

    def on_branch_list_highlighted(self, event: BranchList.Highlighted) -> None:
        if self.view != "graph":
            self._show_detail(event.branch)

    def on_graph_list_highlighted(self, event: GraphList.Highlighted) -> None:
        if self.view == "graph":
            self._show_commit(event.row)
            self.orbit.sync()

    def on_graph_list_chosen(self, event: GraphList.Chosen) -> None:
        self.action_switch()

    def on_orbit_view_chosen(self, event: OrbitView.Chosen) -> None:
        self.action_switch()

    def on_branch_list_chosen(self, event: BranchList.Chosen) -> None:
        self.action_switch()

    def _show_detail(self, branch: Branch | None) -> None:
        body = self.query_one("#detail", Static)
        if self._detail_timer is not None:
            self._detail_timer.stop()
            self._detail_timer = None
        if branch is None or self.state is None:
            body.update(empty_detail("" if self.state is None else "No branch selected"))
            return
        key = self._detail_key(branch)
        cached = self._detail_cache.get(key)
        body.update(detail_view(branch, self.state, cached, cleanup=self.view == "cleanup"))
        self.query_one("#right").scroll_home(animate=False)
        if cached is None:
            base_ref = self.state.base_ref
            self._detail_timer = self.set_timer(
                0.12, lambda: self._load_detail(branch.ref, base_ref, key)
            )

    @work(thread=True, exclusive=True, group="detail")
    def _load_detail(self, ref: str, base_ref: str, key: tuple[str, str, str]) -> None:
        try:
            detail = self.repo.detail(ref, base_ref)
        except GitError:
            detail = Detail()
        self._call(self._detail_loaded, key, detail)

    def _detail_loaded(self, key: tuple[str, str, str], detail: Detail) -> None:
        if len(self._detail_cache) > 400:
            self._detail_cache.clear()
        self._detail_cache[key] = detail
        branch = self.blist.current
        if branch is not None and self.state is not None and self._detail_key(branch) == key:
            self.query_one("#detail", Static).update(
                detail_view(branch, self.state, detail, cleanup=self.view == "cleanup")
            )

    # -------------------------------------------------------------- graph

    def _graph_signature(self) -> tuple:
        """Changes whenever a branch or HEAD moves, which is when the graph must be redrawn."""
        state = self.state
        assert state is not None
        return (self.scope, state.head, state.head_sha, tuple((b.ref, b.sha) for b in state.branches))

    def _ensure_graph(self) -> None:
        """Load the history if what is on screen no longer matches the repository."""
        if self.state is None:
            return
        signature = self._graph_signature()
        if signature == self._graph_sig:
            target = self._take_pending()
            if target:
                self.glist.jump_to(target)
        elif signature != self._graph_wanted:
            self._graph_wanted = signature
            self._load_graph(signature, self.scope)

    @work(thread=True, group="graph")
    def _load_graph(self, signature: tuple, scope: str) -> None:
        try:
            rows = graph.layout(self.repo.graph(scope))
        except GitError as error:
            self._call(self.notify_error, str(error))
            rows = []
        self._call(self._graph_loaded, signature, rows)

    def _graph_loaded(self, signature: tuple, rows: list[GraphRow]) -> None:
        if signature != self._graph_wanted:
            return  # a newer load is on its way
        self._graph_wanted = None
        self._graph_sig = signature
        self.graph_rows = rows
        self._known = {row.commit.sha: row.commit for row in rows}
        self._commit_cache.clear()
        if self.view == "graph":
            self._show_graph(self._take_pending())
            self._ensure_graph()  # in case something moved while this was loading

    def _take_pending(self) -> str | None:
        """The commit the cursor was asked to land on, once."""
        target, self._pending_commit = self._pending_commit, None
        if target == _FOLLOW_HEAD:
            return next((row.commit.sha for row in self.graph_rows if row.commit.head), None)
        return target

    def _show_graph(self, keep: str | None = None) -> None:
        rows = self.graph_rows
        tokens = self.filter_text.lower().split()
        if tokens:
            rows = [row for row in rows if row.matches(tokens)]
        if keep is None and self.glist.current is not None:
            keep = self.glist.current.commit.sha
        if self._graph_sig is None:
            empty = "Loading history…"
        elif tokens:
            empty = f'No commits match "{self.filter_text}"'
        else:
            empty = "No commits yet"
        self.glist.set_rows(rows, flat=bool(tokens), query=self.filter_text, keep=keep, empty_message=empty)
        self.orbit.sync(snap=True)
        self._update_chrome()

    def _show_commit(self, row: GraphRow | None) -> None:
        body = self.query_one("#detail", Static)
        if self._detail_timer is not None:
            self._detail_timer.stop()
            self._detail_timer = None
        if row is None or self.state is None:
            body.update(empty_detail("" if self._graph_sig is None else "No commit selected"))
            return
        commit = row.commit
        cached = self._commit_cache.get(commit.sha)
        body.update(commit_view(row, self.state, cached, self._known))
        self.query_one("#right").scroll_home(animate=False)
        if cached is None:
            signature = self._graph_sig
            self._detail_timer = self.set_timer(
                0.12, lambda: self._load_commit(commit.sha, commit.parents, signature)
            )

    @work(thread=True, exclusive=True, group="detail")
    def _load_commit(self, sha: str, parents: tuple[str, ...], signature: tuple | None) -> None:
        try:
            detail = self.repo.commit_detail(sha, parents)
        except GitError:
            detail = CommitDetail()
        self._call(self._commit_loaded, sha, detail, signature)

    def _commit_loaded(self, sha: str, detail: CommitDetail, signature: tuple | None) -> None:
        if signature != self._graph_sig:
            return  # read before the graph changed: where it sits relative to HEAD may be stale
        self._commit_cache[sha] = detail
        row = self.glist.current
        if self.view == "graph" and row is not None and self.state is not None and row.commit.sha == sha:
            self.query_one("#detail", Static).update(commit_view(row, self.state, detail, self._known))

    def _commit_row(self) -> GraphRow | None:
        """Highlighted commit, or None after telling the user why not."""
        if self.state is None:
            return None
        row = self.glist.current
        if row is None:
            self.notify("No commit selected", severity="warning")
        return row

    def _branches_at(self, row: GraphRow) -> list[Branch]:
        assert self.state is not None
        refs = set(row.commit.refs)
        return [b for b in self.state.branches if b.ref in refs]

    def _pick_local(self, verb: str, then: Callable[[Branch], None]) -> None:
        """Run ``then`` on the local branch at the highlighted commit; ask which if there are several."""
        row = self._commit_row()
        if row is None:
            return
        local = [b for b in self._branches_at(row) if not b.is_remote]
        if not local:
            self.notify(
                f"No local branch points at this commit · {verb.lower()} works on a branch's newest commit",
                severity="warning",
            )
            return
        if len(local) == 1:
            then(local[0])
            return
        choices = [
            (b.name, ref_pill(RefLabel("current" if b.is_current else "local", b.name)), "")
            for b in local
        ]

        def answered(name: str | None) -> None:
            if name:
                then(next(b for b in local if b.name == name))

        body = Text(f"{len(local)} branches point at {row.commit.short}", style=p.MUTED)
        self.app.push_screen(ChoiceScreen(f"{verb} which branch?", body, choices, confirm=verb), answered)

    def _goto_commit(self) -> None:
        """Move the working tree to the highlighted commit, onto a branch if one sits there."""
        row = self._commit_row()
        if row is None or self.state is None:
            return
        state, commit = self.state, row.commit
        here = self._branches_at(row)
        have = {b.name for b in state.local}
        options = [b for b in here if not b.is_remote and not b.is_current and not b.worktree]
        for branch in here:  # remote branches that have no local branch yet
            target = branch.tracked_by or branch.leaf
            if branch.is_remote and target not in have:
                have.add(target)
                options.append(branch)
        if not options:
            if commit.head:
                self.notify(f"Already on {state.head}" if state.head else "You are already on this commit")
            else:
                self._go_detached(row)
            return
        if len(options) == 1:
            self._switch_branch(options[0], commit.sha)
            return
        choices = [
            (
                b.name,
                ref_pill(RefLabel("remote" if b.is_remote else "local", b.name)),
                "check out as a local branch" if b.is_remote else "switch to this branch",
            )
            for b in options
        ]
        if not commit.head:
            label = Text(f" just commit {commit.short} ", style=p.TEXT)
            choices.append((_JUST_COMMIT, label, "on no branch (detached)"))

        def answered(key: str | None) -> None:
            if key == _JUST_COMMIT:
                self._go_detached(row)
            elif key:
                self._switch_branch(next(b for b in options if b.name == key), commit.sha)

        body = Text(no_wrap=True, overflow="ellipsis")
        body.append("More than one branch points at ", style=p.MUTED)
        body.append(commit.short, style=p.BLUE)
        self.app.push_screen(ChoiceScreen("Go to", body, choices, confirm="Go"), answered)

    def _go_detached(self, row: GraphRow) -> None:
        assert self.state is not None
        commit, repo, back = row.commit, self.repo, self.state.head

        def run() -> str:
            message = repo.checkout_commit(commit.sha)
            hint = f"- goes back to {back}" if back else "- goes back"
            return f"{message} · {commit.subject}\nYou are on no branch now · {hint}"

        self._checkout(_FOLLOW_HEAD, f"going to {commit.short}", run, commit=commit.sha)

    # --------------------------------------------------------- git runner

    def _start(
        self,
        label: str,
        fn: Callable[[], str],
        *,
        on_error: Callable[[GitError], bool] | None = None,
        after: Callable[[], None] | None = None,
        fresh: bool = False,
    ) -> bool:
        if self.busy:
            self.notify(f"Still {self.busy}…", severity="warning")
            return False
        self.busy = label
        self._update_topbar()
        self._run(fn, on_error, after, fresh)
        return True

    @work(thread=True, group="op")
    def _run(self, fn, on_error, after, fresh) -> None:
        try:
            message = fn()
        except GitError as error:
            self._call(self._failed, error, on_error)
        except Exception as error:  # never leave the UI stuck on "busy"
            self._call(self._failed, GitError(str(error)), on_error)
        else:
            self._call(self._done, message, after, fresh)

    def _done(self, message: str, after, fresh: bool) -> None:
        self.busy = ""
        if message:
            self.notify(message, markup=False)
        if after is not None:
            after()
        self._update_topbar()
        self.refresh_state(fresh)

    def _failed(self, error: GitError, on_error) -> None:
        self.busy = ""
        self._pending_focus = None
        self._pending_commit = None
        if on_error is None or not on_error(error):
            self.notify_error(str(error))
        self._update_topbar()
        self.refresh_state(False)

    # ------------------------------------------------------------ helpers

    def _selected(self, *, local_only: str = "") -> Branch | None:
        """Highlighted branch, or None after telling the user why not."""
        if self.state is None:
            return None
        branch = self.blist.current
        if branch is None:
            self.notify("No branch selected", severity="warning")
            return None
        if local_only and branch.is_remote:
            self.notify(f"{local_only} works on local branches · tab switches", severity="warning")
            return None
        return branch

    def _head_label(self) -> str:
        assert self.state is not None
        return self.state.head or f"detached HEAD ({self.state.head_sha})"

    # ------------------------------------------------------------ actions

    def action_switch(self) -> None:
        if self.view == "graph":
            self._goto_commit()
            return
        branch = self._selected()
        if branch is not None and self.state is not None:
            self._switch_branch(branch)

    def _switch_branch(self, branch: Branch, commit: str | None = None) -> None:
        assert self.state is not None
        if branch.is_current:
            self.notify(f"Already on {branch.name}")
            return
        if branch.worktree:
            self.notify_error(f"{branch.name} is checked out in another worktree:\n{branch.worktree}")
            return
        repo = self.repo
        if branch.is_remote:
            target = branch.tracked_by or branch.leaf
            existing = self.state.find(target)
            if existing is not None and not existing.is_remote:
                switch = lambda: repo.switch(target)
            else:
                switch = lambda: repo.switch_tracking(branch.name, target)
        else:
            target = branch.name
            switch = lambda: repo.switch(target)

        self._checkout(target, f"switching to {target}", switch, commit=commit)

    def _checkout(
        self, target: str, label: str, fn: Callable[[], str], *, commit: str | None = None
    ) -> None:
        """Run something that moves HEAD; offer to stash if local changes block it.

        ``target`` is the branch to highlight afterwards; in the graph the
        cursor goes to ``commit`` instead (or to wherever HEAD ends up).
        """
        repo = self.repo

        def go(run: Callable[[], str], on_error) -> None:
            self._pending_focus = target
            if self.view == "graph":  # stay in the graph and follow HEAD there
                self._pending_commit = commit or _FOLLOW_HEAD
                if not self._start(label, run, on_error=on_error):
                    self._pending_commit = None
            elif self._start(label, run, on_error=on_error) and self.view != "local":
                self.view = "local"  # the branch you land on is listed there
                self.blist.set_marks(set())

        def blocked(error: GitError) -> bool:
            # Decide from git's own message, not self.state: files may have been
            # edited since the last refresh.
            message = str(error).strip()
            if not any(hint in message for hint in ("overwritten", "local changes")):
                return False  # failed for another reason; stashing would not help
            reason = "\n".join(message.splitlines()[:6])
            body = Group(
                Text(reason, style=p.MUTED),
                Text(),
                Text("Stash your changes and carry on anyway?", style=p.TEXT),
            )

            def answered(ok: bool | None) -> None:
                if ok:  # no second offer: a failure after stashing is reported as-is
                    go(lambda: repo.stash_and_switch(fn), None)

            self.app.push_screen(
                ConfirmScreen("Local changes are in the way", body, confirm="Stash & continue"),
                answered,
            )
            return True

        go(fn, blocked)

    def action_previous(self) -> None:
        self._checkout(_FOLLOW_HEAD, "going back", self.repo.switch_previous)

    def action_new(self) -> None:
        if self.view == "graph":
            row = self._commit_row()
            if row is None or self.state is None:
                return
            start, shown, commit = row.commit.sha, row.commit.short, row.commit.sha
        else:
            branch = self._selected()
            if branch is None or self.state is None:
                return
            start, shown, commit = branch.name, branch.name, None
        state, repo = self.state, self.repo

        def validate(name: str) -> str | None:
            if not name:
                return "Enter a branch name"
            if state.find(name) is not None:
                return "A branch with that name already exists"
            if not repo.valid_branch_name(name):
                return "That is not a valid branch name"
            return None

        def answered(name: str | None) -> None:
            if not name:
                return
            self._checkout(
                name, f"creating {name}", lambda: repo.create(name, start, shown), commit=commit
            )

        body = Text.assemble(
            ("Create a branch from ", p.MUTED),
            (shown, Style(color=p.TEXT, bold=True)),
            (" and switch to it", p.MUTED),
        )
        self.app.push_screen(
            PromptScreen("New branch", body, placeholder="feature/my-change", validate=validate),
            answered,
        )

    def action_rename(self) -> None:
        if self.view == "graph":
            self._pick_local("Rename", self._rename)
            return
        branch = self._selected(local_only="Rename")
        if branch is not None:
            self._rename(branch)

    def _rename(self, branch: Branch) -> None:
        if self.state is None:
            return
        state, repo, old = self.state, self.repo, branch.name

        def validate(name: str) -> str | None:
            if not name:
                return "Enter a branch name"
            if name == old:
                return "That is already its name"
            if state.find(name) is not None:
                return "A branch with that name already exists"
            if not repo.valid_branch_name(name):
                return "That is not a valid branch name"
            return None

        def answered(name: str | None) -> None:
            if name:
                self._pending_focus = name
                self._start(f"renaming {old}", lambda: repo.rename(old, name))

        body = Text.assemble(("Rename ", p.MUTED), (old, Style(color=p.TEXT, bold=True)))
        self.app.push_screen(
            PromptScreen("Rename branch", body, value=old, validate=validate, confirm="Rename"),
            answered,
        )

    def action_delete(self) -> None:
        if self.state is None:
            return
        if self.view == "remote":
            self._delete_remote()
            return
        if self.view == "graph":
            self._pick_local("Delete", lambda branch: self._confirm_delete([branch]))
            return
        marked = [b for b in self.blist.rows if b.name in self.blist.marked]
        if not marked:
            branch = self._selected()
            if branch is None:
                return
            marked = [branch]
        self._confirm_delete(marked)

    def _confirm_delete(self, marked: list[Branch]) -> None:
        assert self.state is not None
        skipped = [b for b in marked if b.is_current or b.worktree]
        targets = [b for b in marked if b not in skipped]
        if not targets:
            self.notify("That branch is checked out · switch away first", severity="warning")
            return
        repo = self.repo
        body, danger = _delete_body(targets, skipped, self.state.base or "the base branch")
        deleted: list[tuple[str, str, str]] = []

        def run() -> str:
            failures: list[str] = []
            for branch in targets:
                try:
                    repo.delete(branch.name)
                except GitError as error:
                    failures.append(f"{branch.name}: {error}")
                else:
                    upstream = "" if branch.upstream_gone else branch.upstream
                    deleted.append((branch.name, branch.sha, upstream))
            if failures and not deleted:
                raise GitError("\n".join(failures))
            if len(deleted) == 1:
                message = f"Deleted {deleted[0][0]} (was {deleted[0][1]}) · u to undo"
            else:
                message = f"Deleted {len(deleted)} branches · u to undo"
            if failures:
                message += f"\n{len(failures)} failed: {failures[0]}"
            return message

        def after() -> None:
            self._undo.append(deleted)
            self.blist.set_marks(set())

        def answered(ok: bool | None) -> None:
            if ok:
                self._start(f"deleting {_plural(len(targets), 'branch')}", run, after=after)

        title = "Delete branch" if len(targets) == 1 else f"Delete {len(targets)} branches"
        self.app.push_screen(ConfirmScreen(title, body, confirm="Delete", danger=danger), answered)

    def _delete_remote(self) -> None:
        branch = self._selected()
        if branch is None:
            return
        if branch.is_base:
            self.notify_error(f"{branch.name} is the base branch · not deleting it from here")
            return
        repo = self.repo
        parts: list[RenderableType] = [
            Text.assemble(
                ("Delete ", p.MUTED),
                (branch.leaf, Style(color=p.TEXT, bold=True)),
                (" from ", p.MUTED),
                (branch.remote, Style(color=p.TEXT, bold=True)),
                ("?", p.MUTED),
            ),
            Text(),
            Text("! This removes the branch for everyone using the remote.", style=p.RED),
        ]
        if branch.base_ahead and not branch.merged and self.state and self.state.base:
            parts.append(
                Text(
                    f"! {_plural(branch.base_ahead, 'commit')} not merged into {self.state.base}",
                    style=p.RED,
                )
            )
        if branch.tracked_by:
            parts.append(Text(f"Your local branch {branch.tracked_by} is kept.", style=p.MUTED))

        def answered(ok: bool | None) -> None:
            if ok:
                self._start(
                    f"deleting {branch.name}", lambda: repo.delete_remote(branch.remote, branch.leaf)
                )

        self.app.push_screen(
            ConfirmScreen("Delete remote branch", Group(*parts), confirm="Delete on remote", danger=True),
            answered,
        )

    def action_undo(self) -> None:
        if not self._undo:
            self.notify("Nothing to undo")
            return
        batch = self._undo.pop()
        repo = self.repo

        def run() -> str:
            for name, sha, upstream in batch:
                repo.restore(name, sha, upstream)
            if len(batch) == 1:
                return f"Restored {batch[0][0]}"
            return f"Restored {len(batch)} branches"

        self._pending_focus = batch[0][0]
        if self._start("restoring", run):
            if self.view == "remote":
                self.view = "local"
        else:
            self._undo.append(batch)

    def action_mark(self) -> None:
        if self.view == "graph":
            return
        branch = self._selected(local_only="Marking")
        if branch is None:
            return
        if branch.is_current or branch.worktree:
            self.notify("That branch is checked out · it can't be deleted", severity="warning")
        else:
            self.blist.toggle_mark(branch.name)
        self.blist.action_move(1)
        self._update_chrome()

    def action_mark_stale(self) -> None:
        if self.state is None:
            return
        if self.view in ("remote", "graph"):
            self.notify("Clean-up works on local branches · 3 opens the Cleanup tab", severity="warning")
            return
        stale = {b.name for b in self.blist.rows if b.stale and not b.worktree}
        if not stale:
            self.notify("Nothing to clean up · no merged or gone branches")
            return
        self.blist.set_marks(stale)
        self._update_chrome()
        self.notify(f"Marked {_plural(len(stale), 'merged or gone branch')} · d deletes them")

    def action_mark_all(self) -> None:
        if self.state is None:
            return
        if self.view != "cleanup":
            self.notify("a marks every branch in the Cleanup tab · 3 opens it", severity="warning")
            return
        names = {b.name for b in self.blist.rows}
        if not names:
            self.notify("Nothing to clean up")
            return
        if self.blist.marked == names:  # pressing a again clears
            self.blist.set_marks(set())
            self._update_chrome()
            return
        self.blist.set_marks(names)
        self._update_chrome()
        risky = sum(1 for b in self.blist.rows if not b.merged)
        note = f" · {risky} with unmerged work" if risky else ""
        self.notify(f"Marked {_plural(len(names), 'branch')}{note} · d deletes them")

    def action_escape(self) -> None:
        bar = self.query_one("#filterbar")
        if bar.has_class("-on"):
            bar.remove_class("-on")
            self.query_one(FilterInput).value = ""
            self.filter_text = ""
            self.focus_list()
            self._rebuild()
        elif self.blist.marked:
            self.blist.set_marks(set())
            self._update_chrome()

    def action_filter(self) -> None:
        self.query_one("#filterbar").add_class("-on")
        self.query_one(FilterInput).focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "filter":
            self.filter_text = event.value.strip()
            self._rebuild()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "filter":
            if not self.filter_text:
                self.query_one("#filterbar").remove_class("-on")
            self.focus_list()

    def action_cycle_view(self, step: int) -> None:
        self.action_view(VIEWS[(VIEWS.index(self.view) + step) % len(VIEWS)])

    def action_view(self, view: str) -> None:
        if view == self.view or view not in VIEWS:
            return
        self.view = view
        self.set_class(view == "graph", "-graph")
        self.query_one("#right").border_title = "Commit" if view == "graph" else "Details"
        self.blist.set_marks(set())
        if view != "graph":
            self.blist.cursor = 0
        if not isinstance(self.focused, Input):  # typing in the filter box carries on
            self.focus_list()
        self.refresh_bindings()
        self._update_art()
        self._rebuild(keep="")

    def action_sort(self) -> None:
        if self.view == "graph":  # in the graph, s chooses which branches are drawn
            self.scope = GRAPH_SCOPES[(GRAPH_SCOPES.index(self.scope) + 1) % len(GRAPH_SCOPES)]
            config.save(graph=self.scope)
            self._ensure_graph()
            self._update_chrome()
            return
        self.sort = "name" if self.sort == "recent" else "recent"
        self._rebuild()

    def action_three(self) -> None:
        """Flip the Graph tab between the flat graph and the 3D one (opening the tab if needed)."""
        if self.view != "graph":
            self.three = True
            self.set_class(True, "-three")
            self.action_view("graph")
        else:
            self.three = not self.three
            self.set_class(self.three, "-three")
            if not isinstance(self.focused, Input):
                self.focus_list()
            self._update_art()
            self._update_chrome()
            self.orbit.sync(snap=True)
        config.save(graph_view="3d" if self.three else "flat")

    def action_jump(self, sha: str) -> None:
        """Move the graph cursor to a commit (the parent links in the commit tile)."""
        if self.view == "graph" and not self.glist.jump_to(sha):
            self.notify("That commit is not in the list right now", severity="warning")

    def action_toggle_detail(self) -> None:
        self.toggle_class("-no-detail")
        self._update_art()

    def action_toggle_art(self) -> None:
        """Cycle the art tile: small tile, large (in place of the details), off."""
        self.art_mode = ART_MODES[(ART_MODES.index(self.art_mode) + 1) % len(ART_MODES)]
        self._update_art()
        config.save(art=self.art_mode)
        if self.art_mode != "off" and not self.tile.playing:
            self.notify("The art tile needs a larger window (and the side column, i) to show")

    def action_next_shape(self) -> None:
        if self.art_mode == "off":
            self.action_toggle_art()
        self.tile.next_shape()

    def on_art_tile_shape_changed(self, event: ArtTile.ShapeChanged) -> None:
        self._update_art()
        config.save(shape=event.name)

    def action_theme(self) -> None:
        before = p.current

        def answered(name: str | None) -> None:
            if name and name != before:
                config.save(theme=name)
                self.notify(f"Theme: {p.PALETTES[name].label}")

        self.app.push_screen(ThemeScreen(), answered)

    def action_scroll_detail(self, amount: int) -> None:
        self.query_one("#right").scroll_relative(y=amount, animate=False)

    def action_help(self) -> None:
        self.app.push_screen(HelpScreen())

    def action_reload(self) -> None:
        self._detail_cache.clear()
        self._graph_sig = self._graph_wanted = None  # tags and rewritten history: read it all again
        self.refresh_state(True)
        self.notify("Refreshed")

    def action_copy(self) -> None:
        if self.view == "graph":
            row = self._commit_row()
            if row is not None:
                self.app.copy_to_clipboard(row.commit.sha)
                self.notify(f"Copied {row.commit.sha}", markup=False)
            return
        branch = self._selected()
        if branch is not None:
            self.app.copy_to_clipboard(branch.name)
            self.notify(f"Copied {branch.name}", markup=False)

    def action_fetch(self) -> None:
        self._start("fetching", self.repo.fetch, fresh=True)

    def _own_branch(self, verb: str) -> Branch | None:
        """The branch pull and push act on: the highlighted one, or in the graph the one you are on."""
        if self.view != "graph":
            return self._selected(local_only=verb)
        if self.state is None:
            return None
        current = next((b for b in self.state.local if b.is_current), None)
        if current is None:
            self.notify(f"{verb} needs a branch · you are on no branch right now", severity="warning")
        return current

    def action_pull(self) -> None:
        branch = self._own_branch("Pull")
        if branch is None:
            return
        if not branch.upstream or branch.upstream_gone:
            self.notify(f"{branch.name} has no upstream to pull from", severity="warning")
            return
        if branch.is_current:
            if self._start(f"pulling {branch.name}", self.repo.pull) and self.view == "graph":
                self._pending_commit = _FOLLOW_HEAD  # follow the branch to the commits that arrive
        elif branch.worktree:
            self.notify_error(f"{branch.name} is checked out in another worktree")
        else:
            repo = self.repo
            self._start(f"updating {branch.name}", lambda: repo.fast_forward(branch))

    def action_push(self) -> None:
        branch = self._own_branch("Push")
        if branch is None or self.state is None:
            return
        remotes = self.state.remotes
        if not remotes:
            self.notify_error("This repository has no remote to push to")
            return
        remote = "origin" if "origin" in remotes else remotes[0]
        repo = self.repo
        self._start(f"pushing {branch.name}", lambda: repo.push(branch, remote))

    def _other(self, purpose: str) -> tuple[str, str] | None:
        """(ref, label) of the highlighted branch or commit, for merge and rebase."""
        if self.view == "graph":
            row = self._commit_row()
            if row is None or self.state is None:
                return None
            if row.commit.head:
                self.notify(f"Pick a different commit to {purpose}", severity="warning")
                return None
            here = sorted(self._branches_at(row), key=lambda b: b.is_remote)
            if here:
                return here[0].name, here[0].name
            return row.commit.sha, row.commit.short
        branch = self._selected()
        if branch is None or self.state is None:
            return None
        if branch.is_current:
            self.notify(f"Pick a different branch to {purpose}", severity="warning")
            return None
        return branch.name, branch.name

    def _confirm_integrate(self, label: str, run: Callable[[], str], title: str, line: Text) -> None:
        def answered(ok: bool | None) -> None:
            if ok:
                if self.view == "graph":
                    self._pending_commit = _FOLLOW_HEAD  # follow your branch to its new tip
                if not self._start(label, run):
                    self._pending_commit = None

        self.app.push_screen(ConfirmScreen(title, line, confirm=title.split()[0]), answered)

    def action_merge(self) -> None:
        other = self._other("merge in")
        if other is None:
            return
        ref, label = other
        repo = self.repo

        def run() -> str:
            repo.merge(ref)
            return f"Merged {label}"

        strong = Style(color=p.TEXT, bold=True)
        line = Text.assemble(
            ("Merge ", p.MUTED), (label, strong), (" into ", p.MUTED), (self._head_label(), strong)
        )
        self._confirm_integrate(f"merging {label}", run, "Merge branch", line)

    def action_rebase(self) -> None:
        other = self._other("rebase onto")
        if other is None:
            return
        ref, label = other
        repo = self.repo

        def run() -> str:
            repo.rebase(ref)
            return f"Rebased onto {label}"

        strong = Style(color=p.TEXT, bold=True)
        line = Text.assemble(
            ("Rebase ", p.MUTED), (self._head_label(), strong), (" onto ", p.MUTED), (label, strong),
            ("\nThis rewrites the commits on your current branch.", p.YELLOW),
        )
        self._confirm_integrate(f"rebasing onto {label}", run, "Rebase branch", line)

    def action_cherry_pick(self) -> None:
        if self.view != "graph":
            self.notify("Cherry-pick works on commits · 4 opens the Graph tab", severity="warning")
            return
        row = self._commit_row()
        if row is None or self.state is None:
            return
        commit, repo = row.commit, self.repo
        if row.on_head:
            self.notify("That commit is already part of your current code")
            return
        if row.merge:
            self.notify("That is a merge commit · m merges it instead", severity="warning")
            return
        strong = Style(color=p.TEXT, bold=True)
        line = Text.assemble(
            ("Copy ", p.MUTED), (commit.short, p.BLUE), (f"  {commit.subject}", p.TEXT),
            ("\nonto ", p.MUTED), (self._head_label(), strong), (" as a new commit", p.MUTED),
        )
        self._confirm_integrate(
            f"cherry-picking {commit.short}", lambda: repo.cherry_pick(commit.sha), "Cherry-pick commit", line
        )

    def action_abort(self) -> None:
        if self.state is None:
            return
        operation = self.state.operation
        if operation not in ("merge", "rebase", "cherry-pick", "revert"):
            self.notify("Nothing in progress to abort")
            return
        repo = self.repo

        def answered(ok: bool | None) -> None:
            if ok:
                self._start(f"aborting {operation}", lambda: repo.abort(operation))

        body = Text(f"Abort the {operation} in progress and go back to where you started?", style=p.TEXT)
        self.app.push_screen(
            ConfirmScreen(f"Abort {operation}", body, confirm="Abort", danger=True), answered
        )


class MogitApp(App[None]):
    TITLE = "mogit"
    ENABLE_COMMAND_PALETTE = False
    CSS = MAIN_CSS

    def __init__(self, repo: Repo, *, theme: str | None = None, art_mode: str | None = None) -> None:
        """``theme`` and ``art_mode`` override the saved settings for this run only."""
        settings = config.load()
        if theme not in p.PALETTES:
            theme = settings.get("theme")
        p.apply(theme if theme in p.PALETTES else p.DEFAULT)  # before anything is drawn
        super().__init__()
        self.repo = repo
        saved = settings.get("art", "tile")
        if isinstance(saved, bool):  # written by an earlier version
            saved = "tile" if saved else "off"
        self._art_mode = art_mode if art_mode in ART_MODES else saved if saved in ART_MODES else "tile"
        self._shape = str(settings.get("shape", art.DEFAULT_SHAPE))
        self._scope = str(settings.get("graph", "all"))
        self._three = settings.get("graph_view") == "3d"

    def get_theme_variable_defaults(self) -> dict[str, str]:
        return dict(p.VARIABLE_DEFAULTS)

    def get_default_screen(self) -> Screen:
        return MainScreen(
            self.repo, art_mode=self._art_mode, shape=self._shape, scope=self._scope, three=self._three
        )

    def on_mount(self) -> None:
        for theme in p.THEMES:
            self.register_theme(theme)
        self.theme = p.theme_name(p.current)

    def set_palette(self, name: str) -> None:
        """Switch theme now: Textual's colours, then everything mogit draws by hand."""
        p.apply(name)
        self.theme = p.theme_name(p.current)
        for screen in self.screen_stack:
            repaint = getattr(screen, "repaint", None)
            if repaint is not None:
                repaint()

    def on_app_focus(self) -> None:
        for screen in self.screen_stack:
            if isinstance(screen, MainScreen):
                screen._update_art()
        screen = self.screen
        if isinstance(screen, MainScreen):
            screen.refresh_if_idle()

    def on_app_blur(self) -> None:
        for screen in self.screen_stack:
            if isinstance(screen, MainScreen):
                screen._update_art()  # stop animating while the terminal is in the background

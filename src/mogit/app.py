"""The main screen and application."""

from __future__ import annotations

import os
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
from .amend import AmendPlan, AmendScreen
from .art import ArtTile
from .blame import BlameScreen, PickerScreen
from .conflicts import ConflictScreen
from .diffview import DiffScreen
from .git import GRAPH_LIMIT, GRAPH_SCOPES, Branch, CommitDetail, Detail, GitError, GraphCommit, Repo, RepoState
from .graph import GraphRow, RefLabel
from .insights import StatsScreen
from .orbit import OrbitView
from .changes import ChangesPage, CommitPlan, CommitScreen, change_counts
from .pages import Page, ReflogPage, StashPage, TagPage, TagScreen, WorktreePage
from .rebase import RebaseScreen
from .render import commit_view, detail_view, empty_detail, fuzzy, ref_pill, topbar
from .runview import RunPanel
from .screens import ChoiceScreen, ConfirmScreen, HelpScreen, PromptScreen, ThemeScreen
from .search import SearchScreen
from .services import ServiceHub
from .widgets import BranchList, CursorList, FilterInput, GraphList

_FOLLOW_HEAD = "\0head"
_NARROW = 96  # below this width the side column is hidden
_SHORT = 24  # below this height the art tile is hidden
VIEWS = ("changes", "local", "remote", "cleanup", "graph", "stash", "tags", "worktrees", "reflog", "run")
BRANCH_VIEWS = ("local", "remote", "cleanup")
PAGES = ("changes", "stash", "tags", "worktrees", "reflog")
_VIEW_LABELS = {
    "changes": "Changes", "local": "Local", "remote": "Remote", "cleanup": "Cleanup", "graph": "Graph", "stash": "Stash",
    "tags": "Tags", "worktrees": "Worktrees", "reflog": "Reflog", "run": "Run",
}
_VIEW_TITLES = {
    "changes": "Changes to commit", "local": "Local branches", "remote": "Remote branches", "cleanup": "Clean up", "graph": "Commit graph",
    "stash": "Stashed changes", "tags": "Tags", "worktrees": "Worktrees", "reflog": "Where HEAD has been",
    "run": "Run and watch",
}
AUTO_FETCH = (0, 5, 15, 30)  # minutes; W cycles through them
_SCOPE_LABELS = {"all": "all branches", "local": "local branches", "current": "current branch only"}
_JUST_COMMIT = "\0commit"  # the "no branch, just this commit" row of the go-to chooser
ART_MODES = ("tile", "big", "off")  # v cycles through these


def _repo_key(root) -> str:
    return os.path.normcase(os.path.normpath(str(root)))


def _repo_setting(name: str, root, default):
    saved = config.load().get(name, {})
    if isinstance(saved, dict):
        return saved.get(_repo_key(root), default)
    return default


def _save_repo_setting(name: str, root, value) -> None:
    saved = config.load().get(name, {})
    if not isinstance(saved, dict):
        saved = {}
    saved[_repo_key(root)] = value
    config.save(**{name: saved})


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
#tabs {
    height: 1;
    margin: 1 1 0 1;
}
#body {
    height: 1fr;
    padding: 0 1 0 1;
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
#commits, #orbit, #changes-page, #stash-page, #tags-page, #worktrees-page, #reflog-page, #run, MainScreen.-page #branches {
    display: none;
}
MainScreen.-v-changes #changes-page, MainScreen.-v-stash #stash-page, MainScreen.-v-tags #tags-page, MainScreen.-v-worktrees #worktrees-page,
MainScreen.-v-reflog #reflog-page, MainScreen.-v-run #run {
    display: block;
}
MainScreen.-v-run #side, MainScreen.-v-changes #art {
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
MainScreen.-art-big.-v-changes #right {
    display: block;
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
        Binding("0", "view('changes')", show=False),
        Binding("1", "view('local')", show=False),
        Binding("2", "view('remote')", show=False),
        Binding("3", "view('cleanup')", show=False),
        Binding("4", "view('graph')", show=False),
        Binding("5", "view('stash')", show=False),
        Binding("6", "view('tags')", show=False),
        Binding("7", "view('worktrees')", show=False),
        Binding("8", "view('reflog')", show=False),
        Binding("9", "view('run')", show=False),
        Binding("o", "diff", show=False),
        Binding("O", "diff_worktree", show=False),
        Binding("B", "blame", show=False),
        Binding("F", "find", show=False),
        Binding("e", "amend", show=False),
        Binding("E", "history", show=False),
        Binding("C", "conflicts", show=False),
        Binding("asterisk", "pin", show=False),
        Binding("I", "insights", show=False),
        Binding("S", "quick_stash", show=False),
        Binding("W", "auto_fetch", show=False),
        Binding("T", "tag", show=False),
        Binding("c", "commit_or_pick", show=False),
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
        start_view: str = "local",
        auto_fetch: int = 0,
    ) -> None:
        super().__init__()
        self.repo = repo
        self._start_view = start_view if start_view in VIEWS else "local"
        self.auto_fetch = auto_fetch if auto_fetch in AUTO_FETCH else 0
        self._last_fetch = time.time()
        self._fetching = False
        self.pins: set[str] = set(_repo_setting("pins", repo.root, []))
        self._prev_conflicts: int | None = None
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
        yield Static(id="tabs")
        with Horizontal(id="body"):
            with Vertical(id="left"):
                with Horizontal(id="filterbar"):
                    yield Label("/")
                    yield FilterInput(placeholder="type to filter", id="filter", compact=True)
                yield BranchList(id="branches")
                yield GraphList(id="commits")
                yield OrbitView(id="orbit")
                yield ChangesPage(id="changes-page")
                yield StashPage(id="stash-page")
                yield TagPage(id="tags-page")
                yield WorktreePage(id="worktrees-page")
                yield ReflogPage(id="reflog-page")
                yield RunPanel(id="run")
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
        self.query_one("#tabs", Static).auto_links = False
        self.query_one("#topbar", Static).auto_links = False
        self.pages: dict[str, Page] = {
            "changes": self.query_one(ChangesPage),
            "stash": self.query_one(StashPage),
            "tags": self.query_one(TagPage),
            "worktrees": self.query_one(WorktreePage),
            "reflog": self.query_one(ReflogPage),
        }
        self.blist.pins = self.pins
        self.run_panel = self.query_one(RunPanel)
        self.run_panel.attach(self.app.services.group(self.repo.root))  # type: ignore[attr-defined]
        self._view_classes()
        self.blist.focus()
        self._update_chrome()
        self._update_art()
        self.set_interval(0.1, self._tick)
        self.set_interval(1.0, self._slow_tick)
        self.refresh_state(True)
        if self._start_view != "local":
            self.action_view(self._start_view)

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
            or self.view in ("run", "changes")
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
        for page in self.pages.values():
            page.refresh()
        self.run_panel.services.refresh()
        self.run_panel.log_view._texts.clear()
        self.run_panel.log_view.refresh()
        if self.view == "graph":
            self._show_commit(self.glist.current)
        elif self.view in PAGES:
            self.set_detail(self.page.detail(self.page.current))
        else:
            self._show_detail(self.blist.current)

    @property
    def page(self) -> Page:
        return self.pages[self.view]

    @property
    def lst(self) -> CursorList:
        """The list on screen: commits in the Graph tab, a page's rows, or branches."""
        if self.view == "graph":
            return self.glist
        if self.view in PAGES:
            return self.pages[self.view]
        if self.view == "run":
            return self.run_panel.services
        return self.blist

    def focus_list(self) -> None:
        if self.view == "graph" and self.three:
            self.orbit.focus()
        else:
            self.lst.focus()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "mark" and self.view not in BRANCH_VIEWS:
            return False  # nothing to mark here: keep it out of the footer
        if action in ("switch", "new", "delete", "rename", "previous", "undo") and self.view in (*PAGES, "run"):
            return False  # the tab's own keys take over; these act on branches
        return True

    def _tick(self) -> None:
        if self.busy:
            self._frame += 1
            self._update_topbar()

    def _slow_tick(self) -> None:
        self._update_topbar()  # uptimes and "fetched 2m ago" age
        if (
            self.auto_fetch
            and not self.busy
            and not self._fetching
            and self.state is not None
            and self.state.remotes
            and time.time() - self._last_fetch >= self.auto_fetch * 60
        ):
            self._background_fetch()
        if (
            self.view == "changes"
            and not self.busy
            and self.app.screen is self
            and self.app.app_focus
            and time.monotonic() - self._last_refresh >= 2
        ):
            self.pages["changes"].poll()  # edits made in your editor show up by themselves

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
        first = self.state is None
        self.state = state
        self._last_refresh = time.monotonic()
        keep = None
        if self._pending_focus == _FOLLOW_HEAD:
            keep = state.head
        elif self._pending_focus:
            keep = self._pending_focus
        self._pending_focus = None
        self._rebuild(keep)
        if self.view in PAGES:
            self.page.reload()
        if self.view != "changes":
            self.pages["changes"].reload()  # its count shows on the tab
        self._update_topbar()
        self._update_chrome()
        conflicts_before, self._prev_conflicts = self._prev_conflicts, state.conflicts
        if state.conflicts and not conflicts_before:
            if first:
                self.notify(f"{_plural(state.conflicts, 'file')} with conflicts · C resolves them", severity="warning")
            elif self.app.screen is self:
                self.notify("There are conflicts · opening the resolver", severity="warning")
                self.action_conflicts()

    def _rebuild(self, keep: str | None = None) -> None:
        state = self.state
        if state is None:
            return
        if self.view == "graph":
            self._show_graph()
            self._ensure_graph()
            return
        if self.view in PAGES:
            self.page.apply_filter(self.filter_text)
            self._update_chrome()
            return
        if self.view == "run":
            self.run_panel.set_filter(self.filter_text)
            self._update_chrome()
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
            rows.sort(key=lambda b: b.name not in self.pins)  # stable: pinned next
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

    def _tab_counts(self) -> dict[str, str]:
        state = self.state
        counts = {view: "" for view in VIEWS}
        if state is not None:
            counts.update(
                local=str(len(state.local)),
                remote=str(len(state.remote)),
                cleanup=str(len(state.cleanup)),
                stash=str(state.stashes) if state.stashes else "",
            )
        changes = self.pages["changes"]
        if changes.loaded:
            files = change_counts(changes.all_rows)[2]
            counts["changes"] = str(files) if files else ""
        for view in ("tags", "worktrees"):
            page = self.pages[view]
            if page.loaded and (view == "tags" or len(page.all_rows) > 1):
                counts[view] = str(len(page.all_rows))
        group = self.run_panel.group
        if group is not None and group.services:
            counts["run"] = f"{len(group.running)}/{len(group.services)}"
        return counts

    def _paint_tabs(self) -> None:
        counts = self._tab_counts()
        group = self.run_panel.group
        crashed = group is not None and any(s.status == "crashed" for s in group.services)
        text = Text(no_wrap=True, overflow="ellipsis")
        compact = self.size.width < 120
        for number, view in enumerate(VIEWS):  # Changes is 0, Local 1, …
            click = {"@click": f"screen.view('{view}')"}
            label = _VIEW_LABELS[view]
            count = counts[view]
            active = view == self.view
            if active:
                text.append(f" {number} {label}", style=Style(color=p.BG, bgcolor=p.BLUE, bold=True, meta=click))
                if count:
                    text.append(f" {count}", style=Style(color=p.BG, bgcolor=p.BLUE, meta=click))
                text.append(" ", style=Style(bgcolor=p.BLUE, meta=click))
            else:
                text.append(" " if compact else f" {number} ", style=Style(color=p.FAINT, meta=click))
                text.append(label, style=Style(color=p.MUTED, meta=click))
                if count:
                    alert = view == "run" and crashed
                    text.append(f" {count}", style=Style(color=p.RED if alert else p.FAINT, meta=click))
                text.append(" ", style=Style(meta=click))
            text.append(" ")
        self.query_one("#tabs", Static).update(text)

    def _update_chrome(self) -> None:
        left = self.query_one("#left")
        state = self.state
        self._paint_tabs()
        left.border_title = _VIEW_TITLES[self.view]
        if self.view in PAGES:
            page = self.page
            notes = [f"{len(page.rows)} shown"] if self.filter_text else []
            notes.append({
                "changes": "space stages · c commits · d discards",
                "stash": "enter applies · p pops · o diff",
                "tags": "◆ annotated · ◇ lightweight",
                "worktrees": "enter opens one in mogit",
                "reflog": "u undoes to a point · ! lost commits",
            }[self.view])
            left.border_subtitle = " · ".join(notes)
            return
        if self.view == "run":
            left.border_subtitle = "enter start/stop · n add · w problems only · / filter the log"
            return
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
        extra = Text(no_wrap=True)
        group = getattr(self, "run_panel", None) and self.run_panel.group
        if group:
            crashed = [s.name for s in group.services if s.status == "crashed"]
            running = group.running
            click = {"@click": "screen.view('run')"}
            if crashed:
                extra.append(f"✕ {crashed[0]} crashed", style=Style(color=p.RED, bold=True, meta=click))
                extra.append("  ")
            if running:
                errors = sum(s.errors for s in running)
                extra.append(f"▶ {len(running)} running", style=Style(color=p.GREEN, meta=click))
                if errors:
                    extra.append(f" ✕{errors}", style=Style(color=p.RED, meta=click))
                extra.append("  ")
        if self.auto_fetch:
            ago = int(time.time() - self._last_fetch)
            when = "now" if ago < 60 else f"{ago // 60}m ago"
            extra.append(f"⟳ {self.auto_fetch}m", style=p.CYAN)
            extra.append(f" · fetched {when}  " if not self._fetching else " · fetching…  ", style=p.FAINT)
        self.query_one("#topbar", Static).update(
            topbar(self.state, self.repo.name, self.busy, self._frame, self.size.width < _NARROW, extra)
        )

    def services_changed(self) -> None:
        self._update_topbar()
        self._paint_tabs()

    def page_loaded(self, page: Page) -> None:
        self._update_chrome()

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
        if self.view in BRANCH_VIEWS:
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
        body.update(detail_view(branch, self.state, cached, cleanup=self.view == "cleanup", pinned=branch.name in self.pins))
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
        if self.view in BRANCH_VIEWS and branch is not None and self.state is not None and self._detail_key(branch) == key:
            self.query_one("#detail", Static).update(
                detail_view(branch, self.state, detail, cleanup=self.view == "cleanup", pinned=branch.name in self.pins)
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
            elif self._start(label, run, on_error=on_error) and self.view in ("remote", "cleanup"):
                self.action_view("local")  # the branch you land on is listed there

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
            if self.view != "local":
                self.action_view("local")
        else:
            self._undo.append(batch)

    def action_mark(self) -> None:
        if self.view not in BRANCH_VIEWS:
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
        if self.view not in ("local", "cleanup"):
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
        self._view_classes()
        self.query_one("#right").border_title = "Commit" if view == "graph" else "Details"
        self.blist.set_marks(set())
        if view in BRANCH_VIEWS:
            self.blist.cursor = 0
        if not isinstance(self.focused, Input):  # typing in the filter box carries on
            self.focus_list()
        self.run_panel.visible_now = view == "run"
        if view == "run":
            self.run_panel._source = "unset"
            self.run_panel.source_changed()
        self.refresh_bindings()
        self._update_art()
        self._rebuild(keep="")
        if view in PAGES:
            page = self.page
            self.set_detail(page.detail(page.current) if page.loaded else empty_detail("Loading…"))
            page.reload()

    def _view_classes(self) -> None:
        for name in VIEWS:
            self.set_class(name == self.view, f"-v-{name}")
        self.set_class(self.view == "graph", "-graph")
        self.set_class(self.view not in BRANCH_VIEWS, "-page")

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
        self._start("fetching", self.repo.fetch, fresh=True, after=lambda: setattr(self, "_last_fetch", time.time()))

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

    def action_commit_or_pick(self) -> None:
        if self.view == "graph":
            self.action_cherry_pick()
        else:
            self.action_commit()

    def action_commit(self) -> None:
        state = self.state
        if state is None:
            return
        if state.conflicts:
            self.notify("Resolve the conflicts first · C opens the resolver", severity="warning")
            return
        if not (state.staged or state.unstaged or state.untracked) and not state.operation:
            self.notify("Nothing to commit · the working tree is clean", severity="warning")
            return
        page, repo = self.pages["changes"], self.repo

        def keep_draft(draft: tuple[str, str]) -> None:
            page.draft = draft

        def answered(plan: CommitPlan | None) -> None:
            if plan is None:
                return

            summary, _, body = plan.message.partition("\n\n")
            page.draft = (summary, body)  # kept if the commit fails, say a hook refuses it

            def done() -> None:
                page.draft = ("", "")

            self.run_git("committing", lambda: repo.commit(plan.message, stage_all=plan.stage_all), after=done)

        branch = "" if state.detached else state.head
        self.app.push_screen(CommitScreen(repo, branch, page.draft, keep_draft), answered)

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

    # ------------------------------------------------------- page helpers

    def set_detail(self, renderable: RenderableType) -> None:
        if self._detail_timer is not None:
            self._detail_timer.stop()
            self._detail_timer = None
        self.query_one("#detail", Static).update(renderable)
        self.query_one("#right").scroll_home(animate=False)

    def run_git(self, label: str, fn: Callable[[], str], after: Callable[[], None] | None = None) -> bool:
        return self._start(label, fn, after=after)

    def page_action(self, name: str) -> None:
        """A button in a page's detail tile was clicked."""
        if self.view in PAGES:
            getattr(self.page, f"action_{name}")()

    def goto_rev(self, sha: str, label: str) -> None:
        """Move the working tree to a commit (detached), from a tag or the reflog."""
        repo, back = self.repo, self.state.head if self.state else ""

        def run() -> str:
            message = repo.checkout_commit(sha)
            return f"{message} ({label})\nYou are on no branch now · - goes back{f' to {back}' if back else ''}"

        self._checkout(_FOLLOW_HEAD, f"going to {label}", run, commit=sha)

    def reveal_commit(self, sha: str) -> None:
        """Show a commit in the Graph tab, widening what the graph shows if it has to."""
        if self.view != "graph":
            self.action_view("graph")
        if self.filter_text:
            self.action_escape()
        if self.glist.jump_to(sha):
            return
        if self._graph_sig is None or self._graph_wanted is not None:
            self._pending_commit = sha  # still loading: land there when it arrives
            return
        if self.scope != "all":
            self.scope = "all"
            config.save(graph=self.scope)
            self._pending_commit = sha
            self._ensure_graph()
            self._update_chrome()
            self.notify("Showing all branches to find that commit")
            return
        self.notify("That commit is older than the graph goes · here is its diff")
        self.open_commit_diff(sha, "")

    def open_diff(self, title: Text | str, loader: Callable, *, rev: str | None, chip: str = "DIFF") -> None:
        self.app.push_screen(DiffScreen(self.repo, title, loader, rev=rev, chip=chip))

    def open_commit_diff(self, sha: str, subject: str) -> None:
        repo = self.repo
        known = self._known.get(sha)
        parents = known.parents if known is not None else None
        title = Text.assemble((sha[:7], p.BLUE), ("  ", ""), (subject or (known.subject if known else ""), Style(color=p.TEXT, bold=True)))
        loader = lambda: repo.diff_commit(sha, parents if parents is not None else repo.diff_parents(sha))
        self.open_diff(title, loader, rev=sha)

    def open_repo(self, path: str) -> None:
        self.app.open_repo(path)  # type: ignore[attr-defined]

    # ------------------------------------------------------- tool actions

    def action_diff(self) -> None:
        if self.state is None:
            return
        if self.view in PAGES:
            action = getattr(self.page, "action_diff", None)
            if action is not None:
                action()
            return
        if self.view == "graph":
            row = self._commit_row()
            if row is not None:
                self.open_commit_diff(row.commit.sha, row.commit.subject)
            return
        branch = self._selected()
        if branch is None:
            return
        if branch.is_current:
            self.action_diff_worktree()
            return
        repo, ref = self.repo, branch.name
        title = Text.assemble(
            ("What merging ", p.MUTED), (ref, Style(color=p.TEXT, bold=True)),
            (" into ", p.MUTED), (self._head_label(), Style(color=p.TEXT, bold=True)), (" would bring", p.MUTED),
        )
        self.open_diff(title, lambda: repo.diff_merge_preview(ref), rev=ref)

    def action_diff_worktree(self) -> None:
        repo = self.repo
        title = Text("Your uncommitted changes", style=Style(color=p.TEXT, bold=True))
        if self.state is not None and self.state.untracked:
            title.append(f"  (+{_plural(self.state.untracked, 'new file')} not shown until added)", style=p.FAINT)
        self.open_diff(title, repo.diff_worktree, rev="", chip="CHANGES")

    def action_blame(self) -> None:
        if self.state is None:
            return
        rev, label = "", "your files"
        if self.view == "graph" and self.glist.current is not None:
            commit = self.glist.current.commit
            rev, label = commit.sha, commit.short
        try:
            files = self.repo.files(rev)
        except GitError as error:
            self.notify_error(str(error))
            return
        if rev:
            detail = self._commit_cache.get(rev)
            if detail is not None:  # the files this commit changed come first
                changed = [f.path for f in detail.files if f.status != "D"]
                files = changed + [f for f in files if f not in set(changed)]
        repo = self.repo

        def picked(path: str | None) -> None:
            if path:
                self.app.push_screen(BlameScreen(repo, path, rev))

        self.app.push_screen(PickerScreen(f"Blame a file · {label}", files, placeholder="type part of a file name"), picked)

    def action_find(self) -> None:
        def found(sha: str | None) -> None:
            if sha:
                self.reveal_commit(sha)

        self.app.push_screen(SearchScreen(self.repo), found)

    def action_amend(self) -> None:
        state = self.state
        if state is None:
            return
        if not state.head_sha:
            self.notify("There is no commit to amend yet", severity="warning")
            return
        if state.operation:
            self.notify(f"Finish the {state.operation} first", severity="warning")
            return
        repo = self.repo

        def answered(plan: AmendPlan | None) -> None:
            if plan is not None:
                if self.view == "graph":
                    self._pending_commit = _FOLLOW_HEAD
                self._start(
                    "amending",
                    lambda: repo.amend(plan.message, add=plan.add, unstage=plan.unstage, drop=plan.drop),
                )

        self.app.push_screen(AmendScreen(repo), answered)

    def action_history(self) -> None:
        state = self.state
        if state is None:
            return
        if state.operation:
            self.notify(f"Finish the {state.operation} first", severity="warning")
            return
        repo = self.repo
        base, label = "", ""
        if self.view == "graph" and self.glist.current is not None:
            commit = self.glist.current.commit
            if commit.head:
                self.notify("Pick an older commit · E edits the commits after it", severity="warning")
                return
            if not repo.is_ancestor(commit.sha):
                self.notify("That commit is not in your branch's history", severity="warning")
                return
            base, label = commit.sha, commit.short
        else:
            current = state.find(state.head) if state.head else None
            if current is not None and current.upstream and not current.upstream_gone and current.ahead:
                base, label = repo.merge_base("HEAD", current.upstream), current.upstream
            elif current is not None and state.base_ref and current.base_ahead and not current.is_base:
                base, label = repo.merge_base("HEAD", state.base_ref), state.base
            else:
                count = int(repo.git("rev-list", "--count", "HEAD", check=False).strip() or 0)
                if count > 10:
                    base = repo.git("rev-parse", "HEAD~10", check=False).strip()
                    label = "the last 10 commits"
                else:
                    label = "the first commit"
        try:
            commits = repo.rebase_range(base)
        except GitError as error:
            self.notify_error(str(error))
            return
        if not commits:
            self.notify("No commits to edit after that point", severity="warning")
            return
        if len(commits) > 300:
            self.notify("That is more than 300 commits · pick a later commit in the graph and press E", severity="warning")
            return
        if any(len(c.parents) > 1 for c in commits):
            self.notify("There are merge commits in that range · pick a commit after the last merge in the graph", severity="warning")
            return
        pushed = [
            name for name in repo.git("branch", "-r", "--contains", commits[0].sha, "--format=%(refname:short)", check=False).split()
            if not name.endswith("/HEAD")
        ]

        def answered(plan: list | None) -> None:
            if plan:
                if self.view == "graph":
                    self._pending_commit = _FOLLOW_HEAD
                self._start("rewriting history", lambda: repo.interactive_rebase(base, plan))

        screen = RebaseScreen(repo, commits, base_label=label or base[:7], branch=state.head or "HEAD", pushed=pushed)
        self.app.push_screen(screen, answered)

    def action_conflicts(self) -> None:
        state = self.state
        if state is None:
            return
        operation = state.operation if state.operation in ("merge", "rebase", "cherry-pick", "revert") else ""
        if not state.conflicts and not operation:
            self.notify("No conflicts · nothing to resolve")
            return
        repo = self.repo

        def answered(result: str | None) -> None:
            self._prev_conflicts = 0  # a new round of conflicts opens the resolver again
            if result == "continue" and operation:
                self._start(f"continuing the {operation}", lambda: repo.continue_operation(operation))
            elif result == "abort":
                self.action_abort()
            else:
                self.refresh_state(False)

        self.app.push_screen(ConflictScreen(repo, operation, state.head), answered)

    def action_pin(self) -> None:
        if self.view not in BRANCH_VIEWS:
            self.notify("Pinning works on branches · 1 opens Local", severity="warning")
            return
        branch = self._selected(local_only="Pinning")
        if branch is None:
            return
        self.pins ^= {branch.name}
        _save_repo_setting("pins", self.repo.root, sorted(self.pins))
        self.notify(f"Pinned {branch.name} to the top" if branch.name in self.pins else f"Unpinned {branch.name}", markup=False)
        self._rebuild(keep=branch.name)
        self._show_detail(self.blist.current)

    def action_insights(self) -> None:
        if self.state is None:
            return

        def answered(name: str | None) -> None:
            if name:
                self.action_view("local")
                self._rebuild(keep=name)

        self.app.push_screen(StatsScreen(self.state, self.pins), answered)

    def action_quick_stash(self) -> None:
        state = self.state
        if state is None:
            return
        if not (state.dirty or state.untracked):
            self.notify("No uncommitted changes to stash")
            return
        repo = self.repo

        def answered(message: str | None) -> None:
            if message is not None:
                self._start("stashing", lambda: repo.stash_push(message))

        body = Text.assemble(
            ("Put your uncommitted changes (new files too) aside, leaving your files clean.\n", p.MUTED),
            ("They wait in the Stash tab (5) until you apply them.", p.FAINT),
        )
        self.app.push_screen(PromptScreen("Stash changes", body, placeholder="what were you doing? (optional)", confirm="Stash"), answered)

    def action_auto_fetch(self) -> None:
        self.auto_fetch = AUTO_FETCH[(AUTO_FETCH.index(self.auto_fetch) + 1) % len(AUTO_FETCH)]
        config.save(auto_fetch=self.auto_fetch)
        if self.auto_fetch:
            self._last_fetch = time.time()
            self.notify(f"Fetching in the background every {self.auto_fetch} minutes · W changes it")
        else:
            self.notify("Background fetching is off")
        self._update_topbar()

    @work(thread=True, exclusive=True, group="autofetch")
    def _background_fetch(self) -> None:
        self._fetching = True
        state = self.state
        before = {b.name: b.sha for b in state.remote} if state else {}
        try:
            self.repo.git("fetch", "--all", "--prune", "--quiet", network=True)
            after_state = self.repo.snapshot(fresh=True)
        except GitError:
            self._fetching = False
            self._last_fetch = time.time()
            return
        news: list[str] = []
        for branch in after_state.remote:
            old = before.get(branch.name)
            if old is None:
                news.append(f"new branch {branch.name}")
            elif old != branch.sha:
                count = self.repo.git("rev-list", "--count", f"{old}..{branch.sha}", check=False).strip()
                news.append(f"{branch.name}: {count or 'new'} new commit{'' if count == '1' else 's'}")
        gone = [name for name in before if after_state.find(name) is None]
        news += [f"{name} was deleted" for name in gone[:2]]
        current = after_state.find(after_state.head) if after_state.head else None
        self._call(self._fetched, after_state, news, current.behind if current else 0, current.name if current else "")

    def _fetched(self, state: RepoState, news: list[str], behind: int, branch: str) -> None:
        self._fetching = False
        self._last_fetch = time.time()
        if not self.busy:
            self._apply_state(state)
        if news:
            lines = news[:4] + ([f"… and {len(news) - 4} more"] if len(news) > 4 else [])
            if behind:
                lines.append(f"Your branch {branch} is {behind} behind · p pulls")
            self.notify("\n".join(lines), title="Remote changes", timeout=12, markup=False)
        self._update_topbar()

    def action_tag(self) -> None:
        state = self.state
        if state is None or not state.head_sha:
            return
        if self.view == "graph" and self.glist.current is not None:
            commit = self.glist.current.commit
            target, shown = commit.sha, Text.assemble((commit.short, p.BLUE), (f"  {commit.subject}", p.TEXT))
        elif self.view in BRANCH_VIEWS and self.blist.current is not None:
            branch = self.blist.current
            target, shown = branch.ref, Text.assemble((branch.name, Style(color=p.TEXT, bold=True)), (f"  {branch.sha}  {branch.subject}", p.MUTED))
        else:
            target, shown = "HEAD", Text.assemble(("where you are  ", p.MUTED), (state.head_sha, p.BLUE))
        repo = self.repo

        def validate(name: str) -> str | None:
            if not name:
                return "Enter a tag name"
            if not repo.valid_tag_name(name):
                return "That is not a valid tag name"
            if repo.git("rev-parse", "--verify", "--quiet", f"refs/tags/{name}", check=False).strip():
                return "A tag with that name already exists"
            return None

        def answered(result: tuple[str, str | None] | None) -> None:
            if result is not None:
                name, message = result
                self._start(f"tagging {name}", lambda: repo.tag_create(name, target, message), after=self.pages["tags"].reload)

        self.app.push_screen(TagScreen(Text.assemble(("Tag ", p.MUTED), shown), validate), answered)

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
        fetch = settings.get("auto_fetch", 0)
        self._auto_fetch = fetch if fetch in AUTO_FETCH else 0
        self.services = ServiceHub()
        self.start_root = repo.root

    def get_theme_variable_defaults(self) -> dict[str, str]:
        return dict(p.VARIABLE_DEFAULTS)

    def get_default_screen(self) -> Screen:
        return MainScreen(
            self.repo,
            art_mode=self._art_mode,
            shape=self._shape,
            scope=self._scope,
            three=self._three,
            auto_fetch=self._auto_fetch,
        )

    def _main(self) -> MainScreen | None:
        return next((s for s in self.screen_stack if isinstance(s, MainScreen)), None)

    def reveal_commit(self, sha: str) -> None:
        """Close the tools on top and show a commit in the Graph tab."""
        while not isinstance(self.screen, MainScreen) and len(self.screen_stack) > 1:
            self.pop_screen()
        main = self._main()
        if main is not None:
            main.reveal_commit(sha)

    def open_repo(self, path: str) -> None:
        """Switch mogit to another worktree (or repository)."""
        try:
            repo = Repo.open(path)
        except GitError as error:
            self.notify(str(error), severity="error", markup=False)
            return
        old = self._main()
        if old is None:
            return
        self.repo = repo
        mode = _repo_key(repo.root)  # one mode per folder: coming back finds the screen as you left it
        if mode == _repo_key(self.start_root):
            mode = "_default"
        if mode not in self._modes and mode != "_default":
            settings = dict(
                art_mode=old.art_mode,
                shape=old.tile.shape_name,
                scope=old.scope,
                three=old.three,
                start_view="worktrees",
                auto_fetch=old.auto_fetch,
            )
            self.add_mode(mode, lambda: MainScreen(repo, **settings))
        self.switch_mode(mode)
        main = self._main()
        if main is not None and main.state is not None:
            main.refresh_state(True)
        self.notify(f"Now in {repo.root}", markup=False)

    def action_quit(self) -> None:
        running = self.services.running
        if not running:
            self.exit()
            return
        names = ", ".join(s.name for s in running[:4])
        body = Text.assemble(
            (f"{_plural(len(running), 'service')} still running: ", p.MUTED), (names, Style(color=p.TEXT, bold=True)),
            ("\nThey are stopped when mogit quits.", p.YELLOW),
        )

        def answered(ok: bool | None) -> None:
            if ok:
                self.services.stop_all()
                self.exit()

        self.push_screen(ConfirmScreen("Quit mogit?", body, confirm="Stop them and quit"), answered)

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

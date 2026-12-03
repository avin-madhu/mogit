"""Search every branch's history by message, author, code or file path."""

from __future__ import annotations

from rich.style import Style
from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.message import Message
from textual.screen import ModalScreen
from textual.strip import Strip
from textual.widgets import Input, Static

from . import palette as p
from .git import GitError, Repo, SearchHit, relative_time
from .screens import _MODAL_CSS, _hints
from .widgets import CursorList

MODES = (
    ("message", "Message", "words in the commit message"),
    ("author", "Author", "name or email of who wrote it"),
    ("code", "Code", "commits that added or removed this exact text"),
    ("file", "File", "commits that touched a path containing this"),
)


class HitList(CursorList):
    class Chosen(Message):
        def __init__(self, hit: SearchHit) -> None:
            self.hit = hit
            super().__init__()

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self.rows: list[SearchHit] = []
        self.empty_message = "Type to search every branch"
        self.needle = ""
        self.mode = "message"

    def _chosen(self, row: SearchHit) -> None:
        self.post_message(self.Chosen(row))

    def set_hits(self, hits: list[SearchHit], empty: str, needle: str, mode: str) -> None:
        self.rows, self.empty_message, self.needle, self.mode = hits, empty, needle, mode
        self._place(0)

    def _header(self, width: int) -> Strip:
        style = Style(color=p.FAINT, bold=True)
        line = Text(style=Style(bgcolor=p.SURFACE))
        line.append("  ")
        line.append_text(self._cell(Text("ID", style=style), 9))
        line.append_text(self._cell(Text("COMMIT", style=style), max(10, width - 2 - 9 - 14 - 5)))
        line.append_text(self._cell(Text("AUTHOR", style=style), 14))
        line.append_text(self._cell(Text("AGE", style=style), 5, "right"))
        return self._strip(line, width)

    def _row(self, index: int, width: int) -> Strip:
        hit = self.rows[index]
        selected = index == self.cursor
        line = Text(style=Style(bgcolor=p.CURSOR if selected else p.SURFACE))
        line.append("▌ " if selected else "  ", style=p.BLUE)
        line.append_text(self._cell(Text(hit.short, style=p.BLUE), 9))
        subject = Text()
        if hit.refs:
            for ref in hit.refs.split(", ")[:2]:
                ref = ref.replace("HEAD -> ", "● ").replace("tag: ", "")
                subject.append(f" {ref} ", style=Style(color=p.BLUE, bgcolor=p.BLUE_TINT, bold=True))
                subject.append(" ")
        body = Text(hit.subject, style=Style(color=p.TEXT, bold=selected))
        if self.mode == "message" and self.needle:
            start = hit.subject.lower().find(self.needle.lower())
            if start >= 0:
                body.stylize(Style(color=p.YELLOW, bold=True, underline=True), start, start + len(self.needle))
        subject.append_text(body)
        line.append_text(self._cell(subject, max(10, width - 2 - 9 - 14 - 5)))
        author = Text(hit.author, style=p.YELLOW if self.mode == "author" else p.MUTED)
        line.append_text(self._cell(author, 14))
        line.append_text(self._cell(Text(relative_time(hit.timestamp), style=p.FAINT), 5, "right"))
        return self._strip(line, width)


class SearchScreen(ModalScreen[str | None]):
    """Dismisses with the chosen commit's full id."""

    DEFAULT_CSS = _MODAL_CSS + """
    SearchScreen .dialog { width: 120; max-width: 96%; height: 86%; }
    SearchScreen #modes { height: 1; }
    SearchScreen #query { margin-top: 1; }
    SearchScreen HitList { height: 1fr; margin-top: 1; }
    """
    BINDINGS = [
        Binding("escape", "cancel", show=False),
        Binding("tab", "mode(1)", show=False, priority=True),
        Binding("shift+tab", "mode(-1)", show=False, priority=True),
        Binding("up", "move(-1)", show=False, priority=True),
        Binding("down", "move(1)", show=False, priority=True),
        Binding("pageup", "page(-1)", show=False, priority=True),
        Binding("pagedown", "page(1)", show=False, priority=True),
        Binding("ctrl+o", "diff", show=False, priority=True),
    ]

    def __init__(self, repo: Repo, *, mode: str = "message", text: str = "") -> None:
        super().__init__()
        self.repo = repo
        self.mode = mode
        self._text = text
        self._timer = None
        self._asked = ("", "")

    def compose(self) -> ComposeResult:
        dialog = Vertical(
            Static(id="modes"),
            Input(value=self._text, placeholder="search…", id="query"),
            HitList(id="hits"),
            Static(
                _hints(("enter", "Show in graph"), ("tab", "Search by"), ("ctrl+o", "Diff"), ("esc", "Close")),
                classes="hints",
            ),
            classes="dialog",
        )
        dialog.border_title = "Find commits"
        yield dialog

    def on_mount(self) -> None:
        self.hits = self.query_one(HitList)
        self._paint_modes()
        self.query_one(Input).focus()
        if self._text:
            self._search()

    def _paint_modes(self) -> None:
        text = Text(no_wrap=True, overflow="ellipsis")
        note = ""
        for key, label, explain in MODES:
            if key == self.mode:
                text.append(f" {label} ", style=Style(color=p.BG, bgcolor=p.BLUE, bold=True, meta={"@click": f"screen.pick_mode('{key}')"}))
                note = explain
            else:
                text.append(f" {label} ", style=Style(color=p.MUTED, bgcolor=p.PANEL, meta={"@click": f"screen.pick_mode('{key}')"}))
            text.append(" ")
        text.append(f"  {note}", style=p.FAINT)
        self.query_one("#modes", Static).update(text)

    def action_pick_mode(self, mode: str) -> None:
        self.mode = mode
        self._paint_modes()
        self._search()
        self.query_one(Input).focus()

    def action_mode(self, step: int) -> None:
        keys = [key for key, _, _ in MODES]
        self.action_pick_mode(keys[(keys.index(self.mode) + step) % len(keys)])

    def on_input_changed(self, event: Input.Changed) -> None:
        if self._timer is not None:
            self._timer.stop()
        self._timer = self.set_timer(0.3, self._search)

    def _search(self) -> None:
        text = self.query_one(Input).value.strip()
        if (self.mode, text) == self._asked:
            return
        self._asked = (self.mode, text)
        if not text:
            self.hits.set_hits([], "Type to search every branch", "", self.mode)
            self.query_one(".dialog").border_subtitle = ""
            return
        self.query_one(".dialog").border_subtitle = "searching…"
        self._run(self.mode, text)

    @work(thread=True, exclusive=True)
    def _run(self, mode: str, text: str) -> None:
        try:
            hits, problem = self.repo.search(mode, text), ""
        except GitError as error:
            hits, problem = [], str(error)
        self.app.call_from_thread(self._found, mode, text, hits, problem)

    def _found(self, mode: str, text: str, hits: list[SearchHit], problem: str) -> None:
        if (mode, text) != self._asked:
            return
        empty = problem or f'No commit matches "{text}"'
        self.hits.set_hits(hits, empty, text, mode)
        more = "+" if len(hits) >= 300 else ""
        self.query_one(".dialog").border_subtitle = f"{len(hits)}{more} commit{'s' if len(hits) != 1 else ''}"

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if self._timer is not None:
            self._timer.stop()
        if (self.mode, event.value.strip()) != self._asked:
            self._search()
            return
        if self.hits.current is not None:
            self.dismiss(self.hits.current.sha)

    def on_hit_list_chosen(self, event: HitList.Chosen) -> None:
        self.dismiss(event.hit.sha)

    def action_move(self, delta: int) -> None:
        self.hits.action_move(delta)

    def action_page(self, direction: int) -> None:
        self.hits.action_page(direction)

    def action_diff(self) -> None:
        hit = self.hits.current
        if hit is None:
            return
        from .diffview import DiffScreen

        repo, sha = self.repo, hit.sha
        title = Text.assemble((hit.short, p.BLUE), ("  ", ""), (hit.subject, Style(color=p.TEXT, bold=True)))
        self.app.push_screen(DiffScreen(repo, title, lambda: repo.diff_commit(sha, repo.diff_parents(sha)), rev=sha))

    def action_cancel(self) -> None:
        self.dismiss(None)

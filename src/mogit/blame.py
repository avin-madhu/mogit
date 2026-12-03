"""Blame: who last changed each line of a file, and a fuzzy file picker to choose one."""

from __future__ import annotations

from rich.style import Style
from rich.text import Text
from textual import events, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.message import Message
from textual.screen import ModalScreen, Screen
from textual.strip import Strip
from textual.widgets import Footer, Input, Static

from . import palette as p
from .git import BlameLine, GitError, Repo, relative_time
from .render import fuzzy
from .screens import _MODAL_CSS, _hints
from .syntax import highlight
from .tools import TOOL_CSS, path_text, title_bar
from .widgets import CursorList

_SHOWN = 400  # picker rows drawn at most


class PickList(CursorList):
    class Chosen(Message):
        def __init__(self, item: str) -> None:
            self.item = item
            super().__init__()

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self.rows: list[str] = []
        self.marks: list[list[int]] = []

    def set_items(self, rows: list[str], marks: list[list[int]], empty: str) -> None:
        self.rows, self.marks, self.empty_message = rows, marks, empty
        self._place(0)

    def _chosen(self, row: str) -> None:
        self.post_message(self.Chosen(row))

    def _header(self, width: int) -> Strip:
        return Strip.blank(width, Style(bgcolor=p.SURFACE))

    def _row(self, index: int, width: int) -> Strip:
        item = self.rows[index]
        selected = index == self.cursor
        line = Text(style=Style(bgcolor=p.CURSOR if selected else p.SURFACE))
        line.append("▌ " if selected else "  ", style=p.BLUE)
        text = path_text(item, bold=selected)
        for position in self.marks[index] if index < len(self.marks) else ():
            text.stylize(Style(color=p.YELLOW, bold=True, underline=True), position, position + 1)
        line.append_text(self._cell(text, width - 2))
        return self._strip(line, width)


class PickerScreen(ModalScreen[str | None]):
    """Type to narrow a long list of paths, enter to pick one."""

    DEFAULT_CSS = _MODAL_CSS + """
    PickerScreen .dialog { width: 90; height: 80%; }
    PickerScreen PickList { height: 1fr; margin-top: 1; }
    """
    BINDINGS = [
        Binding("escape", "cancel", show=False),
        Binding("up", "move(-1)", show=False, priority=True),
        Binding("down", "move(1)", show=False, priority=True),
        Binding("pageup", "page(-1)", show=False, priority=True),
        Binding("pagedown", "page(1)", show=False, priority=True),
    ]

    def __init__(self, title: str, items: list[str], *, placeholder: str = "type to search") -> None:
        super().__init__()
        self._title = title
        self._items = items
        self._placeholder = placeholder

    def compose(self) -> ComposeResult:
        dialog = Vertical(
            Input(placeholder=self._placeholder, id="query"),
            PickList(id="picks"),
            Static(_hints(("enter", "Open"), ("↑↓", "Move"), ("esc", "Cancel")), classes="hints"),
            classes="dialog",
        )
        dialog.border_title = self._title
        yield dialog

    def on_mount(self) -> None:
        self.picks = self.query_one(PickList)
        self._filter("")
        self.query_one(Input).focus()

    def _filter(self, query: str) -> None:
        if not query:
            rows, marks = self._items[:_SHOWN], [[] for _ in self._items[:_SHOWN]]
        else:
            found = []
            lowered = query.lower()
            for item in self._items:
                positions = fuzzy(query, item)
                if positions is not None:
                    name = item.rsplit("/", 1)[-1].lower()
                    found.append(((lowered not in name, lowered not in item.lower(), len(item)), item, positions))
            found.sort(key=lambda entry: entry[0])
            rows = [item for _, item, _ in found[:_SHOWN]]
            marks = [positions for _, _, positions in found[:_SHOWN]]
        total = len(self._items)
        self.picks.set_items(rows, marks, f'Nothing matches "{query}"' if query else "Nothing here")
        self.query_one(".dialog").border_subtitle = f"{len(rows)} of {total}" if query else f"{total} files"

    def on_input_changed(self, event: Input.Changed) -> None:
        self._filter(event.value.strip())

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if self.picks.current is not None:
            self.dismiss(self.picks.current)

    def on_pick_list_chosen(self, event: PickList.Chosen) -> None:
        self.dismiss(event.item)

    def action_move(self, delta: int) -> None:
        self.picks.action_move(delta)

    def action_page(self, direction: int) -> None:
        self.picks.action_page(direction)

    def action_cancel(self) -> None:
        self.dismiss(None)


class BlameList(CursorList):
    """The file, one line per row, with the commit that last touched it on the left."""

    _INFO = 33  # heat + sha + author + age

    class Moved(Message):
        def __init__(self, line: BlameLine | None) -> None:
            self.line = line
            super().__init__()

    def __init__(self, path: str, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self.path = path
        self.rows: list[BlameLine] = []
        self.empty_message = "Loading…"
        self._oldest = self._newest = 0

    def set_lines(self, lines: list[BlameLine], empty: str) -> None:
        self.rows = lines
        self.empty_message = empty
        stamps = [line.timestamp for line in lines if not line.uncommitted and line.timestamp]
        self._oldest, self._newest = (min(stamps), max(stamps)) if stamps else (0, 0)
        self._place(0)

    def _highlighted(self) -> None:
        self.post_message(self.Moved(self.current))

    def block(self, step: int) -> None:
        """Jump to the first line of the next (or previous) run of lines from one commit."""
        if not self.rows:
            return
        index = self.cursor
        sha = self.rows[index].sha
        while 0 <= index < len(self.rows) and self.rows[index].sha == sha:
            index += step
        if step < 0 and 0 <= index:
            sha = self.rows[index].sha
            while index > 0 and self.rows[index - 1].sha == sha:
                index -= 1
        self._set_cursor(max(0, min(len(self.rows) - 1, index)))

    def _heat(self, line: BlameLine) -> str:
        if line.uncommitted:
            return p.GREEN
        if self._newest == self._oldest:
            return p.ORANGE
        share = (line.timestamp - self._oldest) / (self._newest - self._oldest)
        return p.blend(p.ORANGE, p.BORDER, 0.15 + 0.85 * share)

    def _header(self, width: int) -> Strip:
        style = Style(color=p.FAINT, bold=True)
        line = Text(style=Style(bgcolor=p.SURFACE))
        line.append("  ")
        line.append_text(self._cell(Text("COMMIT", style=style), 9))
        line.append_text(self._cell(Text("AUTHOR", style=style), 14))
        line.append_text(self._cell(Text("AGE", style=style), 5, "right"))
        line.append("      ")
        line.append(" CODE", style=style)
        return self._strip(line, width)

    def _row(self, index: int, width: int) -> Strip:
        row = self.rows[index]
        selected = index == self.cursor
        same_block = self.current is not None and row.sha == self.current.sha
        first = index == 0 or self.rows[index - 1].sha != row.sha
        bg = p.CURSOR if selected else (p.blend(p.BLUE, p.SURFACE, 0.06) if same_block else p.SURFACE)
        line = Text(style=Style(bgcolor=bg))
        line.append("▌" if selected else " ", style=p.BLUE if self.has_focus else p.FAINT)
        line.append("▎", style=self._heat(row))
        if first:
            if row.uncommitted:
                line.append_text(self._cell(Text("not yet", style=p.GREEN), 9))
                line.append_text(self._cell(Text("you", style=p.GREEN), 14))
                line.append_text(self._cell(Text("", style=p.FAINT), 5, "right"))
            else:
                line.append_text(self._cell(Text(row.sha[:7], style=p.BLUE), 9))
                line.append_text(self._cell(Text(row.author, style=p.MUTED), 14))
                line.append_text(self._cell(Text(relative_time(row.timestamp), style=p.FAINT), 5, "right"))
        else:
            line.append(" " * 28)
        line.append(f"{row.number:>5} ", style=p.FAINT)
        line.append("│ ", style=p.BORDER)
        code = highlight(row.text, self.path)
        line.append_text(code)
        return self._strip(line, width)


class BlameScreen(Screen[None]):
    SCOPED_CSS = False
    DEFAULT_CSS = TOOL_CSS + """
    BlameScreen BlameList { height: 1fr; }
    """
    BINDINGS = [
        Binding("escape,q", "close", "Close"),
        Binding("enter", "reveal", "Show in graph"),
        Binding("o", "diff", "Commit diff"),
        Binding("p", "parent", "Blame before it"),
        Binding("y", "copy", "Copy id"),
        Binding("right_square_bracket", "block(1)", "Next commit", key_display="]"),
        Binding("left_square_bracket", "block(-1)", show=False),
    ]

    def __init__(self, repo: Repo, path: str, rev: str = "") -> None:
        """``rev`` "" blames the file as it is on disk, uncommitted edits included."""
        super().__init__(classes="tool")
        self.repo = repo
        self.path = path
        self.rev = rev

    def compose(self) -> ComposeResult:
        yield Static(id="tool-title")
        with Vertical(id="tool-body"):
            yield BlameList(self.path, id="blame")
        yield Footer(show_command_palette=False)

    def on_mount(self) -> None:
        self.lines = self.query_one(BlameList)
        self.lines.add_class("panel")
        self.lines.border_title = self.path
        self._paint_title([])
        self.lines.focus()
        self._load()

    def _paint_title(self, lines: list[BlameLine]) -> None:
        title = path_text(self.path)
        title.append(f"  at {self.rev[:10]}" if self.rev else "  as it is on disk", style=p.MUTED)
        right = Text()
        if lines:
            commits = len({line.sha for line in lines})
            right.append(f"{len(lines)} lines · {commits} commit{'s' if commits != 1 else ''} ", style=p.MUTED)
        self.query_one("#tool-title", Static).update(title_bar("BLAME", title, right, colour=p.ORANGE))

    @work(thread=True)
    def _load(self) -> None:
        try:
            lines, problem = self.repo.blame(self.path, self.rev), ""
        except GitError as error:
            lines, problem = [], str(error).splitlines()[0] if str(error) else "blame failed"
        self.app.call_from_thread(self._loaded, lines, problem)

    def _loaded(self, lines: list[BlameLine], problem: str) -> None:
        self.lines.set_lines(lines, problem or "The file is empty")
        self._paint_title(lines)

    def on_blame_list_moved(self, event: BlameList.Moved) -> None:
        line = event.line
        self.lines.refresh()
        if line is None:
            self.lines.border_subtitle = ""
        elif line.uncommitted:
            self.lines.border_subtitle = "changed on disk, not committed yet"
        else:
            self.lines.border_subtitle = (
                f"{line.sha[:7]} · {line.author} · {relative_time(line.timestamp, long=True)} · {line.summary}"
            )

    def _line(self) -> BlameLine | None:
        line = self.lines.current
        if line is None:
            return None
        if line.uncommitted:
            self.notify("That line is not committed yet", severity="warning")
            return None
        return line

    def action_close(self) -> None:
        self.dismiss(None)

    def action_block(self, step: int) -> None:
        self.lines.block(step)

    def action_reveal(self) -> None:
        line = self._line()
        if line is not None:
            self.app.reveal_commit(line.sha)  # type: ignore[attr-defined]

    def action_diff(self) -> None:
        line = self._line()
        if line is None:
            return
        from .diffview import DiffScreen

        repo, sha = self.repo, line.sha
        title = Text.assemble((sha[:7], p.BLUE), ("  ", ""), (line.summary, Style(color=p.TEXT, bold=True)))
        self.app.push_screen(DiffScreen(repo, title, lambda: repo.diff_commit(sha, repo.diff_parents(sha)), rev=sha))

    def action_parent(self) -> None:
        """Blame the file as it was just before this line's commit: dig further back."""
        line = self._line()
        if line is None:
            return
        if not self.repo.diff_parents(line.sha):
            self.notify("That is the first commit · nothing before it", severity="warning")
            return
        self.app.push_screen(BlameScreen(self.repo, self.path, f"{line.sha}^"))

    def action_copy(self) -> None:
        line = self._line()
        if line is not None:
            self.app.copy_to_clipboard(line.sha)
            self.notify(f"Copied {line.sha}", markup=False)

    def on_click(self, event: events.Click) -> None:
        if getattr(event, "chain", 1) >= 2 and self.lines.current is not None:
            self.action_reveal()

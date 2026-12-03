"""Hand-drawn, virtually scrolled lists: the shared base and the branch list."""

from __future__ import annotations

from rich.style import Style
from rich.text import Text
from textual import events
from textual.binding import Binding
from textual.geometry import Size
from textual.message import Message
from textual.scroll_view import ScrollView
from textual.strip import Strip
from textual.widgets import Input

from . import palette as p
from .git import Branch, relative_time
from .graph import GraphRow
from .render import base_text, fuzzy, lane_colour, name_text, ref_pills, sync_text

_LEAD = 3  # cursor bar + marker + space
_AGE = 5
_SYNC = 14
_BASE = 12
_AUTHOR = 16


class FilterInput(Input):
    """Filter box; arrow-down hands focus back to the list."""

    BINDINGS = [Binding("down", "leave", show=False)]

    def action_leave(self) -> None:
        self.screen.focus_list()  # type: ignore[attr-defined]


class CursorList(ScrollView, can_focus=True):
    """A hand-drawn, virtually scrolled list: one header line, then a row per item.

    Subclasses draw ``_header`` and ``_row`` and say what happens when the
    cursor lands on a row (``_highlighted``) or a row is double-clicked (``_chosen``).
    """

    DEFAULT_CSS = """
    CursorList {
        background: $surface;
        overflow-x: hidden;
        scrollbar-size-vertical: 1;
    }
    """

    BINDINGS = [
        Binding("up,k", "move(-1)", show=False),
        Binding("down,j", "move(1)", show=False),
        Binding("pageup", "page(-1)", show=False),
        Binding("pagedown", "page(1)", show=False),
        Binding("home,g", "jump(0)", show=False),
        Binding("end,G", "jump(-1)", show=False),
    ]

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self.rows: list = []
        self.cursor = 0
        self.query_text = ""
        self.empty_message = ""

    # ------------------------------------------------------------- state

    @property
    def current(self):
        if 0 <= self.cursor < len(self.rows):
            return self.rows[self.cursor]
        return None

    def _highlighted(self) -> None:
        """The cursor is on a different row (or the rows changed)."""

    def _chosen(self, row) -> None:
        """A row was double-clicked."""

    def _place(self, index: int | None) -> None:
        """Settle the cursor after ``rows`` was replaced; ``index`` is the row to keep."""
        if index is None:
            index = min(self.cursor, max(0, len(self.rows) - 1))
        self.cursor = index
        self._sync_virtual_size()
        self._ensure_visible()
        self.refresh()
        self._highlighted()

    def _sync_virtual_size(self) -> None:
        self.virtual_size = Size(self.size.width, len(self.rows) + 1)

    def _visible_rows(self) -> int:
        return max(1, self.size.height - 1)

    def _ensure_visible(self) -> None:
        visible = self._visible_rows()
        top = int(self.scroll_offset.y)
        if self.cursor < top:
            self.scroll_to(y=self.cursor, animate=False, immediate=True)
        elif self.cursor >= top + visible:
            self.scroll_to(y=self.cursor - visible + 1, animate=False, immediate=True)

    def _set_cursor(self, index: int) -> None:
        if not self.rows:
            return
        index = max(0, min(len(self.rows) - 1, index))
        if index == self.cursor:
            return
        self.cursor = index
        self._ensure_visible()
        self.refresh()
        self._highlighted()

    # ----------------------------------------------------------- actions

    def action_move(self, delta: int) -> None:
        self._set_cursor(self.cursor + delta)

    def action_page(self, direction: int) -> None:
        self._set_cursor(self.cursor + direction * self._visible_rows())

    def action_jump(self, index: int) -> None:
        self._set_cursor(len(self.rows) - 1 if index < 0 else index)

    def on_resize(self, event: events.Resize) -> None:
        self._sync_virtual_size()
        self._ensure_visible()

    def on_click(self, event: events.Click) -> None:
        index = event.y - 1 + int(self.scroll_offset.y)
        if not 0 <= index < len(self.rows):
            return
        self._set_cursor(index)
        if getattr(event, "chain", 1) >= 2:
            self._chosen(self.rows[index])

    def on_focus(self) -> None:
        self.refresh()

    def on_blur(self) -> None:
        self.refresh()

    # --------------------------------------------------------- rendering

    @staticmethod
    def _cell(text: Text, width: int, align: str = "left") -> Text:
        if width <= 0:
            return Text()
        cell = text.copy()
        cell.truncate(width - 1 if align == "left" else width, overflow="ellipsis")
        cell.align(align, width)  # type: ignore[arg-type]
        return cell

    def _strip(self, line: Text, width: int) -> Strip:
        line.truncate(width)
        line.pad_right(max(0, width - line.cell_len))
        return Strip(list(line.render(self.app.console)), width)

    def _header(self, width: int) -> Strip:
        raise NotImplementedError

    def _row(self, index: int, width: int) -> Strip:
        raise NotImplementedError

    def render_line(self, y: int) -> Strip:
        width = self.size.width
        blank = Style(bgcolor=p.SURFACE)
        if width <= 0:
            return Strip.blank(0, blank)
        if y == 0:
            return self._header(width)
        if not self.rows:
            if y == 2 and self.empty_message:
                line = Text(style=blank)
                line.append(" " * _LEAD)
                line.append(self.empty_message, style=p.FAINT)
                return self._strip(line, width)
            return Strip.blank(width, blank)
        index = y - 1 + int(self.scroll_offset.y)
        if index >= len(self.rows):
            return Strip.blank(width, blank)
        return self._row(index, width)


class BranchList(CursorList):
    class Highlighted(Message):
        def __init__(self, branch: Branch | None) -> None:
            self.branch = branch
            super().__init__()

    class Chosen(Message):
        def __init__(self, branch: Branch) -> None:
            self.branch = branch
            super().__init__()

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self.rows: list[Branch] = []
        self.marked: set[str] = set()
        self.pins: set[str] = set()
        self.remote_view = False
        self.base_label = ""
        self.empty_message = "Loading branches…"

    # ------------------------------------------------------------- state

    def _highlighted(self) -> None:
        self.post_message(self.Highlighted(self.current))

    def _chosen(self, row: Branch) -> None:
        self.post_message(self.Chosen(row))

    def set_rows(
        self,
        rows: list[Branch],
        *,
        remote_view: bool,
        base_label: str,
        query: str,
        keep: str | None = None,
        empty_message: str = "",
    ) -> None:
        self.rows = rows
        self.remote_view = remote_view
        self.base_label = base_label
        self.query_text = query
        self.empty_message = empty_message
        self.marked &= {b.name for b in rows}
        self._place(next((i for i, b in enumerate(rows) if b.name == keep), None))

    def toggle_mark(self, name: str) -> None:
        self.marked ^= {name}
        self.refresh()

    def set_marks(self, names: set[str]) -> None:
        self.marked = set(names)
        self.refresh()

    # --------------------------------------------------------- rendering

    def _columns(self, width: int) -> tuple[int, int, int, int]:
        """(name, middle, base, age) widths for the given total width."""
        middle = _AUTHOR if self.remote_view else _SYNC
        base = _BASE
        if width < 64:
            base = 0
        if width < 48:
            middle = 0
        name = max(8, width - _LEAD - middle - base - _AGE - 1)
        return name, middle, base, _AGE

    def _header(self, width: int) -> Strip:
        name, middle, base, age = self._columns(width)
        style = Style(color=p.FAINT, bold=True)
        line = Text(style=Style(bgcolor=p.SURFACE))
        line.append(" " * _LEAD)
        line.append_text(self._cell(Text("BRANCH", style=style), name))
        label = "AUTHOR" if self.remote_view else "UPSTREAM"
        line.append_text(self._cell(Text(label, style=style), middle))
        vs = f"VS {self.base_label.rsplit('/', 1)[-1].upper()}" if self.base_label else ""
        line.append_text(self._cell(Text(vs, style=style), base))
        line.append_text(self._cell(Text("AGE", style=style), age, "right"))
        return self._strip(line, width)

    def _row(self, index: int, width: int) -> Strip:
        branch = self.rows[index]
        selected = index == self.cursor
        marked = branch.name in self.marked
        background = p.CURSOR if selected else p.SURFACE
        line = Text(style=Style(bgcolor=background))

        focused = self.has_focus
        line.append("▌" if selected else " ", style=p.BLUE if focused else p.FAINT)
        if marked:
            line.append("◆", style=p.YELLOW)
        elif branch.is_current:
            line.append("●", style=p.GREEN)
        elif branch.name in self.pins:
            line.append("★", style=p.YELLOW)
        elif branch.tracked_by:
            line.append("✓", style=p.GREEN)  # remote branch you have locally
        else:
            line.append(" ")
        line.append(" ")

        name, middle, base, age = self._columns(width)
        positions = fuzzy(self.query_text, branch.name) if self.query_text else None
        label = name_text(branch, positions)
        if marked:
            label.stylize(p.YELLOW, 0, len(branch.name))
        line.append_text(self._cell(label, name))
        if self.remote_view:
            line.append_text(self._cell(Text(branch.author, style=p.MUTED), middle))
        else:
            line.append_text(self._cell(sync_text(branch), middle))
        line.append_text(self._cell(base_text(branch), base))
        line.append_text(
            self._cell(Text(relative_time(branch.timestamp), style=p.MUTED), age, "right")
        )
        return self._strip(line, width)


class GraphList(CursorList):
    """The commit graph: lanes on the left, then what each commit is."""

    BINDINGS = [
        Binding("h", "head", show=False),
        Binding("right_square_bracket", "tip(1)", show=False),
        Binding("left_square_bracket", "tip(-1)", show=False),
    ]

    class Highlighted(Message):
        def __init__(self, row: GraphRow | None) -> None:
            self.row = row
            super().__init__()

    class Chosen(Message):
        def __init__(self, row: GraphRow) -> None:
            self.row = row
            super().__init__()

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self.rows: list[GraphRow] = []
        self.flat = False  # filtered: the lanes no longer join up, so only the dots are drawn
        self.empty_message = "Loading history…"
        self._lanes = 2  # widest row, in cells

    # ------------------------------------------------------------- state

    def _highlighted(self) -> None:
        self.post_message(self.Highlighted(self.current))

    def _chosen(self, row: GraphRow) -> None:
        self.post_message(self.Chosen(row))

    def set_rows(
        self,
        rows: list[GraphRow],
        *,
        flat: bool = False,
        query: str = "",
        keep: str | None = None,
        empty_message: str = "",
    ) -> None:
        self.rows = rows
        self.flat = flat
        self.query_text = query
        self.empty_message = empty_message
        self._lanes = 1 if flat else max((len(row.cells) for row in rows), default=1)
        self._place(self._find(keep))

    def _find(self, sha: str | None) -> int | None:
        if not sha:
            return None
        return next((i for i, row in enumerate(self.rows) if row.commit.sha == sha), None)

    def jump_to(self, sha: str) -> bool:
        index = self._find(sha)
        if index is None:
            return False
        self._set_cursor(index)
        return True

    def action_head(self) -> None:
        """Put the cursor on the commit that is checked out."""
        index = next((i for i, row in enumerate(self.rows) if row.commit.head), None)
        if index is None:
            self.app.notify("The commit you are on is not in this list", severity="warning")
        else:
            self._set_cursor(index)

    def action_tip(self, step: int) -> None:
        """Jump to the next (or previous) commit that a branch or tag points at."""
        index = self.cursor + step
        while 0 <= index < len(self.rows):
            if self.rows[index].labels:
                self._set_cursor(index)
                return
            index += step

    # --------------------------------------------------------- rendering

    def _layout(self, width: int) -> tuple[int, int, int, int]:
        """(graph, message, author, id) widths; the age column is always ``_AGE``."""
        graph = min(self._lanes, max(8, width // 3))
        author = 10 if width >= 72 else 0
        short = 9 if width >= 56 else 0
        message = max(8, width - 2 - graph - 1 - author - short - _AGE - 1)
        return graph, message, author, short

    def _header(self, width: int) -> Strip:
        graph, message, author, short = self._layout(width)
        style = Style(color=p.FAINT, bold=True)
        line = Text(style=Style(bgcolor=p.SURFACE))
        line.append(" " * (2 + graph + 1))
        line.append_text(self._cell(Text("COMMIT", style=style), message))
        line.append_text(self._cell(Text("AUTHOR", style=style), author))
        line.append_text(self._cell(Text("ID", style=style), short))
        line.append_text(self._cell(Text("AGE", style=style), _AGE, "right"))
        return self._strip(line, width)

    def _row(self, index: int, width: int) -> Strip:
        row = self.rows[index]
        commit = row.commit
        selected = index == self.cursor
        line = Text(style=Style(bgcolor=p.CURSOR if selected else p.SURFACE))
        line.append("▌" if selected else " ", style=p.BLUE if self.has_focus else p.FAINT)
        line.append(" ")

        graph, message, author, short = self._layout(width)
        if self.flat:
            cells = [row.cells[2 * row.column]]
        else:
            cells = row.cells[: max(graph, width // 2)]
        for char, lane in cells:
            if lane < 0:
                line.append(char)
            else:
                line.append(char, style=Style(color=lane_colour(lane), bold=char in "●○"))
        extra = max(0, len(cells) - graph)  # a row wider than the graph column eats into its message
        line.append(" " * (max(0, graph - len(cells)) + 1))

        if commit.head:
            subject_style = Style(color=p.TEXT, bold=True)
        elif row.merge:
            subject_style = Style(color=p.MUTED if row.on_head else p.FAINT)
        else:
            subject_style = Style(color=p.TEXT if row.on_head else p.MUTED)
        subject = Text(commit.subject, style=subject_style)
        lowered = commit.subject.lower()
        for token in self.query_text.lower().split():
            start = lowered.find(token)
            if start >= 0:
                subject.stylize(Style(color=p.YELLOW, bold=True, underline=True), start, start + len(token))
        text = Text()
        if row.labels:
            text.append_text(ref_pills(row.labels, max(12, message * 3 // 5)))
            text.append(" ")
        text.append_text(subject)
        line.append_text(self._cell(text, message - extra))

        dim = p.MUTED if row.on_head else p.FAINT
        line.append_text(self._cell(Text(commit.author.split(" ")[0], style=dim), author))
        line.append_text(self._cell(Text(commit.short, style=p.BLUE if row.on_head else p.FAINT), short))
        line.append_text(self._cell(Text(relative_time(commit.timestamp), style=dim), _AGE, "right"))
        return self._strip(line, width)

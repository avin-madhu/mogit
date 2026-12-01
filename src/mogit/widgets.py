"""The branch list: a hand-drawn, virtually scrolled table."""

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
from .render import base_text, fuzzy, name_text, sync_text

_LEAD = 3  # cursor bar + marker + space
_AGE = 5
_SYNC = 14
_BASE = 12
_AUTHOR = 16


class FilterInput(Input):
    """Filter box; arrow-down hands focus back to the list."""

    BINDINGS = [Binding("down", "leave", show=False)]

    def action_leave(self) -> None:
        self.screen.query_one(BranchList).focus()


class BranchList(ScrollView, can_focus=True):
    DEFAULT_CSS = """
    BranchList {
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
        self.cursor = 0
        self.marked: set[str] = set()
        self.query_text = ""
        self.remote_view = False
        self.base_label = ""
        self.empty_message = "Loading branches…"

    # ------------------------------------------------------------- state

    @property
    def current(self) -> Branch | None:
        if 0 <= self.cursor < len(self.rows):
            return self.rows[self.cursor]
        return None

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
        names = {b.name for b in rows}
        self.marked &= names
        index = next((i for i, b in enumerate(rows) if b.name == keep), None)
        if index is None:
            index = min(self.cursor, max(0, len(rows) - 1))
        self.cursor = index
        self._sync_virtual_size()
        self._ensure_visible()
        self.refresh()
        self.post_message(self.Highlighted(self.current))

    def toggle_mark(self, name: str) -> None:
        self.marked ^= {name}
        self.refresh()

    def set_marks(self, names: set[str]) -> None:
        self.marked = set(names)
        self.refresh()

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
        self.post_message(self.Highlighted(self.current))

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
            self.post_message(self.Chosen(self.rows[index]))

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

    def on_focus(self) -> None:
        self.refresh()

    def on_blur(self) -> None:
        self.refresh()

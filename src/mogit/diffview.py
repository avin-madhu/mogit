"""Full-screen diff: changed files on the left, the selected file's diff on the right."""

from __future__ import annotations

from difflib import SequenceMatcher
from typing import Callable

from rich.style import Style
from rich.text import Text
from textual import events, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.geometry import Size
from textual.message import Message
from textual.screen import Screen
from textual.scroll_view import ScrollView
from textual.strip import Strip
from textual.widgets import Footer, Static

from . import palette as p
from .git import FileDiff, GitError, Repo
from .syntax import highlight
from .tools import TOOL_CSS, path_text, stat_text, status_colour, title_bar
from .widgets import CursorList

_GUTTER = 13  # "12345 12345 " + sign


class FileList(CursorList):
    """The changed files of a diff."""

    class Highlighted(Message):
        def __init__(self, change: FileDiff | None) -> None:
            self.change = change
            super().__init__()

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self.rows: list[FileDiff] = []
        self.empty_message = "Loading…"

    def _highlighted(self) -> None:
        self.post_message(self.Highlighted(self.current))

    def set_files(self, files: list[FileDiff], empty: str) -> None:
        self.rows = files
        self.empty_message = empty
        self._place(0)

    def _header(self, width: int) -> Strip:
        line = Text(style=Style(bgcolor=p.SURFACE))
        line.append("   ")
        line.append("FILE", style=Style(color=p.FAINT, bold=True))
        return self._strip(line, width)

    def _row(self, index: int, width: int) -> Strip:
        change = self.rows[index]
        selected = index == self.cursor
        line = Text(style=Style(bgcolor=p.CURSOR if selected else p.SURFACE))
        line.append("▌" if selected else " ", style=p.BLUE if self.has_focus else p.FAINT)
        line.append(change.status, style=Style(color=status_colour(change.status), bold=True))
        line.append(" ")
        stats = Text("binary", style=p.FAINT) if change.binary else stat_text(change.insertions, change.deletions)
        room = max(6, width - 3 - stats.cell_len - 1)
        line.append_text(self._cell(path_text(change.path, bold=selected), room))
        line.append(" " * max(0, 3 + room - line.cell_len))
        line.append_text(stats)
        return self._strip(line, width)


def _emphasis(minus: list[str], plus: list[str]) -> tuple[list[list[tuple[int, int]]], list[list[tuple[int, int]]]]:
    """Character ranges that changed between the i-th removed and i-th added line of a block."""
    left: list[list[tuple[int, int]]] = [[] for _ in minus]
    right: list[list[tuple[int, int]]] = [[] for _ in plus]
    for i in range(min(len(minus), len(plus))):
        a, b = minus[i], plus[i]
        if len(a) > 400 or len(b) > 400:
            continue
        matcher = SequenceMatcher(None, a, b, autojunk=False)
        if matcher.ratio() < 0.35:
            continue  # rewritten, not edited: a highlight would cover the whole line
        for op, i1, i2, j1, j2 in matcher.get_opcodes():
            if op != "equal":
                if i2 > i1:
                    left[i].append((i1, i2))
                if j2 > j1:
                    right[i].append((j1, j2))
    return left, right


class DiffView(ScrollView, can_focus=True):
    """One file's diff, unified or side by side, drawn line by line."""

    DEFAULT_CSS = """
    DiffView { background: $surface; scrollbar-size-vertical: 1; scrollbar-size-horizontal: 1; }
    """
    BINDINGS = [
        Binding("j", "scroll_down", show=False),
        Binding("k", "scroll_up", show=False),
        Binding("right_square_bracket", "hunk(1)", "Next hunk", key_display="]"),
        Binding("left_square_bracket", "hunk(-1)", show=False),
    ]

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self.change: FileDiff | None = None
        self.split = False
        self.message = "Loading…"
        self.rows: list[tuple] = []
        self._widest = 0
        self._cache: dict[int, Strip] = {}
        self._cache_key: tuple = ()

    # ------------------------------------------------------------ content

    def show(self, change: FileDiff | None, message: str = "") -> None:
        self.change = change
        self.message = message
        self._build()
        self.scroll_to(0, 0, animate=False, immediate=True)

    def set_split(self, split: bool) -> None:
        self.split = split
        self._build()

    def _build(self) -> None:
        self.rows = []
        self._widest = 0
        change = self.change
        if change is None:
            pass
        elif change.binary:
            self.rows.append(("note", "Binary file · not shown"))
        elif not change.lines:
            what = {"A": "Empty new file", "D": "Empty file deleted"}.get(change.status, "Only the file mode or name changed")
            self.rows.append(("note", what))
        else:
            if change.old_path and change.old_path != change.path:
                self.rows.append(("note", f"renamed from {change.old_path}"))
            self._build_lines(change)
            if change.truncated:
                self.rows.append(("note", "… the rest of this file's diff is too long to show"))
        self._cache.clear()
        self.virtual_size = Size(self._widest + _GUTTER + 2 if not self.split else 0, len(self.rows))
        self.refresh()

    def _build_lines(self, change: FileDiff) -> None:
        lines = change.lines
        index = 0
        while index < len(lines):
            line = lines[index]
            if line.kind == "@":
                self.rows.append(("hunk", line.text))
                index += 1
                continue
            if line.kind in " \\":
                text = line.text.expandtabs(4) if line.kind == " " else "no newline at end of file"
                kind = " " if line.kind == " " else "\\"
                self._widest = max(self._widest, len(text))
                if self.split:
                    left = (kind, line.old, text, [])
                    right = (kind, line.new, text, [])
                    self.rows.append(("pair", left, right if kind == " " else None))
                else:
                    self.rows.append(("line", kind, line.old, line.new, text, []))
                index += 1
                continue
            minus, plus = [], []
            while index < len(lines) and lines[index].kind == "-":
                minus.append(lines[index])
                index += 1
            while index < len(lines) and lines[index].kind == "+":
                plus.append(lines[index])
                index += 1
            old_text = [m.text.expandtabs(4) for m in minus]
            new_text = [q.text.expandtabs(4) for q in plus]
            self._widest = max([self._widest, *map(len, old_text), *map(len, new_text)])
            left_emph, right_emph = _emphasis(old_text, new_text)
            if self.split:
                for i in range(max(len(minus), len(plus))):
                    left = ("-", minus[i].old, old_text[i], left_emph[i]) if i < len(minus) else None
                    right = ("+", plus[i].new, new_text[i], right_emph[i]) if i < len(plus) else None
                    self.rows.append(("pair", left, right))
            else:
                for i, m in enumerate(minus):
                    self.rows.append(("line", "-", m.old, None, old_text[i], left_emph[i]))
                for i, q in enumerate(plus):
                    self.rows.append(("line", "+", None, q.new, new_text[i], right_emph[i]))

    def action_hunk(self, step: int) -> None:
        top = int(self.scroll_offset.y)
        hunks = [i for i, row in enumerate(self.rows) if row[0] == "hunk"]
        if not hunks:
            return
        if step > 0:
            target = next((i for i in hunks if i > top), hunks[-1])
        else:
            target = next((i for i in reversed(hunks) if i < top), hunks[0])
        self.scroll_to(y=target, animate=False)

    # ---------------------------------------------------------- rendering

    def _code(self, kind: str, text: str, emphasis: list[tuple[int, int]], width: int, offset: int) -> Strip:
        if kind == "+":
            bg, strong = p.blend(p.GREEN, p.SURFACE, 0.13), p.blend(p.GREEN, p.SURFACE, 0.34)
        elif kind == "-":
            bg, strong = p.blend(p.RED, p.SURFACE, 0.13), p.blend(p.RED, p.SURFACE, 0.34)
        else:
            bg = strong = p.SURFACE
        line = Text(style=Style(bgcolor=bg), no_wrap=True)
        if kind == "\\":
            line.append(text, style=Style(color=p.FAINT, italic=True))
        else:
            code = highlight(text, self.change.path if self.change else "")
            if kind == " ":
                code.stylize(Style(dim=True))
            for start, end in emphasis:
                code.stylize(Style(bgcolor=strong), start, end)
            line.append_text(code)
        strip = Strip(list(line.render(self.app.console)))
        return strip.crop(offset, offset + width).extend_cell_length(width, Style(bgcolor=bg))

    def _gutter(self, kind: str, numbers: tuple[int | None, ...]) -> Strip:
        if kind == "+":
            colour, bg = p.GREEN, p.blend(p.GREEN, p.SURFACE, 0.2)
        elif kind == "-":
            colour, bg = p.RED, p.blend(p.RED, p.SURFACE, 0.2)
        else:
            colour, bg = p.FAINT, p.SURFACE
        text = Text(style=Style(bgcolor=bg))
        for number in numbers:
            text.append(f"{number:>5} " if number is not None else "      ", style=p.FAINT if kind == " " else colour)
        text.append(kind if kind in "+-" else " ", style=Style(color=colour, bold=True))
        text.append(" ")
        return Strip(list(text.render(self.app.console)))

    def render_line(self, y: int) -> Strip:
        width = self.size.width
        blank = Style(bgcolor=p.SURFACE)
        index = y + int(self.scroll_offset.y)
        key = (width, int(self.scroll_offset.x), self.split, p.current)
        if key != self._cache_key:
            self._cache.clear()
            self._cache_key = key
        if index in self._cache:
            return self._cache[index]
        if not self.rows:
            if y == 1:
                strip = Strip(list(Text(f"  {self.message}", style=p.FAINT).render(self.app.console)))
                return strip.extend_cell_length(width, blank)
            return Strip.blank(width, blank)
        if index >= len(self.rows):
            return Strip.blank(width, blank)
        strip = self._render_row(self.rows[index], width)
        if len(self._cache) > 3000:
            self._cache.clear()
        self._cache[index] = strip
        return strip

    def _render_row(self, row: tuple, width: int) -> Strip:
        blank = Style(bgcolor=p.SURFACE)
        tag = row[0]
        if tag == "note":
            text = Text(f"  {row[1]}", style=Style(color=p.MUTED, italic=True, bgcolor=p.SURFACE))
            return Strip(list(text.render(self.app.console))).crop(0, width).extend_cell_length(width, blank)
        if tag == "hunk":
            bg = p.blend(p.BLUE, p.SURFACE, 0.09)
            header = row[1]
            context = header.split("@@", 2)[-1].strip() if header.count("@@") >= 2 else ""
            spans = header.split("@@")[1].strip() if "@@" in header else header
            text = Text(style=Style(bgcolor=bg), no_wrap=True)
            text.append(f"  ⋯ {spans}", style=Style(color=p.BLUE))
            if context:
                text.append(f"   {context}", style=p.MUTED)
            return Strip(list(text.render(self.app.console))).crop(0, width).extend_cell_length(width, Style(bgcolor=bg))
        offset = int(self.scroll_offset.x)
        if tag == "line":
            _, kind, old, new, text, emph = row
            gutter = self._gutter(kind, (old, new))
            code_width = max(1, width - gutter.cell_length)
            return Strip.join([gutter, self._code(kind, text, emph, code_width, offset)])
        _, left, right = row
        half = max(10, (width - 1) // 2)
        parts = []
        for side, room in ((left, half), (right, width - half - 1)):
            if side is None:
                parts.append(Strip.blank(room, Style(bgcolor=p.blend(p.BORDER, p.SURFACE, 0.25))))
            else:
                kind, number, text, emph = side
                gutter = self._gutter(kind, (number,))
                code = self._code(kind, text, emph, max(1, room - gutter.cell_length), 0)
                parts.append(Strip.join([gutter, code]))
            if len(parts) == 1:
                parts.append(Strip(list(Text("│", style=Style(color=p.BORDER, bgcolor=p.SURFACE)).render(self.app.console))))
        return Strip.join(parts).crop(0, width)

    def on_resize(self, event: events.Resize) -> None:
        self._cache.clear()


class DiffScreen(Screen[None]):
    """A diff to read before acting on it: files on the left, changes on the right."""

    DEFAULT_CSS = TOOL_CSS
    SCOPED_CSS = False
    BINDINGS = [
        Binding("escape,q", "close", "Close"),
        Binding("tab", "swap_focus", "Files ↔ diff", priority=True),
        Binding("s", "split", "Split view"),
        Binding("b", "blame", "Blame file"),
        Binding("y", "copy", "Copy path"),
        Binding("J", "scroll(8)", show=False),
        Binding("K", "scroll(-8)", show=False),
        Binding("n", "file(1)", show=False),
        Binding("N", "file(-1)", show=False),
    ]

    def __init__(
        self,
        repo: Repo,
        title: Text | str,
        loader: Callable[[], list[FileDiff]],
        *,
        rev: str | None = None,
        chip: str = "DIFF",
    ) -> None:
        """``rev`` is the revision the new side of the diff is at ("" for the working tree),
        used to blame a file; None when blame makes no sense here (a stash)."""
        super().__init__(classes="tool")
        self.repo = repo
        self._title = title
        self._loader = loader
        self._rev = rev
        self._chip = chip
        self.files: list[FileDiff] = []
        self._split = False

    def compose(self) -> ComposeResult:
        yield Static(id="tool-title")
        with Horizontal(id="tool-body"):
            yield FileList(id="files")
            yield DiffView(id="diff")
        yield Footer(show_command_palette=False)

    def on_mount(self) -> None:
        self.flist = self.query_one(FileList)
        self.dview = self.query_one(DiffView)
        self.flist.add_class("panel", "side-list")
        self.dview.add_class("panel")
        self.flist.border_title = "Files"
        self.dview.border_title = "Diff"
        self._paint_title()
        self.flist.focus()
        self._load()

    def _paint_title(self) -> None:
        right = Text(no_wrap=True)
        if self.files:
            right.append(f"{len(self.files)} file{'s' if len(self.files) != 1 else ''}  ", style=p.MUTED)
            right.append_text(
                stat_text(sum(f.insertions for f in self.files), sum(f.deletions for f in self.files))
            )
            right.append(" ")
        self.query_one("#tool-title", Static).update(title_bar(self._chip, self._title, right))

    @work(thread=True)
    def _load(self) -> None:
        try:
            files = self._loader()
            problem = ""
        except GitError as error:
            files, problem = [], str(error)
        self.app.call_from_thread(self._loaded, files, problem)

    def _loaded(self, files: list[FileDiff], problem: str) -> None:
        self.files = files
        empty = problem or "No changes"
        self.flist.set_files(files, empty)
        if not files:
            self.dview.show(None, empty)
        self._paint_title()

    def on_file_list_highlighted(self, event: FileList.Highlighted) -> None:
        change = event.change
        self.dview.show(change)
        if change is not None:
            self.dview.border_title = change.path
            self.dview.border_subtitle = "side by side · s unified" if self._split else "s side by side · ] next hunk"

    def action_close(self) -> None:
        self.dismiss(None)

    def action_swap_focus(self) -> None:
        (self.dview if self.flist.has_focus else self.flist).focus()

    def action_split(self) -> None:
        self._split = not self._split
        self.dview.set_split(self._split)
        self.dview.border_subtitle = "side by side · s unified" if self._split else "s side by side · ] next hunk"

    def action_scroll(self, amount: int) -> None:
        self.dview.scroll_relative(y=amount, animate=False)

    def action_file(self, step: int) -> None:
        self.flist.action_move(step)

    def action_copy(self) -> None:
        change = self.flist.current
        if change is not None:
            self.app.copy_to_clipboard(change.path)
            self.notify(f"Copied {change.path}", markup=False)

    def action_blame(self) -> None:
        change = self.flist.current
        if change is None:
            return
        if self._rev is None:
            self.notify("Blame needs a commit or your files · not available for this diff", severity="warning")
            return
        if change.status == "D":
            self.notify("That file was deleted here · nothing to blame", severity="warning")
            return
        from .blame import BlameScreen

        self.app.push_screen(BlameScreen(self.repo, change.path, self._rev))

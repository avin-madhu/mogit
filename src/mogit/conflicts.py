"""Resolve merge conflicts: each conflicted block side by side, keep ours, theirs or both."""

from __future__ import annotations

import os
import shlex
import subprocess
from dataclasses import dataclass, field

from rich.console import Group
from rich.style import Style
from rich.table import Table
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.screen import Screen
from textual.strip import Strip
from textual.widgets import Footer, Static

from . import palette as p
from .git import Conflict, GitError, Repo
from .syntax import highlight
from .tools import TOOL_CSS, path_text, title_bar
from .widgets import CursorList

_CONTEXT = 3


@dataclass
class Block:
    start: int  # line index of <<<<<<<
    end: int  # line index of >>>>>>>
    ours: list[str] = field(default_factory=list)
    theirs: list[str] = field(default_factory=list)
    ours_label: str = ""
    theirs_label: str = ""


def parse_blocks(lines: list[str]) -> list[Block]:
    blocks: list[Block] = []
    index = 0
    while index < len(lines):
        if not lines[index].startswith("<<<<<<<"):
            index += 1
            continue
        block = Block(index, index, ours_label=lines[index][7:].strip())
        section = "ours"
        cursor = index + 1
        closed = False
        while cursor < len(lines):
            line = lines[cursor]
            bare = line.rstrip("\r\n")
            if section == "ours" and line.startswith("|||||||"):
                section = "base"
            elif section in ("ours", "base") and bare == "=======":
                section = "theirs"
            elif section == "theirs" and line.startswith(">>>>>>>"):
                block.theirs_label = line[7:].strip()
                block.end = cursor
                closed = True
                break
            elif section == "ours":
                block.ours.append(line)
            elif section == "theirs":
                block.theirs.append(line)
            cursor += 1
        if not closed:
            break
        blocks.append(block)
        index = cursor + 1
    return blocks


def read_lines(path) -> list[str]:
    return path.read_bytes().decode("utf-8", "surrogateescape").splitlines(keepends=True)


def write_lines(path, lines: list[str]) -> None:
    path.write_bytes("".join(lines).encode("utf-8", "surrogateescape"))


@dataclass
class CFile:
    conflict: Conflict
    blocks: int = 0
    resolved: bool = False


class CFileList(CursorList):
    class Highlighted(Message):
        def __init__(self, item: CFile | None) -> None:
            self.item = item
            super().__init__()

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self.rows: list[CFile] = []
        self.empty_message = "No conflicts"

    def _highlighted(self) -> None:
        self.post_message(self.Highlighted(self.current))

    def _header(self, width: int) -> Strip:
        line = Text(style=Style(bgcolor=p.SURFACE))
        line.append("   FILE", style=Style(color=p.FAINT, bold=True))
        return self._strip(line, width)

    def _row(self, index: int, width: int) -> Strip:
        item = self.rows[index]
        selected = index == self.cursor
        line = Text(style=Style(bgcolor=p.CURSOR if selected else p.SURFACE))
        line.append("▌" if selected else " ", style=p.BLUE if self.has_focus else p.FAINT)
        line.append("✓ " if item.resolved else "! ", style=Style(color=p.GREEN if item.resolved else p.RED, bold=True))
        if item.resolved:
            note = Text("resolved", style=p.GREEN)
        elif item.blocks:
            note = Text(f"{item.blocks} block{'s' if item.blocks != 1 else ''}", style=p.YELLOW)
        else:
            note = Text(item.conflict.describe, style=p.ORANGE)
        room = max(6, width - 3 - note.cell_len - 1)
        line.append_text(self._cell(path_text(item.conflict.path, bold=selected), room))
        line.append(" " * max(0, 3 + room - line.cell_len))
        line.append_text(note)
        return self._strip(line, width)


def _side(lines: list[str], path: str, tint: str) -> Group:
    rows = []
    for line in lines or ["(nothing)\n"]:
        text = Text(style=Style(bgcolor=tint), no_wrap=True, overflow="ellipsis")
        if not lines:
            text.append("(nothing on this side)", style=Style(color=p.FAINT, italic=True))
        else:
            text.append_text(highlight(line.rstrip("\r\n"), path))
        rows.append(text)
    return Group(*rows)


def _button(key: str, label: str, action: str, colour: str) -> Text:
    click = {"@click": action}
    return Text.assemble(
        (f" {key} ", Style(color=p.BG, bgcolor=colour, bold=True, meta=click)),
        (f" {label}  ", Style(color=p.MUTED, meta=click)),
    )


class ConflictScreen(Screen[str | None]):
    """Dismisses with "continue", "abort" or None (just close)."""

    SCOPED_CSS = False
    DEFAULT_CSS = TOOL_CSS + """
    ConflictScreen #explain { height: auto; padding: 0 1; margin-bottom: 1; }
    ConflictScreen #blocks { width: 1fr; padding: 0 1; scrollbar-size-vertical: 1; }
    ConflictScreen .block { height: auto; margin-bottom: 1; }
    """
    BINDINGS = [
        Binding("escape,q", "close", "Close"),
        Binding("o", "keep('ours')", "Keep ours"),
        Binding("t", "keep('theirs')", "Keep theirs"),
        Binding("b", "keep('both')", "Keep both"),
        Binding("O", "whole('ours')", "All ours"),
        Binding("T", "whole('theirs')", "All theirs"),
        Binding("e", "edit", "Editor"),
        Binding("a", "resolved", "Mark resolved"),
        Binding("c", "finish", "Continue"),
        Binding("A", "abort", show=False),
        Binding("right_square_bracket,n", "block(1)", show=False),
        Binding("left_square_bracket,N", "block(-1)", show=False),
    ]

    def __init__(self, repo: Repo, operation: str, head: str) -> None:
        super().__init__(classes="tool")
        self.repo = repo
        self.operation = operation
        self.head = head
        self.block = 0
        self._blocks: list[Block] = []
        self._lines: list[str] = []

    def compose(self) -> ComposeResult:
        yield Static(id="tool-title")
        with Vertical(id="tool-body"):
            yield Static(id="explain")
            with Horizontal():
                yield CFileList(id="cfiles")
                yield VerticalScroll(id="blocks", classes="panel", can_focus=False)
        yield Footer(show_command_palette=False)

    def on_mount(self) -> None:
        self.files = self.query_one(CFileList)
        self.files.add_class("panel", "side-list")
        self.files.border_title = "Conflicted files"
        self.query_one("#blocks").border_title = "Blocks"
        self.files.rows = [CFile(c) for c in self.repo.conflicts()]
        self._count_blocks()
        self.files._place(0)
        self.files.focus()
        self._paint_header()

    def _count_blocks(self) -> None:
        for item in self.files.rows:
            path = self.repo.root / item.conflict.path
            try:
                item.blocks = len(parse_blocks(read_lines(path))) if path.is_file() else 0
            except OSError:
                item.blocks = 0

    def _paint_header(self) -> None:
        left = sum(1 for f in self.files.rows if not f.resolved)
        what = self.operation or "stash"
        title = Text.assemble((f"{what} in progress", Style(color=p.TEXT, bold=True)))
        right = Text(
            "all files resolved · c continues " if not left else f"{left} of {len(self.files.rows)} files left ",
            style=p.GREEN if not left else p.MUTED,
        )
        self.query_one("#tool-title", Static).update(title_bar("CONFLICTS", title, right, colour=p.RED))
        head = self.head or "your checkout"
        sides = {
            "merge": (f"{head}, your branch", "the branch being merged in"),
            "rebase": ("the branch you are rebasing onto", "your commit being replayed"),
            "cherry-pick": (f"{head}, your branch", "the commit being copied in"),
            "revert": (f"{head}, your branch", "the revert"),
        }.get(self.operation, ("your files", "the stash"))
        explain = Text()
        explain.append(" OURS ", style=Style(color=p.BG, bgcolor=p.BLUE, bold=True))
        explain.append(f" {sides[0]}    ", style=p.MUTED)
        explain.append(" THEIRS ", style=Style(color=p.BG, bgcolor=p.PURPLE, bold=True))
        explain.append(f" {sides[1]}", style=p.MUTED)
        explain.append("\nPick a side for each block (o t b), or a whole file (O T). A file is staged once no block is left.", style=p.FAINT)
        self.query_one("#explain", Static).update(explain)

    # ------------------------------------------------------------ display

    def on_cfile_list_highlighted(self, event: CFileList.Highlighted) -> None:
        self.block = 0
        self._show()

    def _show(self) -> None:
        holder = self.query_one("#blocks", VerticalScroll)
        holder.remove_children()
        item = self.files.current
        self._blocks, self._lines = [], []
        if item is None:
            holder.mount(Static(Text("No conflicts left", style=p.GREEN)))
            return
        path = self.repo.root / item.conflict.path
        holder.border_title = item.conflict.path
        if item.resolved:
            holder.mount(Static(Text("✓ Resolved and staged", style=Style(color=p.GREEN, bold=True))))
            return
        if path.is_file():
            try:
                self._lines = read_lines(path)
            except OSError:
                self._lines = []
            self._blocks = parse_blocks(self._lines)
        if not self._blocks:
            note = Text()
            note.append(f"{item.conflict.describe}\n\n", style=Style(color=p.ORANGE, bold=True))
            if path.is_file():
                note.append("No conflict markers are left in this file.\n", style=p.MUTED)
                note.append("a", style=p.BLUE)
                note.append(" marks it resolved as it is now, or pick a whole side:\n\n", style=p.MUTED)
            else:
                note.append("There is no text to merge here. Pick a whole side:\n\n", style=p.MUTED)
            note.append_text(_button("O", "Keep ours", "screen.whole('ours')", p.BLUE))
            note.append_text(_button("T", "Keep theirs", "screen.whole('theirs')", p.PURPLE))
            static = Static(note)
            static.auto_links = False
            holder.mount(static)
            return
        self.block = max(0, min(self.block, len(self._blocks) - 1))
        for number, block in enumerate(self._blocks):
            static = Static(self._render_block(number, block, item.conflict.path), classes="block")
            static.auto_links = False
            holder.mount(static)
        self.call_after_refresh(self._scroll_to_block)

    def _scroll_to_block(self) -> None:
        widgets = list(self.query(".block"))
        if 0 <= self.block < len(widgets):
            self.query_one("#blocks", VerticalScroll).scroll_to_widget(widgets[self.block], animate=False, top=True)

    def _render_block(self, number: int, block: Block, path: str) -> Group:
        current = number == self.block
        header = Text()
        header.append("▌ " if current else "  ", style=p.BLUE)
        header.append(f"Conflict {number + 1} of {len(self._blocks)}", style=Style(color=p.TEXT if current else p.MUTED, bold=True))
        header.append(f"  · line {block.start + 1}", style=p.FAINT)
        parts = [header]
        before = self._lines[max(0, block.start - _CONTEXT) : block.start]
        for line in before:
            parts.append(Text.assemble(("  ", ""), highlight(line.rstrip("\r\n"), path)).copy())
            parts[-1].stylize(Style(dim=True))
        table = Table.grid(expand=True, padding=(0, 1))
        table.add_column(ratio=1)
        table.add_column(ratio=1)
        ours = Text(f" OURS · {block.ours_label or 'HEAD'} ", style=Style(color=p.BG, bgcolor=p.BLUE, bold=True), no_wrap=True, overflow="ellipsis")
        theirs = Text(f" THEIRS · {block.theirs_label or 'incoming'} ", style=Style(color=p.BG, bgcolor=p.PURPLE, bold=True), no_wrap=True, overflow="ellipsis")
        table.add_row(ours, theirs)
        table.add_row(
            _side(block.ours, path, p.blend(p.BLUE, p.SURFACE, 0.12)),
            _side(block.theirs, path, p.blend(p.PURPLE, p.SURFACE, 0.12)),
        )
        parts.append(table)
        after = self._lines[block.end + 1 : block.end + 1 + _CONTEXT]
        for line in after:
            parts.append(Text.assemble(("  ", ""), highlight(line.rstrip("\r\n"), path)).copy())
            parts[-1].stylize(Style(dim=True))
        if current:
            buttons = Text("  ")
            buttons.append_text(_button("o", "Keep ours", "screen.keep('ours')", p.BLUE))
            buttons.append_text(_button("t", "Keep theirs", "screen.keep('theirs')", p.PURPLE))
            buttons.append_text(_button("b", "Keep both", "screen.keep('both')", p.CYAN))
            parts.append(buttons)
        return Group(*parts)

    # ------------------------------------------------------------ actions

    def action_block(self, step: int) -> None:
        if not self._blocks:
            return
        self.block = (self.block + step) % len(self._blocks)
        self._show()

    def action_keep(self, side: str) -> None:
        item = self.files.current
        if item is None or item.resolved or not self._blocks:
            return
        block = self._blocks[self.block]
        chosen = {"ours": block.ours, "theirs": block.theirs, "both": block.ours + block.theirs}[side]
        lines = self._lines[: block.start] + chosen + self._lines[block.end + 1 :]
        path = self.repo.root / item.conflict.path
        try:
            write_lines(path, lines)
        except OSError as error:
            self.notify(str(error), severity="error", markup=False)
            return
        item.blocks = len(parse_blocks(lines))
        if not item.blocks:
            self._stage(item)
        self.files.refresh()
        self._paint_header()
        self._show()

    def _stage(self, item: CFile) -> None:
        try:
            self.repo.mark_resolved(item.conflict.path)
        except GitError as error:
            self.notify(str(error), severity="error", markup=False)
            return
        item.resolved = True
        self.notify(f"{item.conflict.path} resolved", markup=False)
        self._next_open()

    def _next_open(self) -> None:
        rows = self.files.rows
        index = next((i for i, f in enumerate(rows) if not f.resolved), None)
        if index is not None:
            self.files._set_cursor(index)
        self._show()

    def action_whole(self, side: str) -> None:
        item = self.files.current
        if item is None or item.resolved:
            return
        try:
            self.repo.take_side(item.conflict, side)
        except GitError as error:
            self.notify(str(error), severity="error", markup=False)
            return
        item.resolved = True
        item.blocks = 0
        self.notify(f"{item.conflict.path}: kept {side}", markup=False)
        self.files.refresh()
        self._paint_header()
        self._next_open()

    def action_resolved(self) -> None:
        item = self.files.current
        if item is None or item.resolved:
            return
        if self._blocks:
            self.notify("This file still has conflict markers · pick a side first (or e to edit)", severity="warning")
            return
        self._stage(item)
        self.files.refresh()
        self._paint_header()

    def action_edit(self) -> None:
        item = self.files.current
        if item is None:
            return
        editor = os.environ.get("GIT_EDITOR") or os.environ.get("VISUAL") or os.environ.get("EDITOR")
        if not editor:
            editor = self.repo.git("var", "GIT_EDITOR", check=False).strip() or ("notepad" if os.name == "nt" else "vi")
        path = str(self.repo.root / item.conflict.path)
        command = f'{editor} "{path}"' if os.name == "nt" else f"{editor} {shlex.quote(path)}"
        try:
            with self.app.suspend():
                subprocess.call(command, shell=True, cwd=self.repo.root)
        except Exception as error:  # suspend is not possible everywhere (web, some terminals)
            self.notify(f"Could not open an editor: {error}", severity="error", markup=False)
            return
        self._count_blocks()
        self.files.refresh()
        self._show()

    def action_finish(self) -> None:
        left = [f.conflict.path for f in self.files.rows if not f.resolved]
        if left:
            self.notify(f"Still to resolve: {', '.join(left[:3])}", severity="warning", markup=False)
            return
        if not self.operation:
            self.dismiss(None)
            return
        self.dismiss("continue")

    def action_abort(self) -> None:
        self.dismiss("abort")

    def action_close(self) -> None:
        self.dismiss(None)

"""Shared look for the full-screen tools: diff, blame, history editor, conflicts."""

from __future__ import annotations

from rich.style import Style
from rich.table import Table
from rich.text import Text

from . import palette as p

TOOL_CSS = """
.tool {
    background: $background;
    layout: vertical;
}
.tool #tool-title {
    height: 1;
    background: $panel;
}
.tool #tool-body {
    height: 1fr;
    padding: 1 1 0 1;
}
.tool .panel {
    background: $surface;
    border: round $mogit-border;
    border-title-color: $mogit-muted;
    border-subtitle-color: $mogit-faint;
}
.tool .panel:focus-within, .tool .panel:focus {
    border: round $primary;
}
.tool .side-list {
    width: 36%;
    max-width: 56;
    min-width: 24;
    margin-right: 1;
}
"""


def title_bar(chip: str, title: Text | str, right: Text | str | None = None, *, colour: str = "") -> Table:
    left = Text(no_wrap=True, overflow="ellipsis")
    left.append(f" {chip} ", style=Style(color=p.BG, bgcolor=colour or p.BLUE, bold=True))
    left.append("  ")
    left.append_text(title if isinstance(title, Text) else Text(title, style=Style(color=p.TEXT, bold=True)))
    grid = Table.grid(expand=True)
    grid.add_column(ratio=1, no_wrap=True, overflow="ellipsis")
    grid.add_column(justify="right", no_wrap=True)
    if right is None:
        right = Text()
    grid.add_row(left, right if isinstance(right, Text) else Text(right, style=p.MUTED))
    return grid


def path_text(path: str, *, bold: bool = True) -> Text:
    """A file path with the folder dimmed and the file name bright."""
    split = path.rfind("/") + 1
    text = Text(no_wrap=True, overflow="ellipsis")
    if split:
        text.append(path[:split], style=p.MUTED)
    text.append(path[split:], style=Style(color=p.TEXT, bold=bold))
    return text


STATUS_COLOURS = {"A": "GREEN", "D": "RED", "M": "YELLOW", "R": "CYAN", "C": "CYAN", "T": "YELLOW", "U": "RED"}


def status_colour(status: str) -> str:
    return getattr(p, STATUS_COLOURS.get(status, "MUTED"))


def stat_text(insertions: int | None, deletions: int | None) -> Text:
    text = Text(no_wrap=True)
    if insertions is None:
        text.append("binary", style=p.FAINT)
        return text
    if insertions:
        text.append(f"+{insertions}", style=p.GREEN)
    if deletions:
        text.append(f" -{deletions}" if insertions else f"-{deletions}", style=p.RED)
    return text

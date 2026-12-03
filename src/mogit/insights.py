"""Branch insights: every local branch's age, sync and unmerged work in one table."""

from __future__ import annotations

import time

from rich.style import Style
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.message import Message
from textual.screen import ModalScreen
from textual.strip import Strip
from textual.widgets import Static

from . import palette as p
from .git import Branch, RepoState, relative_time
from .render import sync_text
from .screens import _MODAL_CSS, _hints
from .widgets import CursorList

STALE_DAYS = 30
SORTS = ("age", "name", "unmerged", "behind")


def _days(branch: Branch) -> float:
    return (time.time() - branch.timestamp) / 86400 if branch.timestamp else 0.0


class StatsList(CursorList):
    class Chosen(Message):
        def __init__(self, branch: Branch) -> None:
            self.branch = branch
            super().__init__()

    def __init__(self, base: str, pins: set[str], *, id: str | None = None) -> None:
        super().__init__(id=id)
        self.rows: list[Branch] = []
        self.base = base
        self.pins = pins
        self.oldest = 1.0

    def _chosen(self, row: Branch) -> None:
        self.post_message(self.Chosen(row))

    def _columns(self, width: int) -> tuple[int, int, int, int, int]:
        sync, base, age, bar = 14, 12, 6, 18
        name = max(10, width - 3 - sync - base - age - bar)
        return name, sync, base, age, bar

    def _header(self, width: int) -> Strip:
        name, sync, base, age, bar = self._columns(width)
        style = Style(color=p.FAINT, bold=True)
        line = Text(style=Style(bgcolor=p.SURFACE))
        line.append("   ")
        line.append_text(self._cell(Text("BRANCH", style=style), name))
        line.append_text(self._cell(Text("UPSTREAM", style=style), sync))
        vs = f"VS {self.base.rsplit('/', 1)[-1].upper()}" if self.base else "VS BASE"
        line.append_text(self._cell(Text(vs, style=style), base))
        line.append_text(self._cell(Text("LAST", style=style), age, "right"))
        line.append_text(self._cell(Text("  QUIET FOR", style=style), bar))
        return self._strip(line, width)

    def _row(self, index: int, width: int) -> Strip:
        branch = self.rows[index]
        selected = index == self.cursor
        name, sync, base, age, bar = self._columns(width)
        line = Text(style=Style(bgcolor=p.CURSOR if selected else p.SURFACE))
        line.append("▌" if selected else " ", style=p.BLUE)
        line.append("★" if branch.name in self.pins else "●" if branch.is_current else " ", style=p.YELLOW if branch.name in self.pins else p.GREEN)
        line.append(" ")
        label = Text(branch.name, style=Style(color=p.GREEN if branch.is_current else p.TEXT, bold=selected or branch.is_current))
        days = _days(branch)
        if branch.merged:
            label.append("  merged", style=p.PURPLE)
        elif branch.upstream_gone:
            label.append("  gone", style=p.RED)
        elif days >= STALE_DAYS and not branch.is_base:
            label.append("  stale", style=p.ORANGE)
        line.append_text(self._cell(label, name))
        line.append_text(self._cell(sync_text(branch), sync))
        work = Text()
        if branch.is_base:
            work.append("base", style=p.BLUE)
        elif branch.base_ahead is not None:
            work.append(f"+{branch.base_ahead}", style=p.GREEN if branch.base_ahead else p.FAINT)
            work.append(f" -{branch.base_behind or 0}", style=p.ORANGE if branch.base_behind else p.FAINT)
        line.append_text(self._cell(work, base))
        line.append_text(self._cell(Text(relative_time(branch.timestamp), style=p.MUTED), age, "right"))
        filled = max(1, round((bar - 3) * min(1.0, days / max(1.0, self.oldest)))) if days > 0 else 0
        colour = p.GREEN if days < 7 else p.YELLOW if days < STALE_DAYS else p.ORANGE if days < 90 else p.RED
        meter = Text("  ")
        meter.append("━" * filled, style=colour)
        meter.append("─" * max(0, bar - 3 - filled), style=p.BORDER)
        line.append_text(self._cell(meter, bar))
        return self._strip(line, width)


class StatsScreen(ModalScreen[str | None]):
    """Dismisses with a branch name to jump to, or None."""

    DEFAULT_CSS = _MODAL_CSS + """
    StatsScreen .dialog { width: 124; max-width: 96%; height: 88%; }
    StatsScreen #cards { height: auto; }
    StatsScreen StatsList { height: 1fr; margin-top: 1; }
    """
    BINDINGS = [
        Binding("escape,q,I", "cancel", show=False),
        Binding("s", "sort", show=False),
        Binding("enter", "choose", show=False),
    ]

    def __init__(self, state: RepoState, pins: set[str]) -> None:
        super().__init__()
        self.state = state
        self.pins = pins
        self.sort = "age"

    def compose(self) -> ComposeResult:
        dialog = Vertical(
            Static(id="cards"),
            StatsList(self.state.base, self.pins, id="stats"),
            Static(_hints(("enter", "Go to branch"), ("s", "Sort"), ("esc", "Close")), classes="hints"),
            classes="dialog",
        )
        dialog.border_title = "Branch insights"
        yield dialog

    def on_mount(self) -> None:
        self.table = self.query_one(StatsList)
        branches = self.state.local
        self.table.oldest = max((_days(b) for b in branches), default=1.0)
        self._paint_cards()
        self._sort()
        self.table.focus()

    def _paint_cards(self) -> None:
        local = self.state.local
        on_remote = {b.leaf for b in self.state.remote}
        cards = [
            (str(len(local)), "branches", p.BLUE),
            (str(sum(1 for b in local if b.merged)), "merged · safe to delete", p.PURPLE),
            (str(sum(1 for b in local if b.upstream_gone)), "remote gone", p.RED),
            (str(sum(1 for b in local if b.ahead or b.no_remote(on_remote))), "with unpushed work", p.CYAN),
            (str(sum(1 for b in local if b.behind)), "behind upstream", p.ORANGE),
            (str(sum(1 for b in local if _days(b) >= STALE_DAYS and not b.is_base)), f"quiet {STALE_DAYS}+ days", p.YELLOW),
        ]
        text = Text()
        for index, (value, label, colour) in enumerate(cards):
            if index:
                text.append("   ")
            text.append(f" {value} ", style=Style(color=p.BG, bgcolor=colour, bold=True))
            text.append(f" {label}", style=p.MUTED)
        oldest = min(local, key=lambda b: b.timestamp or time.time(), default=None)
        if oldest is not None and oldest.timestamp:
            text.append("\n\nOldest: ", style=p.FAINT)
            text.append(oldest.name, style=p.TEXT)
            text.append(f", last touched {relative_time(oldest.timestamp, long=True)}", style=p.FAINT)
        self.query_one("#cards", Static).update(text)

    def _sort(self) -> None:
        rows = list(self.state.local)
        if self.sort == "name":
            rows.sort(key=lambda b: b.name.lower())
        elif self.sort == "unmerged":
            rows.sort(key=lambda b: -(b.base_ahead or 0))
        elif self.sort == "behind":
            rows.sort(key=lambda b: -((b.behind or 0) + (b.base_behind or 0)))
        else:
            rows.sort(key=lambda b: b.timestamp)
        self.table.rows = rows
        self.table._place(0)
        self.query_one(".dialog").border_subtitle = f"sorted by {'oldest first' if self.sort == 'age' else self.sort}"

    def action_sort(self) -> None:
        self.sort = SORTS[(SORTS.index(self.sort) + 1) % len(SORTS)]
        self._sort()

    def action_choose(self) -> None:
        if self.table.current is not None:
            self.dismiss(self.table.current.name)

    def on_stats_list_chosen(self, event: StatsList.Chosen) -> None:
        self.dismiss(event.branch.name)

    def action_cancel(self) -> None:
        self.dismiss(None)

"""Amend the last commit: edit its message and pick which files go in or come out."""

from __future__ import annotations

from dataclasses import dataclass

from rich.style import Style
from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.strip import Strip
from textual.widgets import Static, TextArea

from . import palette as p
from .git import GitError, Repo
from .screens import _MODAL_CSS, _hints
from .tools import path_text, stat_text, status_colour
from .widgets import CursorList

_GROUPS = {
    "commit": ("in the commit", "uncheck to take it out (your edits stay on disk)"),
    "staged": ("staged", "check to put it in"),
    "changed": ("changed", "check to put it in"),
    "untracked": ("new file", "check to put it in"),
}


@dataclass
class AmendFile:
    path: str
    group: str
    status: str
    checked: bool
    stat: Text | None = None


@dataclass
class AmendPlan:
    message: str
    add: list[str]
    unstage: list[str]
    drop: list[str]


class FileChecks(CursorList):
    BINDINGS = [Binding("space,x", "toggle", "Toggle", show=False)]

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self.rows: list[AmendFile] = []
        self.empty_message = "Loading…"

    def _chosen(self, row: AmendFile) -> None:
        self.action_toggle()

    def action_toggle(self) -> None:
        row = self.current
        if row is not None:
            row.checked = not row.checked
            self.refresh()
            self.screen.files_changed()  # type: ignore[attr-defined]

    def _header(self, width: int) -> Strip:
        style = Style(color=p.FAINT, bold=True)
        line = Text(style=Style(bgcolor=p.SURFACE))
        line.append("      ")
        line.append_text(self._cell(Text("FILE", style=style), max(8, width - 6 - 15)))
        line.append_text(self._cell(Text("NOW", style=style), 15))
        return self._strip(line, width)

    def _row(self, index: int, width: int) -> Strip:
        row = self.rows[index]
        selected = index == self.cursor
        line = Text(style=Style(bgcolor=p.CURSOR if selected else p.SURFACE))
        line.append("▌" if selected else " ", style=p.BLUE if self.has_focus else p.FAINT)
        line.append("[✓] " if row.checked else "[ ] ", style=Style(color=p.GREEN if row.checked else p.FAINT, bold=True))
        line.append(row.status, style=Style(color=status_colour(row.status), bold=True))
        line.append(" ")
        name = path_text(row.path, bold=False)
        if row.stat is not None:
            name.append("  ")
            name.append_text(row.stat)
        line.append_text(self._cell(name, max(8, width - 7 - 15)))
        label, _ = _GROUPS[row.group]
        line.append_text(self._cell(Text(label, style=p.MUTED if row.group == "commit" else p.FAINT), 15))
        return self._strip(line, width)


class AmendScreen(ModalScreen[AmendPlan | None]):
    DEFAULT_CSS = _MODAL_CSS + """
    AmendScreen .dialog { width: 100; height: 88%; }
    AmendScreen #warning { height: auto; }
    AmendScreen TextArea { height: 8; margin-top: 1; background: $surface; border: tall $surface; }
    AmendScreen TextArea:focus { border: tall $primary; }
    AmendScreen FileChecks { height: 1fr; margin-top: 1; }
    AmendScreen #summary { height: 1; margin-top: 1; }
    """
    BINDINGS = [
        Binding("escape", "cancel", show=False),
        Binding("ctrl+s", "apply", show=False, priority=True),
    ]

    def __init__(self, repo: Repo) -> None:
        super().__init__()
        self.repo = repo
        self._original = ""

    def compose(self) -> ComposeResult:
        dialog = Vertical(
            Static(id="warning"),
            TextArea(id="message", soft_wrap=True, show_line_numbers=False),
            FileChecks(id="checks"),
            Static(id="summary"),
            Static(
                _hints(("ctrl+s", "Amend"), ("space", "Toggle file"), ("tab", "Message ↔ files"), ("esc", "Cancel")),
                classes="hints",
            ),
            classes="dialog",
        )
        dialog.border_title = "Amend the last commit"
        yield dialog

    def on_mount(self) -> None:
        self.checks = self.query_one(FileChecks)
        self.query_one("#warning", Static).update(Text("Reading the last commit…", style=p.FAINT))
        self._load()

    @work(thread=True)
    def _load(self) -> None:
        repo = self.repo
        try:
            message = repo.head_message()
            committed = repo.head_files()
            status = repo.status_files()
            pushed = repo.head_pushed()
        except GitError as error:
            self.app.call_from_thread(self._failed, str(error))
            return
        self.app.call_from_thread(self._loaded, message, committed, status, pushed)

    def _failed(self, problem: str) -> None:
        self.notify(problem, severity="error", markup=False)
        self.dismiss(None)

    def _loaded(self, message, committed, status, pushed) -> None:
        self._original = message
        rows = [
            AmendFile(c.path, "commit", c.status, True, stat_text(c.insertions, c.deletions)) for c in committed
        ]
        for item in status:
            if item.untracked:
                rows.append(AmendFile(item.path, "untracked", "A", False))
                continue
            if item.staged:
                rows.append(AmendFile(item.path, "staged", item.index, True))
            if item.worktree not in (" ", "?", "!"):
                rows.append(AmendFile(item.path, "changed", item.worktree, False))
        self.checks.rows = rows
        self.checks.empty_message = "No files"
        self.checks._place(0)
        area = self.query_one(TextArea)
        area.text = message
        area.focus()
        warning = self.query_one("#warning", Static)
        if pushed:
            where = ", ".join(pushed[:3])
            warning.update(
                Text.assemble(
                    ("! Already pushed to ", Style(color=p.YELLOW, bold=True)), (where, p.TEXT),
                    (" · amending rewrites it, and you will need to force-push", p.YELLOW),
                )
            )
        else:
            warning.update(Text("Not pushed yet · safe to amend", style=p.GREEN))
        self.files_changed()

    def files_changed(self) -> None:
        rows = self.checks.rows
        out = sum(1 for r in rows if r.group == "commit" and not r.checked)
        added = sum(1 for r in rows if r.group != "commit" and r.checked)
        text = Text(no_wrap=True)
        if not out and not added:
            text.append("Files stay as they are", style=p.MUTED)
        if added:
            text.append(f"+ {added} file{'s' if added != 1 else ''} go in", style=p.GREEN)
        if out:
            text.append("   " if added else "")
            text.append(f"− {out} file{'s' if out != 1 else ''} come out", style=p.ORANGE)
        self.query_one("#summary", Static).update(text)

    def action_apply(self) -> None:
        message = self.query_one(TextArea).text.strip()
        if not message:
            self.notify("The commit needs a message", severity="warning")
            return
        rows = self.checks.rows
        plan = AmendPlan(
            message=message,
            add=[r.path for r in rows if r.group in ("changed", "untracked") and r.checked],
            unstage=[r.path for r in rows if r.group == "staged" and not r.checked],
            drop=[r.path for r in rows if r.group == "commit" and not r.checked],
        )
        if message == self._original.strip() and not (plan.add or plan.drop) and not any(
            r.group == "staged" and r.checked for r in rows
        ):
            self.notify("Nothing to change", severity="warning")
            return
        self.dismiss(plan)

    def action_cancel(self) -> None:
        self.dismiss(None)

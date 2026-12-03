"""Edit history: reorder, squash, reword or drop the commits on your branch, visually."""

from __future__ import annotations

from dataclasses import dataclass

from rich.style import Style
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen, Screen
from textual.strip import Strip
from textual.widgets import Footer, Static, TextArea

from . import palette as p
from .git import GraphCommit, Repo, relative_time
from .screens import _MODAL_CSS, _hints
from .tools import TOOL_CSS, title_bar
from .widgets import CursorList

ACTIONS = {
    "pick": ("pick", "BLUE", "keep it"),
    "squash": ("squash", "PURPLE", "fold into the one above, keep both messages"),
    "fixup": ("fixup", "CYAN", "fold into the one above, drop its message"),
    "drop": ("drop", "RED", "remove it"),
}


@dataclass
class Step:
    commit: GraphCommit
    action: str = "pick"
    message: str | None = None  # a new message, None keeps the old one


class MessageScreen(ModalScreen[str | None]):
    """Edit a (multi-line) commit message."""

    DEFAULT_CSS = _MODAL_CSS + """
    MessageScreen .dialog { width: 90; }
    MessageScreen TextArea { height: 10; background: $surface; border: tall $primary; }
    """
    BINDINGS = [Binding("escape", "cancel", show=False), Binding("ctrl+s", "save", show=False, priority=True)]

    def __init__(self, title: str, text: str) -> None:
        super().__init__()
        self._title = title
        self._text = text

    def compose(self) -> ComposeResult:
        dialog = Vertical(
            TextArea(self._text, soft_wrap=True, id="text"),
            Static(_hints(("ctrl+s", "Save"), ("esc", "Cancel")), classes="hints"),
            classes="dialog",
        )
        dialog.border_title = self._title
        yield dialog

    def on_mount(self) -> None:
        self.query_one(TextArea).focus()

    def action_save(self) -> None:
        text = self.query_one(TextArea).text.strip()
        if not text:
            self.notify("A commit message can't be empty", severity="warning")
            return
        self.dismiss(text)

    def action_cancel(self) -> None:
        self.dismiss(None)


class StepList(CursorList):
    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self.rows: list[Step] = []
        self.empty_message = "No commits to edit"

    def _header(self, width: int) -> Strip:
        style = Style(color=p.FAINT, bold=True)
        line = Text(style=Style(bgcolor=p.SURFACE))
        line.append("  ")
        line.append_text(self._cell(Text("DO", style=style), 9))
        line.append_text(self._cell(Text("ID", style=style), 9))
        line.append_text(self._cell(Text("COMMIT  (oldest at the top, applied top to bottom)", style=style), max(8, width - 2 - 9 - 9 - 12 - 5)))
        line.append_text(self._cell(Text("AUTHOR", style=style), 12))
        line.append_text(self._cell(Text("AGE", style=style), 5, "right"))
        return self._strip(line, width)

    def _row(self, index: int, width: int) -> Strip:
        step = self.rows[index]
        selected = index == self.cursor
        line = Text(style=Style(bgcolor=p.CURSOR if selected else p.SURFACE))
        line.append("▌ " if selected else "  ", style=p.BLUE if self.has_focus else p.FAINT)
        label, colour_name, _ = ACTIONS[step.action]
        colour = getattr(p, colour_name)
        if step.action == "pick" and step.message is None:
            chip = Text(f" {label:<6} ", style=Style(color=colour, bgcolor=p.BLUE_TINT, bold=True))
        else:
            shown, fill = ("reword", p.YELLOW) if step.action == "pick" else (label, colour)
            chip = Text(f" {shown:<6} ", style=Style(color=p.BG, bgcolor=fill, bold=True))
        line.append_text(self._cell(chip, 9))
        dropped = step.action == "drop"
        line.append_text(self._cell(Text(step.commit.short, style=p.FAINT if dropped else p.BLUE), 9))
        subject = Text()
        if step.action in ("squash", "fixup"):
            subject.append("↳ ", style=colour)
        text = (step.message or step.commit.subject).splitlines()[0]
        style = Style(color=p.FAINT, strike=True) if dropped else Style(color=p.TEXT, bold=selected)
        if step.message is not None and not dropped:
            subject.append("✎ ", style=p.YELLOW)
        subject.append(text, style=style)
        line.append_text(self._cell(subject, max(8, width - 2 - 9 - 9 - 12 - 5)))
        line.append_text(self._cell(Text(step.commit.author.split(" ")[0], style=p.MUTED), 12))
        line.append_text(self._cell(Text(relative_time(step.commit.timestamp), style=p.FAINT), 5, "right"))
        return self._strip(line, width)


class RebaseScreen(Screen[list[tuple[str, str, str | None]] | None]):
    """Dismisses with the plan: (action, sha, new message or None), oldest first."""

    SCOPED_CSS = False
    DEFAULT_CSS = TOOL_CSS + """
    RebaseScreen StepList { height: 1fr; }
    RebaseScreen #explain { height: auto; padding: 0 1; margin-bottom: 1; }
    """
    BINDINGS = [
        Binding("escape,q", "cancel", "Cancel"),
        Binding("enter", "run", "Rewrite"),
        Binding("p", "set('pick')", "Pick"),
        Binding("s", "set('squash')", "Squash"),
        Binding("f", "set('fixup')", "Fixup"),
        Binding("d", "set('drop')", "Drop"),
        Binding("r,e", "reword", "Reword"),
        Binding("K,alt+up,shift+up", "shift(-1)", "Move up", key_display="K"),
        Binding("J,alt+down,shift+down", "shift(1)", "Move down", key_display="J"),
        Binding("u", "reset", "Reset"),
    ]

    def __init__(
        self, repo: Repo, commits: list[GraphCommit], *, base_label: str, branch: str, pushed: list[str]
    ) -> None:
        super().__init__(classes="tool")
        self.repo = repo
        self._commits = commits
        self._base_label = base_label
        self._branch = branch
        self._pushed = pushed

    def compose(self) -> ComposeResult:
        yield Static(id="tool-title")
        with Vertical(id="tool-body"):
            yield Static(id="explain")
            yield StepList(id="steps")
        yield Footer(show_command_palette=False)

    def on_mount(self) -> None:
        self.steps = self.query_one(StepList)
        self.steps.add_class("panel")
        self.steps.border_title = "Commits"
        self.action_reset()
        self.steps.focus()

    def _paint(self) -> None:
        rows = self.steps.rows
        changed = sum(
            1 for i, s in enumerate(rows) if s.action != "pick" or s.message is not None or s.commit is not self._commits[i]
        )
        right = Text(f"{len(rows)} commits · {changed} changed ", style=p.MUTED)
        title = Text.assemble(
            ("Edit history of ", p.MUTED), (self._branch, Style(color=p.TEXT, bold=True)),
            (" after ", p.MUTED), (self._base_label, p.BLUE),
        )
        self.query_one("#tool-title", Static).update(title_bar("HISTORY", title, right, colour=p.PURPLE))
        explain = Text()
        for key, (label, colour_name, what) in ACTIONS.items():
            explain.append(f" {key[0]} ", style=Style(color=p.BG, bgcolor=getattr(p, colour_name), bold=True))
            explain.append(f" {label}: {what}   ", style=p.MUTED)
        explain.append(" r ", style=Style(color=p.BG, bgcolor=p.YELLOW, bold=True))
        explain.append(" new message   ", style=p.MUTED)
        explain.append(" J K ", style=Style(color=p.TEXT, bgcolor=p.BORDER, bold=True))
        explain.append(" reorder", style=p.MUTED)
        if self._pushed:
            explain.append("\n! Some of these commits are already on ", style=Style(color=p.YELLOW, bold=True))
            explain.append(", ".join(self._pushed[:3]), style=p.TEXT)
            explain.append(" · rewriting them means a force-push", style=p.YELLOW)
        problem = self._problem()
        if problem:
            explain.append(f"\n✕ {problem}", style=Style(color=p.RED, bold=True))
        self.query_one("#explain", Static).update(explain)
        self.steps.border_subtitle = "enter rewrites · esc leaves everything as it is"

    def _problem(self) -> str:
        kept = [s for s in self.steps.rows if s.action != "drop"]
        if kept and kept[0].action in ("squash", "fixup"):
            return "The first kept commit can't be squashed: there is nothing above it to fold into"
        return ""

    def action_set(self, action: str) -> None:
        step = self.steps.current
        if step is None:
            return
        step.action = "pick" if step.action == action and action != "pick" else action
        self.steps.refresh()
        self._paint()
        self.steps.action_move(1)

    def action_reword(self) -> None:
        step = self.steps.current
        if step is None or step.action == "drop":
            return

        original = self.repo.git("log", "-1", "--format=%B", step.commit.sha, "--", check=False).strip()

        def answered(text: str | None) -> None:
            if text is not None:
                step.message = None if text.strip() == original else text
                self.steps.refresh()
                self._paint()

        title = f"New message for {step.commit.short}"
        self.app.push_screen(MessageScreen(title, step.message or original or step.commit.subject), answered)

    def action_shift(self, step: int) -> None:
        rows, index = self.steps.rows, self.steps.cursor
        target = index + step
        if not rows or not 0 <= target < len(rows):
            return
        rows[index], rows[target] = rows[target], rows[index]
        self.steps.cursor = target
        self.steps._ensure_visible()
        self.steps.refresh()
        self._paint()

    def action_reset(self) -> None:
        self.steps.rows = [Step(commit) for commit in self._commits]
        self.steps._place(self.steps.cursor)
        self._paint()

    def action_run(self) -> None:
        problem = self._problem()
        if problem:
            self.notify(problem, severity="error")
            return
        rows = self.steps.rows
        untouched = all(
            s.action == "pick" and s.message is None and s.commit is self._commits[i] for i, s in enumerate(rows)
        )
        if untouched:
            self.notify("Nothing changed yet · p s f d r and J K edit the list", severity="warning")
            return
        self.dismiss([(s.action, s.commit.sha, s.message) for s in rows])

    def action_cancel(self) -> None:
        self.dismiss(None)

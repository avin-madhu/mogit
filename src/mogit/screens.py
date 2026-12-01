"""Modal dialogs: confirm, text prompt, help."""

from __future__ import annotations

from typing import Callable

from rich.console import Group, RenderableType
from rich.style import Style
from rich.table import Table
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, Static

from . import palette as p

_MODAL_CSS = """
ConfirmScreen, PromptScreen, HelpScreen {
    align: center middle;
    background: $background 70%;
}
.dialog {
    width: 68;
    max-width: 92%;
    height: auto;
    max-height: 90%;
    padding: 1 2;
    background: $panel;
    border: round $primary;
    border-title-color: $primary;
    border-title-style: bold;
}
.dialog.-danger {
    border: round $error;
    border-title-color: $error;
}
.dialog .hints {
    margin-top: 1;
}
.dialog Input {
    margin-top: 1;
    background: $surface;
    border: tall $surface;
}
.dialog Input:focus {
    border: tall $primary;
}
.dialog .problem {
    color: $error;
    height: 1;
}
"""


def _hints(*pairs: tuple[str, str], danger: bool = False) -> Text:
    text = Text()
    for index, (key, label) in enumerate(pairs):
        if index:
            text.append("    ")
        if index:
            key_style = Style(color=p.TEXT, bgcolor=p.BORDER, bold=True)
        else:
            key_style = Style(color=p.BG, bgcolor=p.RED if danger else p.BLUE, bold=True)
        text.append(f" {key} ", style=key_style)
        text.append(f" {label}", style=p.TEXT if index == 0 else p.MUTED)
    return text


class ConfirmScreen(ModalScreen[bool]):
    DEFAULT_CSS = _MODAL_CSS
    BINDINGS = [
        Binding("y,enter", "answer(True)", show=False),
        Binding("n,escape,q", "answer(False)", show=False),
    ]

    def __init__(
        self,
        title: str,
        body: RenderableType,
        *,
        confirm: str = "Confirm",
        danger: bool = False,
    ) -> None:
        super().__init__()
        self._title = title
        self._body = body
        self._confirm = confirm
        self._danger = danger

    def compose(self) -> ComposeResult:
        dialog = Vertical(
            Static(self._body),
            Static(
                _hints(("y", self._confirm), ("n", "Cancel"), danger=self._danger),
                classes="hints",
            ),
            classes="dialog -danger" if self._danger else "dialog",
        )
        dialog.border_title = self._title
        yield dialog

    def action_answer(self, value: bool) -> None:
        self.dismiss(value)


class PromptScreen(ModalScreen[str | None]):
    DEFAULT_CSS = _MODAL_CSS
    BINDINGS = [Binding("escape", "cancel", show=False)]

    def __init__(
        self,
        title: str,
        body: RenderableType,
        *,
        value: str = "",
        placeholder: str = "",
        validate: Callable[[str], str | None] | None = None,
        confirm: str = "Create",
    ) -> None:
        super().__init__()
        self._title = title
        self._body = body
        self._value = value
        self._placeholder = placeholder
        self._validate = validate
        self._confirm = confirm

    def compose(self) -> ComposeResult:
        dialog = Vertical(
            Static(self._body),
            Input(value=self._value, placeholder=self._placeholder, select_on_focus=False),
            Static("", classes="problem"),
            Static(_hints(("enter", self._confirm), ("esc", "Cancel"))),
            classes="dialog",
        )
        dialog.border_title = self._title
        yield dialog

    def on_mount(self) -> None:
        self.query_one(Input).focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        self.query_one(".problem", Static).update("")

    def on_input_submitted(self, event: Input.Submitted) -> None:
        value = event.value.strip()
        problem = self._validate(value) if self._validate else None
        if problem:
            self.query_one(".problem", Static).update(problem)
            return
        self.dismiss(value)

    def action_cancel(self) -> None:
        self.dismiss(None)


HELP = [
    (
        "Navigate",
        [
            ("↑ ↓  j k", "move"),
            ("g  G", "first / last"),
            ("tab", "local ⇄ remote"),
            ("/", "filter (esc clears)"),
            ("s", "sort: recent / name"),
            ("i", "toggle detail pane"),
        ],
    ),
    (
        "Branch",
        [
            ("enter", "switch to branch"),
            ("-", "switch to previous"),
            ("n", "new branch from selected"),
            ("r", "rename"),
            ("d", "delete (or all marked)"),
            ("u", "undo last delete"),
            ("y", "copy name"),
        ],
    ),
    (
        "Bulk",
        [
            ("space", "mark / unmark"),
            ("x", "mark all merged + gone"),
            ("esc", "clear marks"),
            ("✓", "remote: you have it locally"),
        ],
    ),
    (
        "Sync",
        [
            ("f", "fetch all + prune"),
            ("p", "pull / fast-forward"),
            ("P", "push (sets upstream)"),
            ("m", "merge selected into current"),
            ("b", "rebase current onto selected"),
            ("A", "abort merge / rebase"),
            ("R", "refresh"),
        ],
    ),
]


class HelpScreen(ModalScreen[None]):
    DEFAULT_CSS = _MODAL_CSS + """
    HelpScreen .dialog { width: 84; }
    """
    BINDINGS = [Binding("escape,q,question_mark,enter", "close", show=False)]

    def compose(self) -> ComposeResult:
        columns = Table.grid(expand=True, padding=(0, 3))
        columns.add_column(ratio=1)
        columns.add_column(ratio=1)
        halves = [HELP[:2], HELP[2:]]
        cells = []
        for half in halves:
            parts: list[RenderableType] = []
            for title, keys in half:
                parts.append(Text(title.upper(), style=Style(color=p.FAINT, bold=True)))
                grid = Table.grid(padding=(0, 2))
                grid.add_column(no_wrap=True, min_width=9)
                grid.add_column()
                for key, what in keys:
                    grid.add_row(Text(key, style=Style(color=p.BLUE, bold=True)), Text(what, style=p.TEXT))
                parts += [grid, Text()]
            cells.append(Group(*parts))
        columns.add_row(*cells)
        dialog = Vertical(
            Static(columns),
            Static(_hints(("esc", "Close"))),
            classes="dialog",
        )
        dialog.border_title = "Keys"
        yield dialog

    def action_close(self) -> None:
        self.dismiss(None)

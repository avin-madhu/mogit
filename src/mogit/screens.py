"""Modal dialogs: confirm, text prompt, pick one, help, themes."""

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
ConfirmScreen, PromptScreen, HelpScreen, ThemeScreen, ChoiceScreen, PickerScreen, SearchScreen, CommitScreen,
AmendScreen, MessageScreen, StatsScreen, TagScreen, ServiceScreen {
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


class _Choices(Static):
    """The option rows of a ChoiceScreen; a click picks the row under the mouse."""

    def on_click(self, event) -> None:
        event.stop()
        self.screen.pick(event.y)  # type: ignore[attr-defined]


class ChoiceScreen(ModalScreen[str | None]):
    """Pick one of a few options. Dismisses with the option's key, or None."""

    DEFAULT_CSS = _MODAL_CSS + """
    ChoiceScreen #choices { margin-top: 1; }
    """
    BINDINGS = [
        Binding("up,k", "move(-1)", show=False),
        Binding("down,j", "move(1)", show=False),
        Binding("enter,space", "choose", show=False),
        Binding("escape,q", "cancel", show=False),
    ]

    def __init__(
        self,
        title: str,
        body: RenderableType,
        options: list[tuple[str, Text, str]],
        *,
        confirm: str = "Choose",
    ) -> None:
        """``options`` are (key, label, note) rows; the first is preselected."""
        super().__init__()
        self._title = title
        self._body = body
        self._options = options
        self._confirm = confirm
        self._cursor = 0

    def compose(self) -> ComposeResult:
        dialog = Vertical(
            Static(self._body),
            _Choices(id="choices"),
            Static(_hints(("enter", self._confirm), ("↑↓", "Move"), ("esc", "Cancel")), classes="hints"),
            classes="dialog",
        )
        dialog.border_title = self._title
        yield dialog

    def on_mount(self) -> None:
        self._paint()

    def _paint(self) -> None:
        table = Table.grid(expand=True, padding=(0, 1))
        table.add_column(width=1)
        table.add_column(no_wrap=True, overflow="ellipsis")
        table.add_column(ratio=1, no_wrap=True, overflow="ellipsis", justify="right")
        for index, (_key, label, note) in enumerate(self._options):
            selected = index == self._cursor
            table.add_row(
                Text("▌" if selected else " ", style=p.BLUE),
                label,
                Text(note, style=p.MUTED if selected else p.FAINT),
                style=Style(bgcolor=p.CURSOR) if selected else None,
            )
        self.query_one("#choices", Static).update(table)

    def repaint(self) -> None:
        self._paint()

    def action_move(self, delta: int) -> None:
        self._cursor = (self._cursor + delta) % len(self._options)
        self._paint()

    def pick(self, index: int) -> None:
        if 0 <= index < len(self._options):
            self.dismiss(self._options[index][0])

    def action_choose(self) -> None:
        self.dismiss(self._options[self._cursor][0])

    def action_cancel(self) -> None:
        self.dismiss(None)


HELP = [
    (
        "Navigate",
        [
            ("↑ ↓  j k", "move"),
            ("g  G", "first / last"),
            ("tab", "next tab (shift+tab: back)"),
            ("0", "changes: stage and commit"),
            ("1 2 3 4", "local / remote / cleanup / graph"),
            ("5 6 7 8 9", "stash / tags / worktrees / reflog / run"),
            ("/", "filter (esc clears)"),
            ("s", "sort: recent / name"),
            ("i", "toggle detail pane"),
        ],
    ),
    (
        "Changes",
        [
            ("c", "commit (from any tab but the graph)"),
            ("space  enter", "stage / unstage the file or group"),
            ("a", "stage all, or unstage all"),
            ("o", "diff of the file"),
            ("d", "discard the file's changes"),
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
            ("*", "pin to the top"),
            ("I", "insights: every branch at a glance"),
        ],
    ),
    (
        "Tools",
        [
            ("o", "diff of what is selected"),
            ("O", "your uncommitted changes"),
            ("B", "blame a file"),
            ("F", "find commits: message, author, code, file"),
            ("e", "amend the last commit"),
            ("E", "edit history (reorder, squash, reword, drop)"),
            ("C", "resolve conflicts"),
            ("S", "stash your changes"),
            ("T", "tag a commit"),
            ("W", "fetch in the background: off / 5 / 15 / 30 min"),
        ],
    ),
    (
        "Graph",
        [
            ("4", "open the commit graph"),
            ("click", "select a commit"),
            ("enter", "go to it (double-click too)"),
            ("-", "come back where you were"),
            ("n", "new branch from this commit"),
            ("c", "cherry-pick onto your branch"),
            ("h", "jump to where you are"),
            ("[  ]", "previous / next branch tip"),
            ("s", "show: all / local / current"),
            ("y", "copy the commit id"),
            ("z", "3D graph on / off"),
            ("← →", "3D: turn it by hand"),
            ("space", "3D: pause / resume the spin"),
        ],
    ),
    (
        "Stash · Tags · Worktrees · Reflog",
        [
            ("enter", "apply / go to / open / go to"),
            ("p  b", "stash: pop / branch from it"),
            ("P  n", "tags: push / new tag"),
            ("n  x", "worktrees: new / prune"),
            ("u", "reflog: undo to that point"),
            ("n", "reflog: keep it as a branch"),
            ("space", "tags, reflog: show in graph"),
            ("d", "drop / delete / remove"),
        ],
    ),
    (
        "Run",
        [
            ("enter", "start / stop the service"),
            ("r  a", "restart / all on or off"),
            ("n  e  d", "add / edit / remove a service"),
            ("o", "open its address in a browser"),
            ("w", "problems only (errors, warnings)"),
            ("/", "filter the log"),
            ("J K  space", "scroll the log / jump to the end"),
            ("c  y  L", "clear / copy / wrap lines"),
        ],
    ),
    (
        "Bulk",
        [
            ("space", "mark / unmark"),
            ("x", "mark all merged + gone"),
            ("a", "cleanup: mark everything"),
            ("d", "delete the marked ones"),
            ("esc", "clear marks"),
        ],
    ),
    (
        "Look",
        [
            ("t", "pick a theme"),
            ("v", "art tile: small / large / off"),
            ("V", "next 3D shape"),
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
    HelpScreen .dialog { width: 120; max-width: 96%; overflow-y: auto; scrollbar-size-vertical: 1; }
    HelpScreen .dialog Static { height: auto; }
    """
    BINDINGS = [
        Binding("escape,q,question_mark,enter", "close", show=False),
        Binding("down,j", "scroll(2)", show=False),
        Binding("up,k", "scroll(-2)", show=False),
    ]

    def action_scroll(self, amount: int) -> None:
        self.query_one(".dialog").scroll_relative(y=amount, animate=False)

    def compose(self) -> ComposeResult:
        columns = Table.grid(expand=True, padding=(0, 3))
        columns.add_column(ratio=1)
        columns.add_column(ratio=1)
        halves = [HELP[:4], HELP[4:]]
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


class ThemeScreen(ModalScreen[str | None]):
    """Theme picker. Moving the cursor previews the theme on the whole app."""

    DEFAULT_CSS = _MODAL_CSS + """
    ThemeScreen { background: $background 35%; }
    ThemeScreen .dialog { width: 56; }
    """
    BINDINGS = [
        Binding("up,k", "move(-1)", show=False),
        Binding("down,j", "move(1)", show=False),
        Binding("enter,space", "choose", show=False),
        Binding("escape,q,t", "cancel", show=False),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._original = p.current
        self._cursor = p.NAMES.index(p.current)

    def compose(self) -> ComposeResult:
        dialog = Vertical(Static(id="themes"), Static(id="theme-hints", classes="hints"), classes="dialog")
        dialog.border_title = "Theme"
        yield dialog

    def on_mount(self) -> None:
        self.repaint()

    def repaint(self) -> None:
        """Redraw the list in the (possibly just changed) active theme."""
        table = Table.grid(expand=True, padding=(0, 1))
        table.add_column(width=1)
        table.add_column(no_wrap=True, min_width=10)
        table.add_column(ratio=1, no_wrap=True, overflow="ellipsis")
        table.add_column(no_wrap=True, justify="right")
        for index, name in enumerate(p.NAMES):
            palette = p.PALETTES[name]
            selected = index == self._cursor
            swatch = Text()
            for colour in palette.accents:
                swatch.append("●", style=Style(color=colour, bgcolor=palette.surface))
            swatch.append(" ", style=Style(bgcolor=palette.surface))
            name_style = Style(color=p.TEXT, bold=True) if selected else Style(color=p.MUTED)
            label = Text(palette.label, style=name_style)
            if name == self._original:  # the theme that was in use when the picker opened
                label.append(" ✓", style=p.GREEN)
            table.add_row(
                Text("▌" if selected else " ", style=p.BLUE),
                label,
                Text(palette.blurb, style=p.MUTED if selected else p.FAINT),
                swatch,
                style=Style(bgcolor=p.CURSOR) if selected else None,
            )
        self.query_one("#themes", Static).update(table)
        self.query_one("#theme-hints", Static).update(
            _hints(("enter", "Use theme"), ("↑↓", "Preview"), ("esc", "Cancel"))
        )

    def action_move(self, delta: int) -> None:
        self._cursor = (self._cursor + delta) % len(p.NAMES)
        self.app.set_palette(p.NAMES[self._cursor])  # repaints every screen, this one included

    def action_choose(self) -> None:
        self.dismiss(p.NAMES[self._cursor])

    def action_cancel(self) -> None:
        if p.current != self._original:
            self.app.set_palette(self._original)
        self.dismiss(None)

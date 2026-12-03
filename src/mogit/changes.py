"""The Changes tab: what is staged, what is not, and a commit dialog."""

from __future__ import annotations

import os
from dataclasses import dataclass

from rich.console import Group, RenderableType
from rich.style import Style
from rich.table import Table
from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.strip import Strip
from textual.widgets import Checkbox, Input, Label, Static, TextArea

from . import palette as p
from .git import FileDiff, GitError, Repo
from .pages import Page, _buttons
from .render import _label, pill
from .screens import _MODAL_CSS, ConfirmScreen, _hints
from .syntax import highlight
from .tools import path_text, stat_text, status_colour

# group -> (heading, colour name, what enter does on the heading)
_GROUPS = {
    "conflict": ("Conflicts", "RED", "C resolves them"),
    "staged": ("Staged · goes into the next commit", "GREEN", "enter unstages all"),
    "unstaged": ("Not staged", "YELLOW", "enter stages all"),
}
_WORDS = {
    "M": "modified", "A": "new file", "D": "deleted", "R": "renamed", "C": "copied",
    "T": "type changed", "U": "conflict", "?": "new file",
}
_PREVIEW_LINES = 400


@dataclass
class ChangeRow:
    group: str  # conflict, staged or unstaged
    path: str = ""  # "" for a group heading
    code: str = ""  # git's letter for this side of the change
    orig: str = ""  # where a renamed file came from
    untracked: bool = False
    insertions: int | None = 0
    deletions: int | None = 0
    count: int = 0  # files under a heading

    @property
    def heading(self) -> bool:
        return not self.path


@dataclass
class CommitPlan:
    message: str
    stage_all: bool


def change_counts(rows: list[ChangeRow]) -> tuple[int, int, int]:
    """Staged files, unstaged files and distinct changed paths."""
    files = [r for r in rows if not r.heading]
    staged = sum(1 for r in files if r.group == "staged")
    unstaged = sum(1 for r in files if r.group == "unstaged")
    return staged, unstaged, len({r.path for r in files})


def diff_preview(change: FileDiff | None, limit: int = _PREVIEW_LINES) -> list[RenderableType]:
    """A file's diff as coloured lines for the detail pane."""
    if change is None:
        return [Text("no difference", style=p.FAINT)]
    if change.binary:
        return [Text("binary file · no preview", style=p.FAINT)]
    if not change.lines:
        return [Text("only the file mode or name changed", style=p.FAINT)]
    out: list[RenderableType] = []
    for index, line in enumerate(change.lines):
        if index >= limit:
            out.append(Text(f"… {len(change.lines) - limit} more lines · o opens the full diff", style=p.FAINT))
            break
        text = Text(no_wrap=True, overflow="ellipsis")
        if line.kind == "@":
            if index:
                out.append(Text())
            text.append(line.text, style=Style(color=p.PURPLE))
        elif line.kind == "\\":
            text.append(line.text, style=p.FAINT)
        else:
            number = line.old if line.kind == "-" else line.new
            text.append(f"{number if number is not None else '':>4} ", style=p.FAINT)
            if line.kind == "+":
                text.append("+ ", style=Style(color=p.GREEN, bold=True))
                code = highlight(line.text, change.path)
                code.stylize(Style(bgcolor=p.GREEN_TINT))
            elif line.kind == "-":
                text.append("− ", style=Style(color=p.RED, bold=True))
                code = highlight(line.text, change.path)
                code.stylize(Style(bgcolor=p.RED_TINT))
            else:
                text.append("  ")
                code = highlight(line.text, change.path)
            text.append_text(code)
        out.append(text)
    if change.truncated:
        out.append(Text("… the file is too long to show all of it", style=p.FAINT))
    return out


class ChangesPage(Page):
    VIEW = "changes"
    COLUMNS = (("FILE", 0, "left"), ("CHANGE", 13, "left"), ("LINES", 11, "right"))
    EMPTY = "Nothing to commit · the working tree is clean"
    BINDINGS = [
        Binding("space", "toggle", "Stage/unstage"),
        Binding("a", "all", "Stage all"),
        Binding("c", "commit", "Commit"),
        Binding("o", "diff", "Diff"),
        Binding("d", "discard", "Discard"),
        Binding("enter", "primary", show=False),
        Binding("y", "copy", show=False),
    ]

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self._signature: tuple | None = None
        self._polling = False
        self.draft: tuple[str, str] = ("", "")  # summary and description of a commit not made yet

    # ----------------------------------------------------------- loading

    def fetch(self) -> list[ChangeRow]:
        repo = self.repo
        status = repo.status_files()
        staged_stats = repo.numstat(staged=True) if any(s.staged for s in status) else {}
        unstaged_stats = repo.numstat(staged=False) if any(s.worktree not in (" ", "?", "!") for s in status) else {}
        groups: dict[str, list[ChangeRow]] = {name: [] for name in _GROUPS}
        for item in status:
            pair = item.index + item.worktree
            if "U" in pair or pair in ("AA", "DD"):
                groups["conflict"].append(ChangeRow("conflict", item.path, "U"))
                continue
            if item.untracked:
                groups["unstaged"].append(ChangeRow("unstaged", item.path, "?", untracked=True, insertions=None, deletions=None))
                continue
            if item.staged:
                added, removed = staged_stats.get(item.path, (0, 0))
                groups["staged"].append(ChangeRow("staged", item.path, item.index, item.orig, insertions=added, deletions=removed))
            if item.worktree not in (" ", "?", "!"):
                added, removed = unstaged_stats.get(item.path, (0, 0))
                groups["unstaged"].append(ChangeRow("unstaged", item.path, item.worktree, insertions=added, deletions=removed))
        rows: list[ChangeRow] = []
        for name, files in groups.items():
            if not files:
                continue
            files.sort(key=lambda r: r.path.lower())
            rows.append(ChangeRow(name, count=len(files)))
            rows += files
        return rows

    def _stamp(self, rows: list[ChangeRow]) -> tuple:
        """What the rows look like, plus file times, so an unchanged poll costs no redraw."""
        stamp = []
        for row in rows:
            mtime = 0
            if row.path and row.group != "staged":
                try:
                    mtime = os.stat(self.repo.root / row.path).st_mtime_ns
                except OSError:
                    pass
            stamp.append((row.group, row.path, row.code, row.insertions, row.deletions, mtime))
        return tuple(stamp)

    def poll(self) -> None:
        self._polling = True
        self._load()

    def reload(self) -> None:
        self._polling = False
        self._load()

    def _loaded(self, rows: list[ChangeRow], problem: str) -> None:
        polled, self._polling = self._polling, False
        signature = (self._stamp(rows), problem)
        if self.loaded and signature == self._signature:
            return
        if polled and self.loaded:
            self.main.refresh_state(False)  # the files changed outside mogit: the top bar and tabs follow
        first = not self.loaded
        self._signature = signature
        self._extra.clear()  # the diffs may have changed
        # a file that moves to the other group leaves the cursor at the same height, on the next file
        super()._loaded(rows, problem)
        if first and len(self.rows) > 1 and self.rows[0].heading:
            self._set_cursor(1)

    def key(self, row: ChangeRow) -> str:
        return f"{row.group}:{row.path}"

    def haystack(self, row: ChangeRow) -> str:
        return row.path or row.group

    def wants_extra(self, row: ChangeRow) -> bool:
        return not row.heading and row.group != "conflict"

    def extra(self, row: ChangeRow) -> FileDiff | None:
        return self.repo.diff_file(row.path, staged=row.group == "staged", untracked=row.untracked)

    # --------------------------------------------------------- rendering

    def _row(self, index: int, width: int) -> Strip:
        row = self.rows[index]
        if not row.heading:
            return super()._row(index, width)
        selected = index == self.cursor
        heading, colour, hint = _GROUPS[row.group]
        colour = getattr(p, colour)
        line = Text(style=Style(bgcolor=p.CURSOR if selected else p.SURFACE))
        line.append("▌" if selected else " ", style=p.BLUE if self.has_focus else p.FAINT)
        line.append(" ▾ ", style=colour)
        label = Text()
        label.append(heading, style=Style(color=colour, bold=True))
        label.append(f"  {row.count} file{'s' if row.count != 1 else ''}", style=p.MUTED)
        right = Text(hint if selected else "", style=p.FAINT)
        free = max(8, width - 4 - right.cell_len - 1)
        line.append_text(self._cell(label, free))
        line.append_text(right)
        return self._strip(line, width)

    def marker(self, row: ChangeRow) -> Text:
        if row.group == "staged":
            return Text("●", style=p.GREEN)
        if row.group == "conflict":
            return Text("!", style=Style(color=p.RED, bold=True))
        return Text("○", style=p.YELLOW)

    def cells(self, row: ChangeRow, selected: bool) -> list[Text]:
        name = Text(no_wrap=True, overflow="ellipsis")
        code = "A" if row.untracked else row.code
        name.append(f"{code} ", style=Style(color=status_colour(code), bold=True))
        if row.orig:
            name.append_text(path_text(row.orig, bold=False))
            name.append(" → ", style=p.FAINT)
        name.append_text(path_text(row.path, bold=selected))
        word = "untracked" if row.untracked else _WORDS.get(row.code, row.code)
        if row.untracked:
            lines = Text("new", style=p.FAINT)
        else:
            lines = stat_text(row.insertions, row.deletions)
        return [name, Text(word, style=p.MUTED), lines]

    def detail(self, row: ChangeRow | None) -> RenderableType:
        state = self.main.state
        if row is None:
            if not self.loaded:
                return Text("Loading…", style=p.FAINT)
            parts: list[RenderableType] = [
                Text("✓ Nothing to commit", style=Style(color=p.GREEN, bold=True)),
                Text("Your files match the last commit.", style=p.MUTED),
            ]
            if state is not None and state.head:
                current = state.find(state.head)
                if current is not None and current.ahead:
                    parts += [Text(), Text.assemble(
                        (f"↑{current.ahead} ", Style(color=p.CYAN, bold=True)),
                        (f"commit{'s' if current.ahead != 1 else ''} on {state.head} not pushed yet · P pushes", p.MUTED),
                    )]
            return Group(*parts)
        staged, unstaged, _ = change_counts(self.rows)
        if row.heading:
            return self._group_detail(row, staged, unstaged)
        title = Table.grid(expand=True)
        title.add_column(ratio=1, overflow="fold")
        title.add_column(justify="right", no_wrap=True)
        tag = {
            "staged": pill("staged", p.GREEN, p.GREEN_TINT),
            "unstaged": pill("not staged", p.YELLOW, p.YELLOW_TINT),
            "conflict": pill("conflict", p.RED, p.RED_TINT),
        }[row.group]
        title.add_row(path_text(row.path), tag)
        word = "new file, not tracked yet" if row.untracked else _WORDS.get(row.code, row.code)
        about = Text(word, style=p.MUTED)
        if row.orig:
            about.append(f" from {row.orig}", style=p.FAINT)
        if not row.untracked and row.insertions is not None:
            about.append("   ")
            about.append_text(stat_text(row.insertions, row.deletions))
        parts = [title, about, Text()]
        if row.group == "conflict":
            parts += [
                _buttons(("C", "Resolve", "screen.conflicts")),
                Text(),
                Text("Both sides changed this file. Resolve it before committing.", style=p.MUTED),
            ]
            return Group(*parts)
        toggle = ("space", "Unstage", "screen.page_action('toggle')") if row.group == "staged" else ("space", "Stage", "screen.page_action('toggle')")
        buttons = [toggle, ("c", "Commit", "screen.page_action('commit')"), ("o", "Diff", "screen.page_action('diff')")]
        if row.group == "unstaged":
            buttons.append(("d", "Discard", "screen.page_action('discard')"))
        parts += [_buttons(*buttons), Text()]
        summary = Text()
        summary.append(f"{staged} staged", style=p.GREEN if staged else p.FAINT)
        summary.append("  ·  ", style=p.FAINT)
        summary.append(f"{unstaged} not staged", style=p.YELLOW if unstaged else p.FAINT)
        parts += [summary, Text()]
        key = self.key(row)
        if key not in self._extra:
            parts += [_label("changes"), Text("loading…", style=p.FAINT)]
        else:
            parts += [_label("changes"), *diff_preview(self._extra[key])]
        return Group(*parts)

    def _group_detail(self, row: ChangeRow, staged: int, unstaged: int) -> RenderableType:
        heading, colour, _ = _GROUPS[row.group]
        parts: list[RenderableType] = [
            Text(heading, style=Style(color=getattr(p, colour), bold=True)),
            Text(f"{row.count} file{'s' if row.count != 1 else ''}", style=p.MUTED),
            Text(),
        ]
        if row.group == "conflict":
            parts += [_buttons(("C", "Resolve conflicts", "screen.conflicts"))]
        elif row.group == "staged":
            parts += [
                _buttons(("c", "Commit", "screen.page_action('commit')"), ("enter", "Unstage all", "screen.page_action('primary')")),
                Text(),
                Text("These files go into the next commit, as they were when you staged them.", style=p.MUTED),
            ]
        else:
            parts += [
                _buttons(("enter", "Stage all", "screen.page_action('primary')"), ("c", "Commit all", "screen.page_action('commit')")),
                Text(),
                Text("Changes here are not in the next commit until you stage them (space).", style=p.MUTED),
                Text("Committing with nothing staged offers to commit all of them.", style=p.FAINT),
            ]
        return Group(*parts)

    # ----------------------------------------------------------- actions

    def _run(self, label: str, fn) -> None:
        self.main.run_git(label, fn)

    def action_primary(self) -> None:
        row = self.current
        if row is None:
            return
        if row.heading:
            self._toggle_group(row.group)
        else:
            self.action_toggle()

    def _toggle_group(self, group: str) -> None:
        repo = self.repo
        if group == "staged":
            self._run("unstaging all", repo.unstage_all)
        elif group == "unstaged":
            self._run("staging all", repo.stage_all)
        else:
            self.main.action_conflicts()

    def action_toggle(self) -> None:
        row = self._selected()
        if row is None:
            return
        if row.heading:
            self._toggle_group(row.group)
            return
        repo = self.repo
        if row.group == "conflict":
            self.main.action_conflicts()
        elif row.group == "staged":
            paths = [row.path] + ([row.orig] if row.orig else [])
            self._run(f"unstaging {row.path}", lambda: repo.unstage(paths))
        else:
            self._run(f"staging {row.path}", lambda: repo.stage([row.path]))

    def action_all(self) -> None:
        staged, unstaged, _ = change_counts(self.rows)
        if unstaged:
            self._run("staging all", self.repo.stage_all)
        elif staged:
            self._run("unstaging all", self.repo.unstage_all)
        else:
            self.app.notify("Nothing to stage", severity="warning")

    def action_commit(self) -> None:
        self.main.action_commit()

    def action_diff(self) -> None:
        row = self.current
        repo = self.repo
        if row is None or row.heading:
            self.main.action_diff_worktree()
            return
        if row.group == "conflict":
            self.main.action_conflicts()
            return
        staged = row.group == "staged"
        title = Text.assemble(
            ("staged  " if staged else "not staged  ", p.GREEN if staged else p.YELLOW), (row.path, Style(color=p.TEXT, bold=True))
        )
        loader = lambda: [d for d in [repo.diff_file(row.path, staged=staged, untracked=row.untracked)] if d is not None]
        self.main.open_diff(title, loader, rev=None, chip="CHANGES")

    def action_discard(self) -> None:
        row = self._selected()
        if row is None:
            return
        if row.heading or row.group != "unstaged":
            message = "Unstage it first (space), then discard" if row.group == "staged" else "Pick a file that is not staged"
            self.app.notify(message, severity="warning")
            return
        repo = self.repo

        def answered(ok: bool | None) -> None:
            if ok:
                self._run(f"discarding {row.path}", lambda: repo.discard(row.path, untracked=row.untracked))

        if row.untracked:
            body = Group(
                Text.assemble(("Delete ", p.MUTED), (row.path, Style(color=p.TEXT, bold=True))),
                Text(),
                Text("! git does not track this file, so it can't be brought back.", style=p.RED),
            )
            title, confirm = "Delete new file", "Delete"
        else:
            body = Group(
                Text.assemble(("Throw away your edits to ", p.MUTED), (row.path, Style(color=p.TEXT, bold=True))),
                Text(),
                Text("! The file goes back to how it was last staged or committed.", style=p.RED),
                Text("  Edits you have not staged are lost.", style=p.FAINT),
            )
            title, confirm = "Discard changes", "Discard"
        self.app.push_screen(ConfirmScreen(title, body, confirm=confirm, danger=True), answered)

    def action_copy(self) -> None:
        row = self.current
        if row is not None and row.path:
            self.app.copy_to_clipboard(row.path)
            self.app.notify(f"Copied {row.path}", markup=False)


# -------------------------------------------------------------------- commit


class CommitScreen(ModalScreen[CommitPlan | None]):
    """Write a commit message and say what goes in."""

    DEFAULT_CSS = _MODAL_CSS + """
    CommitScreen .dialog { width: 90; }
    CommitScreen #where { height: auto; }
    CommitScreen Label { margin-top: 1; color: $mogit-muted; }
    CommitScreen #summary-row { height: 1; }
    CommitScreen #count { height: 1; width: 1fr; text-align: right; }
    CommitScreen #body { height: 7; margin-top: 1; background: $surface; border: tall $surface; }
    CommitScreen #body:focus { border: tall $primary; }
    CommitScreen #files { height: auto; max-height: 10; margin-top: 1; }
    CommitScreen Checkbox { margin-top: 1; background: $panel; border: none; padding: 0; }
    CommitScreen Checkbox.-hidden { display: none; }
    """
    BINDINGS = [
        Binding("escape", "cancel", show=False),
        Binding("ctrl+s", "commit", show=False, priority=True),
    ]

    def __init__(self, repo: Repo, branch: str, draft: tuple[str, str], on_draft) -> None:
        super().__init__()
        self.repo = repo
        self.branch = branch
        self.draft = draft
        self.on_draft = on_draft
        self.staged: list[ChangeRow] = []
        self.unstaged: list[ChangeRow] = []

    def compose(self) -> ComposeResult:
        dialog = Vertical(
            Static(id="where"),
            Label("Summary"),
            Input(placeholder="What this commit does, in a few words", id="summary"),
            Static(id="count"),
            Label("Description (optional)"),
            TextArea(id="body", soft_wrap=True, show_line_numbers=False),
            Static(id="files"),
            Checkbox("Stage everything and commit it", True, id="all", classes="-hidden"),
            Static(
                _hints(("ctrl+s", "Commit"), ("enter", "Commit"), ("tab", "Description"), ("esc", "Close · the draft is kept")),
                classes="hints",
            ),
            classes="dialog",
        )
        dialog.border_title = "Commit"
        yield dialog

    def on_mount(self) -> None:
        summary, body = self.draft
        self.query_one("#summary", Input).value = summary
        self.query_one("#body", TextArea).text = body
        self.query_one("#summary", Input).focus()
        self.query_one("#files", Static).update(Text("Reading your changes…", style=p.FAINT))
        where = Text()
        if self.branch:
            where.append("Committing to ", style=p.MUTED)
            where.append(self.branch, style=Style(color=p.GREEN, bold=True))
        else:
            where.append("! You are on no branch", style=Style(color=p.YELLOW, bold=True))
            where.append(" · the commit will not be on any branch until you make one (n in the Graph)", style=p.YELLOW)
        self.query_one("#where", Static).update(where)
        self._count()
        self._load()

    @work(thread=True)
    def _load(self) -> None:
        repo = self.repo
        try:
            status = repo.status_files()
            merge = "" if any(self.draft) else repo.merge_message()
        except GitError as error:
            self.app.call_from_thread(self._failed, str(error))
            return
        self.app.call_from_thread(self._loaded, status, merge)

    def _failed(self, problem: str) -> None:
        self.notify(problem, severity="error", markup=False)
        self.dismiss(None)

    def _loaded(self, status, merge: str) -> None:
        if merge:
            first, _, rest = merge.partition("\n")
            self.query_one("#summary", Input).value = first.strip()
            self.query_one("#body", TextArea).text = rest.strip()
            self._count()
        self.staged = [ChangeRow("staged", s.path, s.index) for s in status if s.staged]
        self.unstaged = [
            ChangeRow("unstaged", s.path, "A" if s.untracked else s.worktree, untracked=s.untracked)
            for s in status if s.untracked or s.worktree not in (" ", "!")
        ]
        box = self.query_one("#all", Checkbox)
        box.set_class(bool(self.staged) or not self.unstaged, "-hidden")
        if not self.staged and self.unstaged:
            count = len({r.path for r in self.unstaged})
            box.label = (
                "Nothing is staged · stage the changed file and commit it" if count == 1
                else f"Nothing is staged · stage all {count} changed files and commit them"
            )
        self._files()

    def _files(self) -> None:
        files = self.query_one("#files", Static)
        if not self.staged and not self.unstaged:
            files.update(Text("Nothing has changed · there is nothing to commit", style=p.YELLOW))
            return
        if not self.staged:
            files.update(Text())
            return
        parts: list[RenderableType] = []
        head = Text()
        head.append(f"{len(self.staged)} staged file{'s' if len(self.staged) != 1 else ''} go in", style=Style(color=p.GREEN, bold=True))
        left_out = len({r.path for r in self.unstaged})
        if left_out:
            head.append(f"   ·   {left_out} not staged stay out", style=p.FAINT)
        parts.append(head)
        for row in self.staged[:6]:
            line = Text(no_wrap=True, overflow="ellipsis")
            line.append(f"  {row.code} ", style=Style(color=status_colour(row.code), bold=True))
            line.append_text(path_text(row.path, bold=False))
            parts.append(line)
        if len(self.staged) > 6:
            parts.append(Text(f"  … and {len(self.staged) - 6} more", style=p.FAINT))
        files.update(Group(*parts))

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "summary":
            self._count()

    def _count(self) -> None:
        length = len(self.query_one("#summary", Input).value)
        colour = p.FAINT if length <= 50 else p.YELLOW if length <= 72 else p.RED
        note = "" if length <= 50 else "  · shorter reads better in logs" if length <= 72 else "  · too long for most tools"
        self.query_one("#count", Static).update(Text(f"{length}/50{note}", style=colour, justify="right"))

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self.action_commit()

    def _message(self) -> tuple[str, str]:
        return self.query_one("#summary", Input).value.strip(), self.query_one("#body", TextArea).text.strip()

    def action_commit(self) -> None:
        summary, body = self._message()
        if not summary:
            self.notify("Write a summary first", severity="warning")
            self.query_one("#summary", Input).focus()
            return
        stage_all = False
        if not self.staged:
            if not self.unstaged:
                self.notify("There is nothing to commit", severity="warning")
                return
            if not self.query_one("#all", Checkbox).value:
                self.notify("Nothing is staged · tick the box or stage files first", severity="warning")
                return
            stage_all = True
        message = summary + (f"\n\n{body}" if body else "")
        self.dismiss(CommitPlan(message, stage_all))

    def action_cancel(self) -> None:
        self.on_draft(self._message())
        self.dismiss(None)

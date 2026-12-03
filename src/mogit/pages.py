"""The Stash, Tags, Worktrees and Reflog tabs: a list on the left, details on the right."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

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
from textual.widgets import Checkbox, Input, Label, Static

from . import palette as p
from .git import FileChange, GitError, ReflogEntry, Stash, Tag, Worktree, relative_time
from .render import _button, _label, _when, fuzzy, pill
from .screens import _MODAL_CSS, ChoiceScreen, ConfirmScreen, PromptScreen, _hints
from .tools import path_text, stat_text, status_colour
from .widgets import CursorList

_LEAD = 3


class Page(CursorList):
    """A tab of mogit backed by one git listing. Subclasses say how to fetch, draw and act."""

    VIEW = ""
    COLUMNS: tuple[tuple[str, int, str], ...] = ()  # (title, width, align); width 0 takes the rest
    EMPTY = "Nothing here"

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self.all_rows: list[Any] = []
        self.rows: list[Any] = []
        self.loaded = False
        self.problem = ""
        self.empty_message = "Loading…"
        self._extra: dict[str, Any] = {}
        self._extra_timer = None

    @property
    def main(self):
        return self.screen

    @property
    def repo(self):
        return self.screen.repo

    # ----------------------------------------------------------- loading

    def fetch(self) -> list[Any]:
        raise NotImplementedError

    def key(self, row: Any) -> str:
        raise NotImplementedError

    def haystack(self, row: Any) -> str:
        return self.key(row)

    def reload(self) -> None:
        self._load()

    @work(thread=True, exclusive=True, group="page")
    def _load(self) -> None:
        try:
            rows, problem = self.fetch(), ""
        except GitError as error:
            rows, problem = [], str(error)
        try:
            self.app.call_from_thread(self._loaded, rows, problem)
        except Exception:
            pass

    def _loaded(self, rows: list[Any], problem: str) -> None:
        keep = self.key(self.current) if self.current is not None else None
        self.all_rows, self.problem, self.loaded = rows, problem, True
        self.apply_filter(self.query_text, keep)
        self.main.page_loaded(self)

    def apply_filter(self, text: str, keep: str | None = None) -> None:
        self.query_text = text
        if keep is None and self.current is not None:
            keep = self.key(self.current)
        rows = [r for r in self.all_rows if not text or fuzzy(text, self.haystack(r)) is not None]
        self.rows = rows
        if not self.loaded:
            self.empty_message = "Loading…"
        elif self.problem:
            self.empty_message = self.problem.splitlines()[0]
        elif text:
            self.empty_message = f'Nothing matches "{text}"'
        else:
            self.empty_message = self.EMPTY
        index = next((i for i, r in enumerate(rows) if self.key(r) == keep), None) if keep else None
        self._place(index)

    # ---------------------------------------------------------- details

    def _highlighted(self) -> None:
        if self.main.view != self.VIEW:
            return
        self.main.set_detail(self.detail(self.current))
        if self._extra_timer is not None:
            self._extra_timer.stop()
            self._extra_timer = None
        row = self.current
        if row is not None and self.key(row) not in self._extra and self.wants_extra(row):
            self._extra_timer = self.set_timer(0.12, lambda: self._load_extra(row))

    def wants_extra(self, row: Any) -> bool:
        return False

    def extra(self, row: Any) -> Any:
        raise NotImplementedError

    @work(thread=True, exclusive=True, group="page-extra")
    def _load_extra(self, row: Any) -> None:
        try:
            value = self.extra(row)
        except GitError:
            value = None
        try:
            self.app.call_from_thread(self._extra_loaded, row, value)
        except Exception:
            pass

    def _extra_loaded(self, row: Any, value: Any) -> None:
        if len(self._extra) > 300:
            self._extra.clear()
        self._extra[self.key(row)] = value
        if self.current is not None and self.key(self.current) == self.key(row) and self.main.view == self.VIEW:
            self.main.set_detail(self.detail(row))

    def detail(self, row: Any) -> RenderableType:
        raise NotImplementedError

    def _chosen(self, row: Any) -> None:
        self.action_primary()

    def action_primary(self) -> None:
        pass

    def _selected(self) -> Any:
        row = self.current
        if row is None:
            self.app.notify("Nothing selected", severity="warning")
        return row

    # --------------------------------------------------------- rendering

    def _widths(self, width: int) -> list[int]:
        fixed = sum(w for _, w, _ in self.COLUMNS)
        flex = max(8, width - _LEAD - fixed)
        return [w or flex for _, w, _ in self.COLUMNS]

    def _header(self, width: int) -> Strip:
        style = Style(color=p.FAINT, bold=True)
        line = Text(style=Style(bgcolor=p.SURFACE))
        line.append(" " * _LEAD)
        for (title, _, align), cell in zip(self.COLUMNS, self._widths(width)):
            line.append_text(self._cell(Text(title, style=style), cell, align))
        return self._strip(line, width)

    def marker(self, row: Any) -> Text:
        return Text(" ")

    def cells(self, row: Any, selected: bool) -> list[Text]:
        raise NotImplementedError

    def _row(self, index: int, width: int) -> Strip:
        row = self.rows[index]
        selected = index == self.cursor
        line = Text(style=Style(bgcolor=p.CURSOR if selected else p.SURFACE))
        line.append("▌" if selected else " ", style=p.BLUE if self.has_focus else p.FAINT)
        line.append_text(self.marker(row))
        line.append(" ")
        for (_, _, align), cell, text in zip(self.COLUMNS, self._widths(width), self.cells(row, selected)):
            line.append_text(self._cell(text, cell, align))
        return self._strip(line, width)



def _files_table(files: list[FileChange], limit: int = 30) -> list[RenderableType]:
    if not files:
        return [Text("no file changes", style=p.FAINT)]
    table = Table.grid(expand=True, padding=(0, 1))
    table.add_column(width=1)
    table.add_column(ratio=1, no_wrap=True, overflow="ellipsis")
    table.add_column(justify="right", no_wrap=True)
    for change in files[:limit]:
        table.add_row(
            Text(change.status, style=Style(color=status_colour(change.status), bold=True)),
            path_text(change.path, bold=False),
            stat_text(change.insertions, change.deletions),
        )
    parts: list[RenderableType] = [table]
    if len(files) > limit:
        parts.append(Text(f"… and {len(files) - limit} more", style=p.FAINT))
    return parts


def _title(name: str, pills: Text | None = None) -> Table:
    title = Table.grid(expand=True)
    title.add_column(ratio=1, overflow="fold")
    title.add_column(justify="right", no_wrap=True)
    title.add_row(Text(name, style=Style(color=p.TEXT, bold=True)), pills or Text())
    return title


def _buttons(*items: tuple[str, str, str]) -> Text:
    text = Text(no_wrap=True, overflow="ellipsis")
    for index, (key, label, action) in enumerate(items):
        if index:
            text.append("  ")
        text.append_text(_button(key, label, action, primary=index == 0))
    return text


# --------------------------------------------------------------------- stash


class StashPage(Page):
    VIEW = "stash"
    COLUMNS = (("STASH", 0, "left"), ("MADE ON", 18, "left"), ("AGE", 5, "right"))
    EMPTY = "No stashes · S stashes your uncommitted changes"
    BINDINGS = [
        Binding("enter", "primary", "Apply"),
        Binding("p", "pop", "Pop"),
        Binding("d", "drop", "Drop"),
        Binding("o", "diff", "Diff"),
        Binding("n", "stash", "Stash now"),
        Binding("b", "branch", "Branch"),
    ]

    def fetch(self) -> list[Stash]:
        return self.repo.stashes()

    def key(self, row: Stash) -> str:
        return row.sha

    def haystack(self, row: Stash) -> str:
        return f"{row.message} {row.branch}"

    def marker(self, row: Stash) -> Text:
        return Text("≡", style=p.PURPLE)

    def cells(self, row: Stash, selected: bool) -> list[Text]:
        message = Text()
        message.append(f"{row.index}  ", style=p.FAINT)
        message.append(row.message or "(no message)", style=Style(color=p.TEXT, bold=selected))
        return [message, Text(row.branch, style=p.MUTED), Text(relative_time(row.timestamp), style=p.FAINT)]

    def wants_extra(self, row: Stash) -> bool:
        return True

    def extra(self, row: Stash) -> list[FileChange]:
        return self.repo.stash_files(row.selector)

    def detail(self, row: Stash | None) -> RenderableType:
        if row is None:
            return Text(self.empty_message, style=p.FAINT)
        files = self._extra.get(row.sha)
        parts: list[RenderableType] = [
            _title(row.message or "(no message)", pill(row.selector, p.PURPLE, p.PURPLE_TINT)),
            Text.assemble(("made on ", p.MUTED), (row.branch or "?", p.TEXT), (f"  ·  {relative_time(row.timestamp, long=True)}", p.FAINT)),
            Text(_when(row.timestamp), style=p.FAINT),
            Text(),
            _buttons(("enter", "Apply", "screen.page_action('primary')"), ("p", "Pop", "screen.page_action('pop')"),
                     ("o", "Diff", "screen.page_action('diff')"), ("d", "Drop", "screen.page_action('drop')")),
            Text(),
            Text.assemble(("Apply", p.TEXT), (" puts the changes back and keeps the stash. ", p.MUTED),
                          ("Pop", p.TEXT), (" also removes it.", p.MUTED)),
            Text(),
        ]
        if files is None:
            parts += [_label("files"), Text("loading…", style=p.FAINT)]
        else:
            note = Text()
            note.append(f"{len(files)} file{'s' if len(files) != 1 else ''}", style=p.MUTED)
            note.append(f"  +{sum(f.insertions or 0 for f in files)}", style=p.GREEN)
            note.append(f" -{sum(f.deletions or 0 for f in files)}", style=p.RED)
            parts += [_label("files", note), *_files_table(files)]
        return Group(*parts)

    def action_primary(self) -> None:
        row = self._selected()
        if row is not None:
            repo = self.repo
            self.main.run_git(f"applying {row.selector}", lambda: repo.stash_apply(row.selector))

    def action_pop(self) -> None:
        row = self._selected()
        if row is not None:
            repo = self.repo
            self.main.run_git(f"popping {row.selector}", lambda: repo.stash_apply(row.selector, pop=True))

    def action_drop(self) -> None:
        row = self._selected()
        if row is None:
            return
        repo = self.repo

        def answered(ok: bool | None) -> None:
            if ok:
                self.main.run_git(f"dropping {row.selector}", lambda: repo.stash_drop(row.selector))

        body = Group(
            Text.assemble(("Drop ", p.MUTED), (row.selector, Style(color=p.PURPLE, bold=True)), (f"  {row.message}", p.TEXT)),
            Text(),
            Text("! The changes in it are thrown away.", style=p.RED),
            Text(f"  Its id {row.short} stays in git for a while if you need it back.", style=p.FAINT),
        )
        self.app.push_screen(ConfirmScreen("Drop stash", body, confirm="Drop", danger=True), answered)

    def action_diff(self) -> None:
        row = self._selected()
        if row is not None:
            repo = self.repo
            title = Text.assemble((row.selector, p.PURPLE), ("  ", ""), (row.message, Style(color=p.TEXT, bold=True)))
            self.main.open_diff(title, lambda: repo.diff_stash(row.selector), rev=None, chip="STASH")

    def action_stash(self) -> None:
        self.main.action_quick_stash()

    def action_branch(self) -> None:
        row = self._selected()
        if row is None or self.main.state is None:
            return
        state, repo = self.main.state, self.repo

        def validate(name: str) -> str | None:
            if not name:
                return "Enter a branch name"
            if state.find(name) is not None:
                return "A branch with that name already exists"
            if not repo.valid_branch_name(name):
                return "That is not a valid branch name"
            return None

        def answered(name: str | None) -> None:
            if name:
                self.main.run_git(f"creating {name}", lambda: repo.stash_branch(name, row.selector))

        body = Text.assemble(
            ("Start a branch where ", p.MUTED), (row.selector, p.PURPLE), (" was made, switch to it and apply the stash there.", p.MUTED)
        )
        self.app.push_screen(PromptScreen("Branch from stash", body, placeholder="feature/rescued", validate=validate), answered)


# ---------------------------------------------------------------------- tags


class TagScreen(ModalScreen[tuple[str, str | None] | None]):
    """Name a tag; annotated (with a message) or lightweight."""

    DEFAULT_CSS = _MODAL_CSS + """
    TagScreen .dialog { width: 76; }
    TagScreen Checkbox { margin-top: 1; background: $panel; border: none; padding: 0; }
    TagScreen Label { margin-top: 1; color: $mogit-muted; }
    TagScreen #tag-message.-off { opacity: 40%; }
    """
    BINDINGS = [Binding("escape", "cancel", show=False), Binding("ctrl+t", "toggle", show=False, priority=True)]

    def __init__(self, target: Text, validate) -> None:
        super().__init__()
        self._target = target
        self._validate = validate

    def compose(self) -> ComposeResult:
        dialog = Vertical(
            Static(self._target),
            Label("Tag name"),
            Input(placeholder="v1.4.0", id="tag-name"),
            Checkbox("Annotated: stores who tagged it, when, and a message (best for releases)", True, id="annotated"),
            Label("Message"),
            Input(placeholder="Release 1.4.0", id="tag-message"),
            Static("", classes="problem"),
            Static(_hints(("enter", "Create tag"), ("ctrl+t", "Annotated / lightweight"), ("esc", "Cancel")), classes="hints"),
            classes="dialog",
        )
        dialog.border_title = "New tag"
        yield dialog

    def on_mount(self) -> None:
        self.query_one("#tag-name", Input).focus()

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        field = self.query_one("#tag-message", Input)
        field.disabled = not event.value
        field.set_class(not event.value, "-off")

    def action_toggle(self) -> None:
        box = self.query_one(Checkbox)
        box.value = not box.value

    def on_input_submitted(self, event: Input.Submitted) -> None:
        name = self.query_one("#tag-name", Input).value.strip()
        problem = self._validate(name)
        if problem:
            self.query_one(".problem", Static).update(problem)
            return
        annotated = self.query_one(Checkbox).value
        message = self.query_one("#tag-message", Input).value.strip() if annotated else None
        if event.input.id == "tag-name" and annotated and not message:
            self.query_one("#tag-message", Input).focus()
            return
        self.dismiss((name, message))

    def action_cancel(self) -> None:
        self.dismiss(None)


class TagPage(Page):
    VIEW = "tags"
    COLUMNS = (("TAG", 22, "left"), ("COMMIT", 0, "left"), ("ID", 9, "left"), ("AGE", 5, "right"))
    EMPTY = "No tags · n tags where you are, T in the Graph tab tags any commit"
    BINDINGS = [
        Binding("enter", "primary", "Go to"),
        Binding("space", "reveal", "In graph"),
        Binding("n", "new", "New tag"),
        Binding("d", "delete", "Delete"),
        Binding("P", "push", "Push tag"),
        Binding("o", "diff", "Diff"),
        Binding("y", "copy", "Copy"),
    ]

    def fetch(self) -> list[Tag]:
        return self.repo.tags()

    def key(self, row: Tag) -> str:
        return row.name

    def haystack(self, row: Tag) -> str:
        return f"{row.name} {row.message} {row.subject}"

    def marker(self, row: Tag) -> Text:
        return Text("◆" if row.annotated else "◇", style=p.YELLOW)

    def cells(self, row: Tag, selected: bool) -> list[Text]:
        return [
            Text(row.name, style=Style(color=p.YELLOW, bold=True)),
            Text(row.message or row.subject, style=p.TEXT if selected else p.MUTED),
            Text(row.short, style=p.BLUE),
            Text(relative_time(row.timestamp), style=p.FAINT),
        ]

    def detail(self, row: Tag | None) -> RenderableType:
        if row is None:
            return Text(self.empty_message, style=p.FAINT)
        kind = pill("annotated", p.YELLOW, p.YELLOW_TINT) if row.annotated else pill("lightweight", p.MUTED, p.MUTED_TINT)
        parts: list[RenderableType] = [_title(row.name, kind)]
        if row.annotated:
            parts += [
                Text.assemble(("tagged by ", p.MUTED), (row.tagger, p.TEXT), (f"  ·  {relative_time(row.timestamp, long=True)}", p.FAINT)),
                Text(row.message, style=p.TEXT),
            ]
        else:
            parts.append(Text("a plain name for a commit, no message of its own", style=p.FAINT))
        parts += [
            Text(),
            _buttons(("enter", "Go to", "screen.page_action('primary')"), ("o", "Diff", "screen.page_action('diff')"),
                     ("P", "Push", "screen.page_action('push')"), ("d", "Delete", "screen.page_action('delete')")),
            Text(),
            _label("points at"),
            Text.assemble((row.short, p.BLUE), (f"  {row.subject}", p.TEXT)),
            Text(row.sha, style=p.FAINT),
        ]
        return Group(*parts)

    def action_primary(self) -> None:
        row = self._selected()
        if row is not None:
            self.main.goto_rev(row.sha, f"tag {row.name}")

    def action_reveal(self) -> None:
        row = self._selected()
        if row is not None:
            self.main.reveal_commit(row.sha)

    def action_new(self) -> None:
        self.main.action_tag()

    def action_delete(self) -> None:
        row = self._selected()
        if row is None or self.main.state is None:
            return
        repo, remotes = self.repo, self.main.state.remotes
        remote = "origin" if "origin" in remotes else (remotes[0] if remotes else "")
        options = [("local", Text(" on this machine ", style=Style(color=p.TEXT, bold=True)), "the remote keeps it")]
        if remote:
            options.append(("both", Text(f" here and on {remote} ", style=Style(color=p.RED, bold=True)), "for everyone"))

        def answered(choice: str | None) -> None:
            if choice is None:
                return

            def run() -> str:
                message = repo.tag_delete(row.name)
                if choice == "both":
                    try:
                        repo.tag_delete_remote(row.name, remote)
                        message += f" (and on {remote})"
                    except GitError as error:
                        message += f"\nNot deleted on {remote}: {str(error).splitlines()[0]}"
                return message

            self.main.run_git(f"deleting tag {row.name}", run)

        body = Text.assemble(("Delete tag ", p.MUTED), (row.name, Style(color=p.YELLOW, bold=True)), (" from where?", p.MUTED))
        self.app.push_screen(ChoiceScreen("Delete tag", body, options, confirm="Delete"), answered)

    def action_push(self) -> None:
        row = self._selected()
        if row is None or self.main.state is None:
            return
        remotes = self.main.state.remotes
        if not remotes:
            self.app.notify("This repository has no remote to push to", severity="warning")
            return
        remote = "origin" if "origin" in remotes else remotes[0]
        repo = self.repo
        self.main.run_git(f"pushing tag {row.name}", lambda: repo.tag_push(row.name, remote))

    def action_diff(self) -> None:
        row = self._selected()
        if row is not None:
            self.main.open_commit_diff(row.sha, row.subject)

    def action_copy(self) -> None:
        row = self._selected()
        if row is not None:
            self.app.copy_to_clipboard(row.name)
            self.app.notify(f"Copied {row.name}", markup=False)


# ----------------------------------------------------------------- worktrees


class WorktreePage(Page):
    VIEW = "worktrees"
    COLUMNS = (("WORKTREE", 0, "left"), ("BRANCH", 22, "left"), ("CHANGES", 10, "right"))
    EMPTY = "Only this folder · n creates a worktree to work on two branches at once"
    BINDINGS = [
        Binding("enter", "primary", "Open"),
        Binding("n", "new", "New"),
        Binding("d", "remove", "Remove"),
        Binding("x", "prune", "Prune"),
        Binding("y", "copy", "Copy path"),
    ]

    def fetch(self) -> list[Worktree]:
        return self.repo.worktrees()

    def key(self, row: Worktree) -> str:
        return row.path

    def haystack(self, row: Worktree) -> str:
        return f"{row.path} {row.branch}"

    def marker(self, row: Worktree) -> Text:
        if row.current:
            return Text("●", style=p.GREEN)
        if row.prunable:
            return Text("✕", style=p.RED)
        return Text("○", style=p.MUTED)

    def cells(self, row: Worktree, selected: bool) -> list[Text]:
        name = Text()
        folder = Path(row.path)
        name.append(str(folder.parent) + os.sep, style=p.FAINT)
        name.append(folder.name, style=Style(color=p.GREEN if row.current else p.TEXT, bold=True))
        if row.main:
            name.append("  ")
            name.append_text(pill("main", p.BLUE, p.BLUE_TINT))
        if row.locked:
            name.append("  ")
            name.append_text(pill("locked", p.YELLOW, p.YELLOW_TINT))
        branch = Text(row.branch, style=p.BLUE) if row.branch else Text(f"detached {row.head[:7]}", style=p.YELLOW)
        if row.prunable:
            changes = Text("gone", style=p.RED)
        elif row.changes is None:
            changes = Text("—", style=p.FAINT)
        elif row.changes:
            changes = Text(f"~{row.changes}", style=p.YELLOW)
        else:
            changes = Text("✓ clean", style=p.FAINT)
        return [name, branch, changes]

    def detail(self, row: Worktree | None) -> RenderableType:
        if row is None:
            return Text(self.empty_message, style=p.FAINT)
        pills = Text()
        if row.current:
            pills.append_text(pill("open now", p.GREEN, p.GREEN_TINT))
        if row.main:
            pills.append(" ")
            pills.append_text(pill("main", p.BLUE, p.BLUE_TINT))
        parts: list[RenderableType] = [
            _title(Path(row.path).name, pills),
            Text(row.path, style=p.MUTED, overflow="fold"),
            Text(),
        ]
        if row.prunable:
            parts += [Text(f"✕ {row.prunable}", style=p.RED), Text("x prunes worktrees whose folders are gone", style=p.FAINT), Text()]
        if not row.current and not row.prunable:
            parts += [_buttons(("enter", "Open in mogit", "screen.page_action('primary')"), ("y", "Copy path", "screen.page_action('copy')"),
                               ("d", "Remove", "screen.page_action('remove')")), Text()]
        parts += [_label("checked out")]
        parts.append(Text(row.branch, style=Style(color=p.BLUE, bold=True)) if row.branch else Text(f"no branch (detached at {row.head[:7]})", style=p.YELLOW))
        if row.subject:
            parts.append(Text.assemble((row.head[:7], p.BLUE), (f"  {row.subject}", p.TEXT)))
        parts += [Text(), _label("uncommitted changes")]
        if row.changes is None:
            parts.append(Text("unknown", style=p.FAINT))
        else:
            parts.append(Text(f"{row.changes} file{'s' if row.changes != 1 else ''}" if row.changes else "none · clean", style=p.YELLOW if row.changes else p.GREEN))
        parts += [Text(), Text("A worktree is a second folder with its own checked-out branch, sharing this repository: work on two branches at once without stashing.", style=p.FAINT)]
        return Group(*parts)

    def action_primary(self) -> None:
        row = self._selected()
        if row is None:
            return
        if row.current:
            self.app.notify("You are in this worktree already")
        elif row.prunable or row.bare:
            self.app.notify("That worktree can't be opened", severity="warning")
        else:
            self.main.open_repo(row.path)

    def action_new(self) -> None:
        state, repo = self.main.state, self.repo
        if state is None:
            return
        busy = {Path(r.path).name: r.branch for r in self.all_rows}

        def validate(name: str) -> str | None:
            if not name:
                return "Enter a branch name"
            if not repo.valid_branch_name(name):
                return "That is not a valid branch name"
            if name in busy.values():
                return "That branch is already checked out in a worktree"
            return None

        def got_branch(name: str | None) -> None:
            if not name:
                return
            default = str(repo.root.parent / f"{repo.root.name}-{name.replace('/', '-')}")

            def got_path(path: str | None) -> None:
                if not path:
                    return
                local = state.find(name)
                remote = next((b for b in state.remote if b.leaf == name), None)
                if local is not None and not local.is_remote:
                    run = lambda: repo.worktree_add(path, name, create=False)
                elif remote is not None:
                    run = lambda: repo.worktree_add(path, name, create=True, start=remote.name)
                else:
                    run = lambda: repo.worktree_add(path, name, create=True, start="HEAD")
                self.main.run_git(f"adding worktree {name}", run, after=self.reload)

            def check_path(path: str) -> str | None:
                if not path:
                    return "Enter a folder"
                if Path(path).exists() and any(Path(path).iterdir()):
                    return "That folder exists and is not empty"
                return None

            body = Text("Folder for the new worktree (it is created for you):", style=p.MUTED)
            self.app.push_screen(PromptScreen("New worktree", body, value=default, validate=check_path, confirm="Create"), got_path)

        body = Text.assemble(
            ("Branch to check out in the new worktree. ", p.MUTED),
            ("An existing branch is used as it is; a new name starts from where you are.", p.FAINT),
        )
        selected = self.main.blist.current
        value = selected.leaf if selected is not None and not selected.is_current else ""
        self.app.push_screen(PromptScreen("New worktree", body, value=value, placeholder="feature/second-thing", validate=validate, confirm="Next"), got_branch)

    def action_remove(self) -> None:
        row = self._selected()
        if row is None:
            return
        if row.main or row.current:
            self.app.notify("The main worktree and the one you are in can't be removed from here", severity="warning")
            return
        repo = self.repo
        dirty = bool(row.changes)
        parts: list[RenderableType] = [
            Text.assemble(("Remove the worktree at ", p.MUTED), (row.path, Style(color=p.TEXT, bold=True))),
            Text(f"The branch {row.branch} is kept." if row.branch else "It is on no branch.", style=p.MUTED),
        ]
        if dirty:
            parts += [Text(), Text(f"! {row.changes} file(s) have uncommitted changes · they are lost", style=p.RED)]

        def answered(ok: bool | None) -> None:
            if ok:
                self.main.run_git("removing worktree", lambda: repo.worktree_remove(row.path, force=dirty), after=self.reload)

        self.app.push_screen(ConfirmScreen("Remove worktree", Group(*parts), confirm="Remove", danger=dirty), answered)

    def action_prune(self) -> None:
        repo = self.repo
        self.main.run_git("pruning worktrees", repo.worktree_prune, after=self.reload)

    def action_copy(self) -> None:
        row = self._selected()
        if row is not None:
            self.app.copy_to_clipboard(row.path)
            self.app.notify(f"Copied {row.path}", markup=False)


# -------------------------------------------------------------------- reflog

_ACTION_COLOURS = {
    "checkout": "BLUE", "commit": "GREEN", "commit (amend)": "YELLOW", "commit (merge)": "PURPLE",
    "commit (initial)": "GREEN", "merge": "PURPLE", "pull": "CYAN", "rebase": "ORANGE", "reset": "RED",
    "cherry-pick": "CYAN", "revert": "ORANGE",
}


class ReflogPage(Page):
    VIEW = "reflog"
    COLUMNS = (("WHEN", 6, "left"), ("WHAT", 16, "left"), ("WHAT HAPPENED", 0, "left"), ("ID", 9, "left"))
    EMPTY = "No history of HEAD yet"
    BINDINGS = [
        Binding("enter", "primary", "Go to"),
        Binding("u", "undo", "Undo to here"),
        Binding("n", "branch", "Branch here"),
        Binding("space", "reveal", "In graph"),
        Binding("o", "diff", "Diff"),
        Binding("y", "copy", "Copy id"),
    ]

    def fetch(self) -> list[ReflogEntry]:
        return self.repo.reflog()

    def key(self, row: ReflogEntry) -> str:
        return f"{row.index}:{row.sha}"

    def haystack(self, row: ReflogEntry) -> str:
        return f"{row.action} {row.message} {row.subject} {row.short}"

    def marker(self, row: ReflogEntry) -> Text:
        if row.index == 0:
            return Text("●", style=p.GREEN)
        return Text("!" if row.lost else "·", style=p.RED if row.lost else p.FAINT)

    def cells(self, row: ReflogEntry, selected: bool) -> list[Text]:
        colour = getattr(p, _ACTION_COLOURS.get(row.action, "MUTED"))
        what = Text(row.action, style=Style(color=colour, bold=True))
        story = Text()
        if row.lost:
            story.append(" lost ", style=Style(color=p.RED, bgcolor=p.RED_TINT, bold=True))
            story.append(" ")
        story.append(row.message, style=p.TEXT if selected else p.MUTED)
        return [Text(relative_time(row.timestamp), style=p.FAINT), what, story, Text(row.short, style=p.BLUE)]

    def detail(self, row: ReflogEntry | None) -> RenderableType:
        if row is None:
            return Text(self.empty_message, style=p.FAINT)
        colour = getattr(p, _ACTION_COLOURS.get(row.action, "MUTED"))
        pills = pill(row.action, colour, p.blend(colour, p.SURFACE, 0.18))
        parts: list[RenderableType] = [
            _title(row.message, pills),
            Text.assemble((row.selector, p.MUTED), (f"  ·  {relative_time(row.timestamp, long=True)}", p.FAINT)),
            Text(_when(row.timestamp), style=p.FAINT),
            Text(),
        ]
        if row.index == 0:
            parts += [Text("● This is where you are now.", style=Style(color=p.GREEN, bold=True)), Text()]
        else:
            parts += [
                _buttons(("u", "Undo to here", "screen.page_action('undo')"), ("enter", "Look", "screen.page_action('primary')"),
                         ("n", "Branch here", "screen.page_action('branch')")),
                Text(),
            ]
        if row.lost:
            parts += [
                Text("! This commit is on no branch or tag any more.", style=Style(color=p.RED, bold=True)),
                Text("git will delete it in a few weeks. n keeps it safe as a branch.", style=p.MUTED),
                Text(),
            ]
        parts += [
            _label("the commit"),
            Text.assemble((row.short, p.BLUE), (f"  {row.subject}", p.TEXT)),
            Text(),
            _label("how this works"),
            Text("Every time HEAD moved (commit, checkout, reset, rebase…) git noted where it was. "
                 "Undo to here moves your branch back to this point; uncommitted changes are kept.", style=p.FAINT),
        ]
        return Group(*parts)

    def action_primary(self) -> None:
        row = self._selected()
        if row is not None:
            self.main.goto_rev(row.sha, row.selector)

    def action_reveal(self) -> None:
        row = self._selected()
        if row is not None:
            self.main.reveal_commit(row.sha)

    def action_undo(self) -> None:
        row = self._selected()
        state = self.main.state
        if row is None or state is None:
            return
        if row.index == 0:
            self.app.notify("You are already here")
            return
        repo = self.repo
        target = state.head or "HEAD (no branch)"
        body = Group(
            Text.assemble(("Move ", p.MUTED), (target, Style(color=p.TEXT, bold=True)), (" back to ", p.MUTED), (row.short, p.BLUE)),
            Text(f"  {row.subject}", style=p.TEXT),
            Text(),
            Text("Commits made after that point leave the branch, but stay in this list so you can come back.", style=p.MUTED),
            Text("Uncommitted changes are kept (git refuses if they would be overwritten).", style=p.FAINT),
        )

        def answered(ok: bool | None) -> None:
            if ok:
                self.main.run_git(f"moving back to {row.short}", lambda: repo.reset_keep(row.sha))

        self.app.push_screen(ConfirmScreen("Undo to here", body, confirm="Move back", danger=True), answered)

    def action_branch(self) -> None:
        row = self._selected()
        state = self.main.state
        if row is None or state is None:
            return
        repo = self.repo

        def validate(name: str) -> str | None:
            if not name:
                return "Enter a branch name"
            if state.find(name) is not None:
                return "A branch with that name already exists"
            if not repo.valid_branch_name(name):
                return "That is not a valid branch name"
            return None

        def answered(name: str | None) -> None:
            if name:
                self.main.run_git(f"creating {name}", lambda: repo.branch_at(name, row.sha), after=self.reload)

        body = Text.assemble(("Keep ", p.MUTED), (row.short, p.BLUE), (f"  {row.subject}", p.TEXT),
                             ("\nas a new branch (you stay where you are)", p.MUTED))
        self.app.push_screen(PromptScreen("Branch here", body, placeholder="rescue/my-work", validate=validate), answered)

    def action_diff(self) -> None:
        row = self._selected()
        if row is not None:
            self.main.open_commit_diff(row.sha, row.subject)

    def action_copy(self) -> None:
        row = self._selected()
        if row is not None:
            self.app.copy_to_clipboard(row.sha)
            self.app.notify(f"Copied {row.sha}", markup=False)

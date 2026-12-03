"""The Run tab: start your backend, frontend or any command, and watch their logs live."""

from __future__ import annotations

import re
import threading
import time
import webbrowser
from heapq import merge

from rich.style import Style
from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.geometry import Size
from textual.screen import ModalScreen
from textual.scroll_view import ScrollView
from textual.strip import Strip
from textual.widgets import Input, Label, Static

from . import palette as p
from .render import lane_colour
from .screens import _MODAL_CSS, ChoiceScreen, ConfirmScreen, _hints
from .services import LogLine, Service, ServiceGroup, ServiceSpec, ansi_text, detect, format_uptime
from .widgets import CursorList

_URLISH = r"https?://[^\s'\"<>)\]]+"
_STATUS_CODE = r"(?<=\s)[1-5]\d\d(?=\s|$)"


# ------------------------------------------------------------------ dialogs


class ServiceScreen(ModalScreen[ServiceSpec | None]):
    DEFAULT_CSS = _MODAL_CSS + """
    ServiceScreen .dialog { width: 84; }
    ServiceScreen Label { margin-top: 1; color: $mogit-muted; }
    ServiceScreen Input { margin-top: 0; }
    """
    BINDINGS = [Binding("escape", "cancel", show=False)]

    def __init__(self, title: str, spec: ServiceSpec, taken: set[str]) -> None:
        super().__init__()
        self._title = title
        self._spec = spec
        self._taken = taken

    def compose(self) -> ComposeResult:
        dialog = Vertical(
            Static(Text("Any command you would type in a terminal. mogit runs it in the folder below and keeps its output.", style=p.MUTED)),
            Label("Name"),
            Input(self._spec.name, placeholder="backend", id="name"),
            Label("Command"),
            Input(self._spec.command, placeholder="npm run dev  ·  uv run uvicorn main:app --reload", id="command"),
            Label("Folder, from the repository root"),
            Input(self._spec.cwd, placeholder=".", id="cwd"),
            Label("Log file to follow as well (optional)"),
            Input(self._spec.log_file, placeholder="logs/app.log", id="log_file"),
            Static("", classes="problem"),
            Static(_hints(("enter", "Save"), ("tab", "Next field"), ("esc", "Cancel")), classes="hints"),
            classes="dialog",
        )
        dialog.border_title = self._title
        yield dialog

    def on_mount(self) -> None:
        self.query_one("#name" if not self._spec.name else "#command", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        values = {field: self.query_one(f"#{field}", Input).value.strip() for field in ("name", "command", "cwd", "log_file")}
        problem = ""
        if not values["name"]:
            problem = "Give it a name"
        elif values["name"] in self._taken:
            problem = "Another service already has that name"
        elif not values["command"] and not values["log_file"]:
            problem = "Enter a command, a log file, or both"
        if problem:
            self.query_one(".problem", Static).update(problem)
            return
        self.dismiss(ServiceSpec(values["name"], values["command"], values["cwd"] or ".", values["log_file"]))

    def action_cancel(self) -> None:
        self.dismiss(None)


# -------------------------------------------------------------- service list


def _state(service: Service) -> Text:
    status = service.status
    if service.spec.log_file and not service.spec.command and service.running:
        return Text.assemble(("● ", p.GREEN), ("following", p.MUTED))
    if status == "running":
        return Text.assemble(("● ", p.GREEN), ("up ", p.MUTED), (format_uptime(service.uptime), p.TEXT))
    if status == "stopping":
        return Text.assemble(("◌ ", p.YELLOW), ("stopping", p.YELLOW))
    if status == "crashed":
        code = f" ({service.exit_code})" if service.exit_code is not None else ""
        return Text.assemble(("✕ ", p.RED), (f"crashed{code}", Style(color=p.RED, bold=True)))
    if status == "exited":
        return Text.assemble(("○ ", p.MUTED), ("finished", p.MUTED))
    return Text.assemble(("○ ", p.FAINT), ("stopped", p.FAINT))


class ServiceList(CursorList):
    """The services, with an "All logs" row on top once there are two or more."""

    DEFAULT_CSS = """
    ServiceList { height: auto; max-height: 12; min-height: 3; }
    """

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self.rows: list[Service | None] = []
        self.empty_message = "No services yet · n adds your backend, frontend or any command"

    def set_services(self, services: list[Service]) -> None:
        keep = self.current
        rows: list[Service | None] = ([None] if len(services) > 1 else []) + list(services)
        self.rows = rows
        index = next((i for i, row in enumerate(rows) if row is keep), None)
        self._place(index)
        self.styles.height = max(3, min(12, len(rows) + 1 + (2 if not rows else 0)))

    def _highlighted(self) -> None:
        self.parent.source_changed()  # type: ignore[union-attr]

    def _chosen(self, row) -> None:
        self.parent.action_toggle()  # type: ignore[union-attr]

    def _columns(self, width: int) -> tuple[int, int, int, int, int]:
        name, state, url, problems = 16, 15, 26 if width > 90 else 0, 10
        command = max(0, width - 3 - name - state - url - problems)
        return name, state, url, problems, command

    def _header(self, width: int) -> Strip:
        name, state, url, problems, command = self._columns(width)
        style = Style(color=p.FAINT, bold=True)
        line = Text(style=Style(bgcolor=p.SURFACE))
        line.append("   ")
        line.append_text(self._cell(Text("SERVICE", style=style), name))
        line.append_text(self._cell(Text("STATE", style=style), state))
        line.append_text(self._cell(Text("ADDRESS", style=style), url))
        line.append_text(self._cell(Text("PROBLEMS", style=style), problems))
        line.append_text(self._cell(Text("COMMAND", style=style), command))
        return self._strip(line, width)

    def _row(self, index: int, width: int) -> Strip:
        service = self.rows[index]
        selected = index == self.cursor
        line = Text(style=Style(bgcolor=p.CURSOR if selected else p.SURFACE))
        line.append("▌" if selected else " ", style=p.BLUE if self.has_focus else p.FAINT)
        name, state, url, problems, command = self._columns(width)
        services = [s for s in self.rows if s is not None]
        if service is None:
            up = sum(1 for s in services if s.running)
            line.append("≡ ", style=p.BLUE)
            line.append_text(self._cell(Text("All logs", style=Style(color=p.TEXT, bold=True)), name))
            line.append_text(self._cell(Text(f"{up} of {len(services)} up", style=p.MUTED), state))
            line.append_text(self._cell(Text(""), url))
            errors = sum(s.errors for s in services)
            warns = sum(s.warnings for s in services)
            line.append_text(self._cell(self._problems(errors, warns), problems))
            line.append_text(self._cell(Text("everything, interleaved by time", style=p.FAINT), command))
            return self._strip(line, width)
        colour = lane_colour(services.index(service))
        line.append("■ ", style=colour)
        line.append_text(self._cell(Text(service.name, style=Style(color=p.TEXT, bold=True)), name))
        line.append_text(self._cell(_state(service), state))
        address = Text(service.url, style=Style(color=p.CYAN, underline=True)) if service.url and service.running else Text("")
        line.append_text(self._cell(address, url))
        line.append_text(self._cell(self._problems(service.errors, service.warnings), problems))
        what = service.spec.command or f"follow {service.spec.log_file}"
        where = "" if service.spec.cwd in (".", "") else f"  in {service.spec.cwd}"
        line.append_text(self._cell(Text.assemble((what, p.MUTED), (where, p.FAINT)), command))
        return self._strip(line, width)

    @staticmethod
    def _problems(errors: int, warns: int) -> Text:
        text = Text()
        if errors:
            text.append(f"✕{errors} ", style=Style(color=p.RED, bold=True))
        if warns:
            text.append(f"▲{warns}", style=p.YELLOW)
        if not errors and not warns:
            text.append("—", style=p.FAINT)
        return text


# ------------------------------------------------------------------ log view


class LogView(ScrollView, can_focus=True):
    """Log lines, wrapped to the width, drawn on demand; sticks to the bottom while you are there."""

    DEFAULT_CSS = """
    LogView { height: 1fr; background: $surface; scrollbar-size-vertical: 1; border-top: solid $mogit-border;
              border-title-color: $mogit-muted; border-subtitle-color: $mogit-faint; }
    """
    BINDINGS = [
        Binding("j", "scroll_down", show=False),
        Binding("k", "scroll_up", show=False),
        Binding("g", "scroll_home", show=False),
        Binding("G", "scroll_end", show=False),
    ]

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self.entries: list[LogLine] = []
        self.rows: list[tuple[int, int]] = []  # (entry index, first character)
        self.query_text = ""
        self.problems_only = False
        self.wrap = True
        self.show_source = False
        self.colours: dict[str, str] = {}
        self.unseen = 0
        self.follow = True  # stick to the newest line until you scroll up
        self._texts: dict[tuple[str, int], Text] = {}
        self._body_width = 80

    # ------------------------------------------------------------- data

    def keep(self, line: LogLine) -> bool:
        if self.problems_only and line.level not in ("error", "warn", "mogit"):
            return False
        return not self.query_text or self.query_text in line.plain.lower()

    def replace(self, lines: list[LogLine]) -> None:
        self.entries = [line for line in lines if self.keep(line)]
        self.unseen = 0
        self._texts.clear()
        self._relayout()
        self.follow = True
        self._stick()

    def extend(self, lines: list[LogLine]) -> None:
        kept = [line for line in lines if self.keep(line)]
        if not kept:
            return
        start = len(self.entries)
        self.entries.extend(kept)
        if len(self.entries) > 20000:
            self.entries = self.entries[-15000:]
            self._texts.clear()
            self._relayout()
        else:
            for index in range(start, len(self.entries)):
                self._layout_entry(index)
            self.virtual_size = Size(self.size.width, len(self.rows))
        if self.follow:
            self._stick()
            self.unseen = 0
        else:
            self.unseen += len(kept)
        self.refresh()

    def _stick(self) -> None:
        self.scroll_end(animate=False, immediate=True)
        self.call_after_refresh(self._stick_again)

    def _stick_again(self) -> None:
        if self.follow:  # the new size is only known after the next layout
            self.scroll_end(animate=False, immediate=True)

    def at_bottom(self) -> bool:
        return self.scroll_offset.y >= self.max_scroll_y - 1

    def scrolled(self) -> None:
        """After any manual scroll: follow again only once back at the bottom."""
        self.follow = self.at_bottom()
        if self.follow:
            self.unseen = 0

    def on_mouse_scroll_up(self, event: events.MouseScrollUp) -> None:
        self.follow = False

    def on_mouse_scroll_down(self, event: events.MouseScrollDown) -> None:
        self.call_after_refresh(self.scrolled)

    def action_scroll_up(self) -> None:
        self.follow = False
        super().action_scroll_up()

    def action_page_up(self) -> None:
        self.follow = False
        super().action_page_up()

    def action_scroll_home(self) -> None:
        self.follow = False
        super().action_scroll_home()

    def action_scroll_end(self) -> None:
        self.follow = True
        self.unseen = 0
        super().action_scroll_end()

    # ----------------------------------------------------------- layout

    def _prefix_width(self) -> int:
        tag = max((len(name) for name in self.colours), default=0) + 3 if self.show_source else 0
        return 1 + 8 + 1 + tag

    def _relayout(self) -> None:
        self.rows = []
        self._body_width = max(10, self.size.width - self._prefix_width() - 1)
        for index in range(len(self.entries)):
            self._layout_entry(index)
        self.virtual_size = Size(self.size.width, len(self.rows))
        self.refresh()

    def _layout_entry(self, index: int) -> None:
        length = len(self.entries[index].plain)
        if not self.wrap or length <= self._body_width:
            self.rows.append((index, 0))
            return
        for start in range(0, length, self._body_width):
            self.rows.append((index, start))

    def on_resize(self, event: events.Resize) -> None:
        self._relayout()
        if self.follow:
            self._stick()

    # -------------------------------------------------------- rendering

    def _text(self, line: LogLine) -> Text:
        key = (line.source, line.seq)
        cached = self._texts.get(key)
        if cached is not None:
            return cached
        if line.level == "mogit":
            text = Text(line.plain, style=Style(color=p.BLUE, italic=True), no_wrap=True)
        elif line.raw != line.plain:
            text = ansi_text(line.raw)
            if text.plain != line.plain:  # codes we don't understand: fall back to plain text
                text = Text(line.plain, no_wrap=True)
        else:
            colour = p.RED if line.level == "error" else p.YELLOW if line.level == "warn" else p.TEXT
            text = Text(line.plain, style=colour, no_wrap=True)
            text.highlight_regex(_URLISH, Style(color=p.CYAN, underline=True))
            for code_match in re.finditer(_STATUS_CODE, line.plain):
                code = code_match.group(0)
                colour = p.GREEN if code[0] in "23" else p.YELLOW if code[0] == "4" else p.RED if code[0] == "5" else p.MUTED
                text.stylize(Style(color=colour, bold=True), code_match.start(), code_match.end())
        if self.query_text:
            text.highlight_words([self.query_text], Style(bgcolor=p.blend(p.YELLOW, p.SURFACE, 0.35)), case_sensitive=False)
        if len(self._texts) > 6000:
            self._texts.clear()
        self._texts[key] = text
        return text

    def render_line(self, y: int) -> Strip:
        width = self.size.width
        blank = Style(bgcolor=p.SURFACE)
        index = y + int(self.scroll_offset.y)
        if not self.rows:
            if y == 1:
                message = "No matching lines" if (self.query_text or self.problems_only) else "Nothing logged yet · enter starts the selected service"
                return Strip(list(Text(f"  {message}", style=p.FAINT).render(self.app.console))).extend_cell_length(width, blank)
            return Strip.blank(width, blank)
        if index >= len(self.rows):
            return Strip.blank(width, blank)
        entry_index, start = self.rows[index]
        line = self.entries[entry_index]
        bg = p.SURFACE
        if line.level == "error":
            bg = p.blend(p.RED, p.SURFACE, 0.09)
        elif line.level == "warn":
            bg = p.blend(p.YELLOW, p.SURFACE, 0.05)
        prefix = Text(style=Style(bgcolor=bg))
        marker = {"error": ("▍", p.RED), "warn": ("▍", p.YELLOW)}.get(line.level, (" ", p.FAINT))
        prefix.append(marker[0], style=marker[1])
        if start == 0:
            prefix.append(time.strftime("%H:%M:%S", time.localtime(line.when)), style=p.FAINT)
            prefix.append(" ")
            if self.show_source:
                tag_width = self._prefix_width() - 10
                tag = Text(f"{line.source:<{tag_width - 1}}", style=Style(color=self.colours.get(line.source, p.MUTED), bold=True))
                prefix.append_text(tag)
                prefix.append(" ")
        else:
            prefix.append(" " * (self._prefix_width() - 1))
        text = self._text(line)
        if self.wrap:
            body = text[start : start + self._body_width]
        else:
            body = text
        row = Text(style=Style(bgcolor=bg), no_wrap=True)
        row.append_text(prefix)
        row.append_text(body)
        strip = Strip(list(row.render(self.app.console)))
        return strip.crop(0, width).extend_cell_length(width, Style(bgcolor=bg))


# ----------------------------------------------------------------- the panel


class RunPanel(Vertical):
    BINDINGS = [
        Binding("enter", "toggle", "Start/Stop"),
        Binding("r", "restart", "Restart"),
        Binding("a", "all", "All on/off"),
        Binding("n", "add", "Add"),
        Binding("e", "edit", "Edit"),
        Binding("d", "remove", "Remove"),
        Binding("o", "open", "Open URL"),
        Binding("w", "problems", "Problems only"),
        Binding("c", "clear", "Clear", show=False),
        Binding("L", "wrap", show=False),
        Binding("y", "copy", show=False),
        Binding("J", "log_scroll(6)", show=False),
        Binding("K", "log_scroll(-6)", show=False),
        Binding("space", "bottom", show=False),
    ]

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self.group: ServiceGroup | None = None
        self._seen: dict[int, int] = {}
        self._status: dict[int, str] = {}
        self._urls: dict[int, str] = {}
        self._source: object = "unset"
        self.visible_now = False

    def compose(self) -> ComposeResult:
        yield ServiceList(id="services")
        yield LogView(id="log")

    def on_mount(self) -> None:
        self.services = self.query_one(ServiceList)
        self.log_view = self.query_one(LogView)
        self.set_interval(0.25, self._poll)

    def attach(self, group: ServiceGroup) -> None:
        self.group = group
        self.services.set_services(group.services)
        self._source = "unset"
        self.source_changed()

    # ------------------------------------------------------------ polling

    def _sources(self) -> list[Service]:
        current = self.services.current if self.services.rows else None
        if self.group is None:
            return []
        if current is None:
            return list(self.group.services)
        return [current]

    def source_changed(self) -> None:
        if self.group is None:
            return
        sources = self._sources()
        key = tuple(id(s) for s in sources)
        if key == self._source:
            return
        self._source = key
        log = self.log_view
        log.show_source = len(sources) > 1
        log.colours = {s.name: lane_colour(i) for i, s in enumerate(self.group.services)}
        self._seen = {id(s): s.total for s in sources}
        if len(sources) == 1:
            lines = list(sources[0].lines)
        else:
            lines = list(merge(*(list(s.lines) for s in sources), key=lambda line: line.when))
        log.replace(lines)
        self._title()

    def _poll(self) -> None:
        group = self.group
        if group is None:
            return
        changed = False
        for service in group.services:
            key = id(service)
            before = self._status.get(key)
            if before != service.status:
                self._status[key] = service.status
                changed = True
                if service.status == "crashed" and before in ("running", None):
                    if before == "running":
                        self.app.notify(
                            f"{service.name} crashed (exit code {service.exit_code}) · 9 shows its log",
                            title="Run", severity="error", timeout=10,
                        )
            if service.url and self._urls.get(key) != service.url and service.running:
                self._urls[key] = service.url
                self.app.notify(f"{service.name} is up at {service.url} · o opens it", title="Run", markup=False)
                changed = True
        if self.visible_now:
            fresh: list[LogLine] = []
            for service in self._sources():
                seen = self._seen.get(id(service), 0)
                if service.total > seen:
                    count = min(service.total - seen, len(service.lines))
                    fresh.extend(list(service.lines)[-count:] if count else [])
                    self._seen[id(service)] = service.total
            if fresh:
                fresh.sort(key=lambda line: line.when)
                self.log_view.extend(fresh)
                changed = True
            self.services.refresh()
            if changed:
                self._title()
        if changed:
            self.screen.services_changed()  # type: ignore[attr-defined]

    def _title(self) -> None:
        sources = self._sources()
        log = self.log_view
        if not sources:
            log.border_title = "Log"
        elif len(sources) == 1:
            service = sources[0]
            log.border_title = f"{service.name} · {service.spec.command or service.spec.log_file}"
        else:
            log.border_title = "All logs"
        notes = []
        if log.problems_only:
            notes.append("problems only · w shows all")
        if log.query_text:
            notes.append(f'matching "{log.query_text}"')
        if log.unseen:
            notes.append(f"↓ {log.unseen} new · space jumps down")
        notes.append("wrap" if log.wrap else "no wrap")
        log.border_subtitle = " · ".join(notes)

    def set_filter(self, text: str) -> None:
        self.log_view.query_text = text.lower()
        self._source = "unset"
        self.source_changed()

    # ------------------------------------------------------------ actions

    def _selected(self, need: bool = True) -> Service | None:
        service = self.services.current
        if service is None and need:
            self.app.notify("Pick a service first" if self.services.rows else "No services yet · n adds one", severity="warning")
        return service

    def action_toggle(self) -> None:
        if not self.services.rows:
            self.action_add()
            return
        service = self.services.current
        if service is None:
            self.action_all()
            return
        if service.running:
            threading.Thread(target=service.stop, daemon=True).start()
        else:
            service.start()
        self._source = "unset"
        self.source_changed()

    def action_restart(self) -> None:
        targets = [self.services.current] if self.services.current is not None else (self.group.services if self.group else [])
        for service in targets:
            threading.Thread(target=service.restart, daemon=True).start()
        if targets:
            self.app.notify(f"Restarting {', '.join(s.name for s in targets)}")

    def action_all(self) -> None:
        if self.group is None or not self.group.services:
            return
        if any(not s.running for s in self.group.services):
            for service in self.group.services:
                if not service.running:
                    service.start()
            self.app.notify("Started every service")
        else:
            for service in self.group.services:
                threading.Thread(target=service.stop, daemon=True).start()
            self.app.notify("Stopping every service")
        self._source = "unset"
        self.source_changed()

    def action_add(self) -> None:
        group = self.group
        if group is None:
            return
        have = {(s.spec.command, s.spec.cwd) for s in group.services}
        taken = {s.name for s in group.services}
        found = [spec for spec in detect(group.root) if (spec.command, spec.cwd) not in have]

        def edit(spec: ServiceSpec) -> None:
            name = spec.name
            number = 2
            while name in taken:
                name, number = f"{spec.name}-{number}", number + 1
            spec.name = name

            def saved(result: ServiceSpec | None) -> None:
                if result is not None:
                    service = group.add(result)
                    self.services.set_services(group.services)
                    self.services._set_cursor(self.services.rows.index(service))
                    self.app.notify(f"Added {result.name} · enter starts it", markup=False)

            self.app.push_screen(ServiceScreen("Add a service", spec, taken), saved)

        if not found:
            edit(ServiceSpec("", "", "."))
            return
        options = [
            (str(i), Text(f" {spec.name} ", style=Style(color=p.BLUE, bgcolor=p.BLUE_TINT, bold=True)),
             f"{spec.command}{'' if spec.cwd == '.' else '  in ' + spec.cwd}")
            for i, spec in enumerate(found)
        ]
        options.append(("custom", Text(" something else… ", style=p.TEXT), "type any command"))

        def picked(key: str | None) -> None:
            if key == "custom":
                edit(ServiceSpec("", "", "."))
            elif key is not None:
                edit(found[int(key)])

        body = Text("mogit found these in your project. Pick one to check it, or add your own.", style=p.MUTED)
        self.app.push_screen(ChoiceScreen("Add a service", body, options, confirm="Use it"), picked)

    def action_edit(self) -> None:
        service = self._selected()
        group = self.group
        if service is None or group is None:
            return
        taken = {s.name for s in group.services if s is not service}
        current = ServiceSpec(service.spec.name, service.spec.command, service.spec.cwd, service.spec.log_file)

        def saved(result: ServiceSpec | None) -> None:
            if result is not None:
                group.update(service, result)
                self.services.refresh()
                self._title()
                if service.running:
                    self.app.notify("Saved · r restarts it with the new settings")

        self.app.push_screen(ServiceScreen(f"Edit {service.name}", current, taken), saved)

    def action_remove(self) -> None:
        service = self._selected()
        group = self.group
        if service is None or group is None:
            return

        def answered(ok: bool | None) -> None:
            if ok:
                group.remove(service)
                self.services.set_services(group.services)
                self._source = "unset"
                self.source_changed()

        body = Text.assemble(("Remove ", p.MUTED), (service.name, Style(color=p.TEXT, bold=True)), (" from the list?", p.MUTED))
        if service.running:
            body.append("\nIt is running and will be stopped.", style=p.YELLOW)
        self.app.push_screen(ConfirmScreen("Remove service", body, confirm="Remove", danger=service.running), answered)

    def action_open(self) -> None:
        candidates = [self.services.current] if self.services.current is not None else (self.group.services if self.group else [])
        url = next((s.url for s in candidates if s and s.url), "")
        if not url:
            self.app.notify("No address seen in the log yet", severity="warning")
            return
        webbrowser.open(url)
        self.app.notify(f"Opened {url}", markup=False)

    def action_problems(self) -> None:
        self.log_view.problems_only = not self.log_view.problems_only
        self._source = "unset"
        self.source_changed()

    def action_clear(self) -> None:
        for service in self._sources():
            service.clear()
        self._source = "unset"
        self.source_changed()

    def action_wrap(self) -> None:
        self.log_view.wrap = not self.log_view.wrap
        self.log_view._relayout()
        self._title()

    def action_copy(self) -> None:
        lines = self.log_view.entries[-300:]
        if not lines:
            return
        self.app.copy_to_clipboard("\n".join(line.plain for line in lines))
        self.app.notify(f"Copied the last {len(lines)} lines")

    def action_log_scroll(self, amount: int) -> None:
        log = self.log_view
        log.follow = False
        log.scroll_relative(y=amount, animate=False, immediate=True)
        log.scrolled()
        self._title()

    def action_bottom(self) -> None:
        self.log_view.action_scroll_end()
        self._title()

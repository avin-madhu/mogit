"""Pure Rich rendering: turns git data into styled text. No widgets here."""

from __future__ import annotations

import math

from rich.console import Group, RenderableType
from rich.style import Style
from rich.table import Table
from rich.text import Text

from . import palette as p
from .git import Branch, Detail, RepoState, relative_time

SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


def pill(label: str, fg: str, bg: str) -> Text:
    # a span, not a base style, so padding added later stays unstyled
    return Text.assemble((f" {label} ", Style(color=fg, bgcolor=bg, bold=True)))


def fuzzy(query: str, text: str) -> list[int] | None:
    """Match every space-separated token; return matched positions or None."""
    haystack = text.lower()
    positions: set[int] = set()
    for token in query.lower().split():
        start = haystack.find(token)
        if start >= 0:
            positions.update(range(start, start + len(token)))
            continue
        cursor = 0
        found: list[int] = []
        for char in token:
            cursor = haystack.find(char, cursor)
            if cursor < 0:
                return None
            found.append(cursor)
            cursor += 1
        positions.update(found)
    return sorted(positions)


# ------------------------------------------------------------ list cells


def name_text(branch: Branch, positions: list[int] | None = None) -> Text:
    name = branch.name
    text = Text(name, style=p.TEXT)
    split = name.rfind("/") + 1
    if split:
        text.stylize(p.MUTED, 0, split)
    if branch.is_remote and branch.remote:
        text.stylize(p.FAINT, 0, len(branch.remote) + 1)
    if branch.is_current:
        text.stylize(Style(color=p.GREEN, bold=True), split, len(name))
    for index in positions or ():
        text.stylize(Style(color=p.YELLOW, bold=True, underline=True), index, index + 1)
    if branch.worktree:
        text.append("  ")
        text.append_text(pill("worktree", p.MUTED, p.MUTED_TINT))
    return text


def sync_text(branch: Branch) -> Text:
    if branch.upstream_gone:
        return pill("gone", p.RED, p.RED_TINT)
    if not branch.upstream:
        return Text("○ local only", style=p.FAINT)
    if branch.ahead and branch.behind:
        return Text.assemble((f"↑{branch.ahead}", p.CYAN), " ", (f"↓{branch.behind}", p.ORANGE))
    if branch.ahead:
        return Text.assemble((f"↑{branch.ahead}", p.CYAN), (" to push", p.MUTED))
    if branch.behind:
        return Text.assemble((f"↓{branch.behind}", p.ORANGE), (" to pull", p.MUTED))
    return Text.assemble(("✓", p.GREEN), (" synced", p.MUTED))


def base_text(branch: Branch) -> Text:
    if branch.is_base:
        return pill("base", p.BLUE, p.BLUE_TINT)
    if branch.base_ahead is None:
        return Text("")
    if branch.merged:
        return pill("merged", p.PURPLE, p.PURPLE_TINT)
    text = Text()
    text.append(f"+{branch.base_ahead}", style=p.GREEN)
    if branch.base_behind:
        text.append(f" -{branch.base_behind}", style=p.ORANGE)
    return text


# --------------------------------------------------------------- top bar


def topbar(
    state: RepoState | None, repo_name: str, busy: str, frame: int, compact: bool = False
) -> RenderableType:
    left = Text(no_wrap=True, overflow="ellipsis")
    left.append(" mogit ", style=Style(color=p.BG, bgcolor=p.BLUE, bold=True))
    left.append(f"  {repo_name}", style=Style(color=p.TEXT, bold=True))
    right = Text(no_wrap=True)
    if state is not None:
        left.append("  ›  ", style=p.FAINT)
        if state.detached:
            left.append_text(pill("detached", p.YELLOW, p.YELLOW_TINT))
            left.append(f" {state.head_sha}", style=p.MUTED)
        else:
            left.append("● ", style=p.GREEN)
            left.append(state.head or "(no commits yet)", style=Style(color=p.TEXT, bold=True))
            current = state.find(state.head)
            if current is not None and (current.ahead or current.behind or current.upstream_gone):
                left.append("  ")
                left.append_text(sync_text(current))
        if state.operation:
            left.append("  ")
            left.append_text(pill(f"{state.operation} in progress", p.YELLOW, p.YELLOW_TINT))
        left.append("   ")
        changes = [
            (state.conflicts, "!", "conflicted", p.RED),
            (state.staged, "+", "staged", p.GREEN),
            (state.unstaged, "~", "modified", p.YELLOW),
            (state.untracked, "?", "untracked", p.MUTED),
        ]
        shown = [c for c in changes if c[0]]
        if not shown:
            left.append("✓ clean", style=p.FAINT)
        for count, glyph, word, color in shown:
            left.append(f"{glyph}{count}", style=Style(color=color, bold=True))
            left.append(" " if compact else f" {word}  ", style=p.MUTED)
        if state.stashes:
            left.append(f"≡{state.stashes}", style=Style(color=p.PURPLE, bold=True))
            left.append("" if compact else " stashed", style=p.MUTED)
        if state.base and not compact:
            right.append("base ", style=p.FAINT)
            right.append(state.base, style=p.MUTED)
    if busy:
        right = Text(no_wrap=True)
        right.append(f"{SPINNER[frame % len(SPINNER)]} ", style=p.YELLOW)
        right.append(busy, style=p.YELLOW)
    grid = Table.grid(expand=True)
    grid.add_column(ratio=1, no_wrap=True, overflow="ellipsis")
    grid.add_column(justify="right", no_wrap=True)
    grid.add_row(left, right)
    return grid


# ----------------------------------------------------------- detail pane


def _label(text: str, note: Text | None = None) -> Text:
    line = Text(text.upper(), style=Style(color=p.FAINT, bold=True))
    if note is not None:
        line.append("  ")
        line.append_text(note)
    return line


def divergence_bar(ahead: int, behind: int, half: int = 12) -> Text:
    def length(count: int) -> int:
        if count <= 0:
            return 0
        return max(1, min(half, round(math.log2(count + 1) / math.log2(129) * half)))

    left, right = length(behind), length(ahead)
    bar = Text()
    bar.append(f"{behind} behind ", style=p.ORANGE if behind else p.FAINT)
    bar.append("─" * (half - left), style=p.BORDER)
    bar.append("━" * left, style=p.ORANGE)
    bar.append("●", style=p.TEXT)
    bar.append("━" * right, style=p.GREEN)
    bar.append("─" * (half - right), style=p.BORDER)
    bar.append(f" {ahead} ahead", style=p.GREEN if ahead else p.FAINT)
    return bar


def _upstream_section(branch: Branch) -> list[RenderableType]:
    if branch.is_remote:
        lines: list[RenderableType] = [_label("local branch")]
        if branch.tracked_by:
            lines.append(
                Text.assemble(("checked out as ", p.MUTED), (branch.tracked_by, p.TEXT))
            )
        else:
            lines.append(
                Text.assemble(("none yet · ", p.MUTED), ("enter", p.BLUE), (" checks it out", p.MUTED))
            )
        return lines

    lines = [_label("upstream")]
    if not branch.upstream:
        lines.append(
            Text.assemble(
                ("not published · ", p.MUTED), ("P", p.BLUE), (" pushes and sets upstream", p.MUTED)
            )
        )
        return lines
    lines.append(Text(branch.upstream, style=p.TEXT))
    if branch.upstream_gone:
        lines.append(Text("✕ deleted on the remote", style=p.RED))
    elif not branch.ahead and not branch.behind:
        lines.append(Text.assemble(("✓ ", p.GREEN), ("up to date", p.MUTED)))
    else:
        status = Text()
        if branch.ahead:
            status.append(f"↑ {branch.ahead}", style=Style(color=p.CYAN, bold=True))
            status.append(" to push", style=p.MUTED)
        if branch.ahead and branch.behind:
            status.append("  ·  ", style=p.FAINT)
        if branch.behind:
            status.append(f"↓ {branch.behind}", style=Style(color=p.ORANGE, bold=True))
            status.append(" to pull", style=p.MUTED)
        lines.append(status)
    return lines


def _base_section(branch: Branch, state: RepoState, detail: Detail | None) -> list[RenderableType]:
    if branch.is_base or not state.base or branch.base_ahead is None:
        return []
    lines: list[RenderableType] = [_label(f"vs {state.base}")]
    lines.append(divergence_bar(branch.base_ahead, branch.base_behind or 0))
    if branch.merged:
        lines.append(Text("fully merged · safe to delete", style=p.PURPLE))
    elif detail is not None and detail.files is not None:
        stat = Text()
        plural = "" if detail.files == 1 else "s"
        stat.append(f"{detail.files} file{plural} changed  ", style=p.MUTED)
        stat.append(f"+{detail.insertions}", style=p.GREEN)
        stat.append(f" -{detail.deletions}", style=p.RED)
        lines.append(stat)
    return lines


def _commit_table(detail: Detail) -> Table:
    table = Table.grid(expand=True, padding=(0, 1))
    table.add_column(width=1)
    table.add_column(no_wrap=True)
    table.add_column(ratio=1, no_wrap=True, overflow="ellipsis")
    table.add_column(no_wrap=True, max_width=12, overflow="ellipsis")
    table.add_column(justify="right", no_wrap=True)
    for commit in detail.commits:
        new = commit.unique
        table.add_row(
            Text("●", style=p.GREEN) if new else Text("○", style=p.FAINT),
            Text(commit.short, style=p.BLUE if new else p.FAINT),
            Text(commit.subject, style=p.TEXT if new else p.MUTED),
            Text(commit.author.split(" ")[0], style=p.MUTED if new else p.FAINT),
            Text(relative_time(commit.timestamp), style=p.MUTED if new else p.FAINT),
        )
    return table


def cleanup_verdict(branch: Branch, state: RepoState) -> list[RenderableType]:
    """Why a branch is in the Cleanup tab, and what deleting it would cost."""
    base = state.base or "the base branch"
    lines: list[RenderableType] = [_label("clean-up")]
    if branch.upstream_gone:
        where = Text.assemble(("remote branch deleted", p.RED), (f" · was {branch.upstream}", p.MUTED))
    elif not branch.upstream:
        where = Text("never pushed · no branch on any remote", style=p.MUTED)
    else:
        where = Text.assemble(("still on the remote as ", p.MUTED), (branch.upstream, p.TEXT))
    if branch.merged:
        lines.append(Text.assemble(("✓ safe to delete", Style(color=p.GREEN, bold=True)), (f" · merged into {base}", p.MUTED)))
        lines.append(where)
        return lines
    count = branch.base_ahead
    if count:
        plural = "" if count == 1 else "s"
        what = f"{count} commit{plural} not in {base}"
    else:
        what = f"not merged into {base}"
    lines.append(Text.assemble(("! deleting loses work", Style(color=p.YELLOW, bold=True)), (f" · {what}", p.MUTED)))
    lines.append(where)
    if branch.upstream_gone or not branch.upstream:
        lines.append(Text("this machine has the only copy", style=p.RED))
    return lines


def detail_view(
    branch: Branch, state: RepoState, detail: Detail | None, *, cleanup: bool = False
) -> RenderableType:
    pills = Text(no_wrap=True)
    if branch.is_current:
        pills.append_text(pill("current", p.GREEN, p.GREEN_TINT))
    if branch.is_base:
        pills.append(" ")
        pills.append_text(pill("base", p.BLUE, p.BLUE_TINT))
    if branch.merged:
        pills.append(" ")
        pills.append_text(pill("merged", p.PURPLE, p.PURPLE_TINT))
    if branch.upstream_gone:
        pills.append(" ")
        pills.append_text(pill("gone", p.RED, p.RED_TINT))
    if branch.is_remote:
        pills.append(" ")
        pills.append_text(pill("remote", p.MUTED, p.MUTED_TINT))

    title = Table.grid(expand=True)
    title.add_column(ratio=1, overflow="fold")
    title.add_column(justify="right", no_wrap=True)
    title.add_row(Text(branch.name, style=Style(color=p.TEXT, bold=True)), pills)

    meta = Text(overflow="ellipsis", no_wrap=True)
    meta.append(branch.sha, style=p.BLUE)
    meta.append(f"  {branch.author}", style=p.MUTED)
    meta.append(f"  {relative_time(branch.timestamp, long=True)}", style=p.FAINT)

    parts: list[RenderableType] = [title, meta, Text(branch.subject, style=p.TEXT), Text()]
    if cleanup and not branch.is_remote:
        parts += [*cleanup_verdict(branch, state), Text()]
    parts += _upstream_section(branch)
    if branch.worktree:
        parts += [Text(), _label("worktree"), Text(branch.worktree, style=p.MUTED)]
    base = _base_section(branch, state, detail)
    if base:
        parts += [Text(), *base]
    parts.append(Text())
    if detail is None:
        parts += [_label("commits"), Text("loading…", style=p.FAINT)]
    elif not detail.commits:
        parts += [_label("commits"), Text("no commits", style=p.FAINT)]
    else:
        note = None
        if any(c.unique for c in detail.commits) and state.base:
            note = Text.assemble(("●", p.GREEN), (f" not in {state.base}", p.FAINT))
        parts += [_label("commits", note), _commit_table(detail)]
    return Group(*parts)


def empty_detail(message: str) -> RenderableType:
    return Text(message, style=p.FAINT)

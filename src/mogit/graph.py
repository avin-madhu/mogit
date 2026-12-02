"""Lay the commit history out as lanes. Pure data: no widgets, no colours.

Commits arrive newest first, children before parents. Each row holds one
commit; a lane is a column that is waiting for one particular commit to turn
up further down. Every screen cell is described by the directions a line
leaves it in, which then picks the box-drawing character.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .git import GraphCommit

U, D, L, R = 1, 2, 4, 8
_LINES = {
    U | D: "│",
    L | R: "─",
    U | L: "╯",
    U | R: "╰",
    D | L: "╮",
    D | R: "╭",
    U | D | L: "┤",
    U | D | R: "├",
    U | L | R: "┴",
    D | L | R: "┬",
    U | D | L | R: "┼",
}
NODE = "●"
MERGE = "○"  # a merge commit: it joins lines, it carries no work of its own


@dataclass
class RefLabel:
    kind: str  # "current", "head" (detached HEAD), "local", "remote" or "tag"
    name: str
    remotes: tuple[str, ...] = ()  # remotes whose copy of this branch is on the same commit


@dataclass
class GraphRow:
    commit: GraphCommit
    column: int  # the lane the commit sits in
    cells: list[tuple[str, int]]  # (character, lane) per screen cell; lane -1 is blank
    on_head: bool = False  # part of what is checked out now
    labels: list[RefLabel] = field(default_factory=list)
    haystack: str = ""  # lower-cased text the filter searches
    # The lines arriving from the row above, as (lane there, lane here, lane whose colour it has).
    # The flat graph does not need them; the 3D view draws its curves from them.
    above: tuple[tuple[int, int, int], ...] = ()

    @property
    def merge(self) -> bool:
        return len(self.commit.parents) > 1

    def matches(self, tokens: list[str]) -> bool:
        return all(token in self.haystack for token in tokens)


def ref_labels(commit: GraphCommit) -> list[RefLabel]:
    """The refs on a commit, the checked-out one first, a branch and its remote copy as one."""
    heads = [ref[11:] for ref in commit.refs if ref.startswith("refs/heads/")]
    remotes = [ref[13:] for ref in commit.refs if ref.startswith("refs/remotes/")]
    tags = [ref[10:] for ref in commit.refs if ref.startswith("refs/tags/")]
    current = commit.head_ref[11:] if commit.head_ref.startswith("refs/heads/") else ""
    labels: list[RefLabel] = []
    if commit.head and not current:
        labels.append(RefLabel("head", "HEAD"))
    paired: set[str] = set()
    for name in sorted(heads, key=lambda n: (n != current, n)):
        twins = [remote for remote in remotes if remote.endswith("/" + name)]
        paired.update(twins)
        labels.append(
            RefLabel(
                "current" if name == current else "local",
                name,
                tuple(twin[: -len(name) - 1] for twin in twins),
            )
        )
    labels += [RefLabel("remote", name) for name in remotes if name not in paired]
    labels += [RefLabel("tag", name) for name in tags]
    return labels


def _free(lanes: list[str | None], taken: set[int]) -> int:
    for index, want in enumerate(lanes):
        if want is None and index not in taken:
            return index
    lanes.append(None)
    return len(lanes) - 1


def layout(commits: list[GraphCommit]) -> list[GraphRow]:
    by_sha = {commit.sha: commit for commit in commits}
    reachable: set[str] = set()  # everything HEAD is built on
    stack = [commit.sha for commit in commits if commit.head]
    while stack:
        sha = stack.pop()
        if sha in reachable or sha not in by_sha:
            continue
        reachable.add(sha)
        stack.extend(by_sha[sha].parents)

    lanes: list[str | None] = []  # per lane: the commit it leads down to
    rows: list[GraphRow] = []
    last_column = 0
    born: set[int] = set()  # lanes the row above opened for a merge
    tapped: set[int] = set()  # lanes that were already running, which the row above merged from
    for commit in commits:
        arriving: list[tuple[int, int, int]] = []
        for index, want in enumerate(lanes):
            if want is None:
                continue
            end = index if want != commit.sha else -1  # -1: joins this commit, wherever it sits
            arriving.append((last_column if index in born else index, end, index))
            if index in tapped:
                arriving.append((last_column, end, index))
        mine = [index for index, want in enumerate(lanes) if want == commit.sha]
        column = mine[0] if mine else _free(lanes, set())
        masks: dict[int, int] = {}
        owner: dict[int, int] = {}

        def mark(x: int, mask: int, lane: int) -> None:
            masks[x] = masks.get(x, 0) | mask
            owner[x] = lane

        def bridge(a: int, b: int, lane: int) -> None:
            for x in range(2 * min(a, b) + 1, 2 * max(a, b)):
                if x != 2 * column:
                    mark(x, L | R, lane)

        for index, want in enumerate(lanes):  # lines that just pass this row
            if want is not None and index not in mine:
                mark(2 * index, U | D, index)

        ended = set(mine[1:])
        born, tapped = set(), set()
        for index in reversed(mine[1:]):  # branches that forked from this commit end here
            bridge(column, index, index)
            mark(2 * index, U | L, index)
            lanes[index] = None

        parents = commit.parents
        lanes[column] = parents[0] if parents else None
        for parent in parents[1:]:  # a merge: a line leaves sideways for each extra parent
            if parent in lanes and lanes.index(parent) != column:
                index = lanes.index(parent)  # that line is already on its way down
                tapped.add(index)
            else:
                index = _free(lanes, ended | {column})
                lanes[index] = parent
                born.add(index)
            bridge(column, index, index)
            mark(2 * index, D | (L if index > column else R), index)

        width = max([2 * column, *masks]) + 1
        cells: list[tuple[str, int]] = [(" ", -1)] * width
        for x, mask in masks.items():
            cells[x] = (_LINES.get(mask, "│"), owner[x])
        cells[2 * column] = (MERGE if len(parents) > 1 else NODE, column)
        while lanes and lanes[-1] is None:
            lanes.pop()

        labels = ref_labels(commit)
        names = " ".join(label.name for label in labels)
        rows.append(
            GraphRow(
                commit,
                column,
                cells,
                on_head=commit.sha in reachable,
                labels=labels,
                haystack=f"{commit.sha} {commit.subject} {commit.author} {names}".lower(),
                above=tuple(
                    dict.fromkeys((start, column if end < 0 else end, lane) for start, end, lane in arriving)
                ),
            )
        )
        last_column = column
    return rows

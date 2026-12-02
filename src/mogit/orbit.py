"""The commit graph in 3D: the same commits and lanes as the flat graph, as a turning tower.

The first lane is the spine. Every other lane winds around it as a helix, so
a branch leaves the spine, spirals beside it and curves back in where it was
merged. Lines are drawn with braille dots (2 x 4 to a cell), which keeps them
thin, and fade with distance. Commits, their labels and the two heads-up
lines are ordinary text laid on top.

The widget owns no data: it draws whatever the flat graph list holds and moves
that list's cursor, so every key and action behaves the same in both views.
"""

from __future__ import annotations

import math
import time

from rich.segment import Segment
from rich.style import Style
from textual import events
from textual.binding import Binding
from textual.message import Message
from textual.strip import Strip
from textual.widget import Widget

from . import palette as p
from .git import relative_time
from .graph import GraphRow

_GOLDEN = 2.399963  # the golden angle: any number of lanes spread evenly around the spine
_TWIST = 0.3  # how far a lane winds around the spine per commit, in radians
_PITCH = 0.42  # the camera looks down a little, so rings read as ellipses
_SPIN = 0.42  # radians per second
_CAGE_EVERY = 3  # a ring around the tower every so many commits
_RING = 1.22  # cage radius, in tower radii
_SPIRE = 7.0  # height of the cone above the newest commit, in commits
_LEVELS = 8  # brightness steps per colour: 0-1 flare, 2 full, 3-7 fading with distance
_HUES = 7
_CAGE, _SCAN, _DUST = _HUES, _HUES + 1, _HUES + 2

# braille dot bits, indexed [y & 3][x & 1]
_DOTS = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))


def _polar(lane: int) -> tuple[float, float]:
    """Where a lane stands around the spine: (radius 0..1, angle)."""
    if lane == 0:
        return 0.0, 0.0
    return (1.0, 0.62, 0.82)[((lane - 1) // 6) % 3], (lane - 1) * _GOLDEN


def _dust(count: int = 44) -> list[tuple[float, float, float]]:
    """Fixed specks around the tower: (angle, radius in tower radii, height 0..1)."""
    specks = []
    seed = 7
    for _ in range(count):
        seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
        angle = seed / 0x7FFFFFFF * math.tau
        seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
        radius = 1.5 + seed / 0x7FFFFFFF * 1.3
        seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
        specks.append((angle, radius, seed / 0x7FFFFFFF))
    return specks


_SPECKS = _dust()


class OrbitView(Widget, can_focus=True):
    """A rotating 3D drawing of the commit graph. Click a commit to select it."""

    DEFAULT_CSS = """
    OrbitView {
        background: $surface;
    }
    """
    FPS = 15

    BINDINGS = [
        Binding("up,k", "move(-1)", show=False),
        Binding("down,j", "move(1)", show=False),
        Binding("pageup", "move(-8)", show=False),
        Binding("pagedown", "move(8)", show=False),
        Binding("home,g", "jump(0)", show=False),
        Binding("end,G", "jump(-1)", show=False),
        Binding("h", "head", show=False),
        Binding("right_square_bracket", "tip(1)", show=False),
        Binding("left_square_bracket", "tip(-1)", show=False),
        Binding("left", "orbit(-1)", show=False),
        Binding("right", "orbit(1)", show=False),
        Binding("space", "spin", show=False),
    ]

    class Chosen(Message):
        """A commit was double-clicked."""

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self.source = None  # the GraphList whose rows and cursor are drawn
        self.playing = False
        self.spinning = True
        self._angle = 0.6
        self._camera = 0.0  # the row the camera is level with
        self._clock = 0.0
        self._last = 0.0
        self._strips: list[Strip] = []
        self._styles: list[Style] = []
        self._blank = Style()
        self._hits: list[tuple[int, int, int, int]] = []  # (row on screen, first x, last x, commit index)
        self._picked = False  # the last click landed on a commit

    # ------------------------------------------------------------- state

    def on_mount(self) -> None:
        self.retheme()
        self.set_interval(1 / self.FPS, self._step)

    def retheme(self) -> None:
        """Rebuild the colour table from the active theme."""
        hues = (p.BLUE, p.PURPLE, p.GREEN, p.ORANGE, p.CYAN, p.YELLOW, p.RED)  # as in the flat graph
        bases = [*hues, p.blend(p.BLUE, p.FAINT, 0.35), p.blend(p.CYAN, p.BLUE, 0.5), p.FAINT]
        styles: list[Style] = []
        for index, base in enumerate(bases):
            for level in range(_LEVELS):
                if level == 0:
                    colour = p.blend(p.TEXT, base, 0.7)
                elif level == 1:
                    colour = p.blend(p.TEXT, base, 0.35)
                else:
                    colour = p.blend(base, p.SURFACE, 1.0 - 0.15 * (level - 2))
                if index == _DUST:
                    colour = p.blend(colour, p.SURFACE, 0.7)
                styles.append(Style(color=colour, bgcolor=p.SURFACE))
        self._styles = styles
        self._blank = Style(bgcolor=p.SURFACE)
        self._draw()

    def sync(self, *, snap: bool = False) -> None:
        """The rows or the cursor changed. ``snap`` jumps the camera instead of gliding."""
        if snap and self.source is not None:
            self._camera = float(self.source.cursor)
        if not self.playing:
            if self.source is not None:
                self._camera = float(self.source.cursor)
            self._draw()

    def _step(self) -> None:
        now = time.monotonic()
        elapsed, self._last = min(0.25, now - self._last), now
        if not self.playing or self.source is None:
            return
        self._clock += elapsed
        if self.spinning:
            self._angle += elapsed * _SPIN
        gap = self.source.cursor - self._camera
        if abs(gap) > 30:  # a long jump: cut most of the way, glide the rest
            self._camera = self.source.cursor - math.copysign(10, gap)
            gap = self.source.cursor - self._camera
        self._camera += gap * min(1.0, elapsed * 8)
        self._draw()

    # ----------------------------------------------------------- actions

    def action_move(self, delta: int) -> None:
        self.source.action_move(delta)
        self.sync()

    def action_jump(self, index: int) -> None:
        self.source.action_jump(index)
        self.sync()

    def action_head(self) -> None:
        self.source.action_head()
        self.sync()

    def action_tip(self, step: int) -> None:
        self.source.action_tip(step)
        self.sync()

    def action_orbit(self, direction: int) -> None:
        """Turn the tower by hand."""
        self._angle += direction * 0.3
        self.sync()

    def action_spin(self) -> None:
        """Pause or resume the rotation."""
        self.spinning = not self.spinning
        self.sync()

    def on_resize(self, event: events.Resize) -> None:
        self._draw()

    def on_focus(self) -> None:
        self._draw()

    def on_blur(self) -> None:
        self._draw()

    def on_mouse_scroll_down(self, event: events.MouseScrollDown) -> None:
        self.action_move(1)

    def on_mouse_scroll_up(self, event: events.MouseScrollUp) -> None:
        self.action_move(-1)

    def on_click(self, event: events.Click) -> None:
        if getattr(event, "chain", 1) >= 2:
            # The first click already selected a commit and the camera is gliding to
            # it, so the second click lands somewhere else. It still means that commit.
            if self._picked:
                self.post_message(self.Chosen())
            return
        best: tuple[int, int] | None = None
        for row, first, last, index in self._hits:
            if row == event.y and first - 1 <= event.x <= last + 1:
                distance = 0 if first <= event.x <= last else 1
                if best is None or distance < best[0]:
                    best = (distance, index)
        self._picked = best is not None
        if best is not None:
            self.source._set_cursor(best[1])
            self.sync()

    # --------------------------------------------------------- rendering

    def render_line(self, y: int) -> Strip:
        if y < len(self._strips):
            return self._strips[y]
        return Strip.blank(self.size.width, self._blank)

    def _draw(self) -> None:
        width, height = self.size
        source = self.source
        if width < 16 or height < 6 or not self._styles or source is None:
            self._strips = []
            self.refresh()
            return
        rows: list[GraphRow] = source.rows
        cursor = source.cursor
        cells = width * height
        bits = [0] * cells
        depth = [1e9] * cells
        keys = [0] * cells

        # ---- camera
        pw, ph = width * 2, height * 4
        unit = 5.0 if height >= 20 else 4.0  # dots per commit
        radius = min(0.29 * pw, 0.5 * ph) / unit
        far = 2.6 * radius + 6.0
        cx, cy = pw * 0.38, ph * 0.42
        cam = self._camera
        clock = self._clock
        cs, sn = math.cos(self._angle), math.sin(self._angle)
        cp, sp = math.cos(_PITCH), math.sin(_PITCH)
        span = ph / unit * 0.62 / cp + 3
        top, bottom = cam - span, cam + span
        count = len(rows)
        first = max(0, int(top))
        last = min(count - 1, int(bottom) + 1)
        ring = radius * _RING
        span_r = 2 * ring
        cos, sin, tau = math.cos, math.sin, math.tau
        dots = _DOTS

        def plot(x: float, y: float, z: float, hue: int, flare: int = 0, back: float = 0.0, wide: bool = False) -> None:
            """One dot at a point of the scene. ``back`` pushes it behind the graph's own lines."""
            zr = z * cs - x * sn
            yr = y - cam
            f = far / (far + yr * sp + zr * cp) * unit
            px = int(cx + (x * cs + z * sn) * f)
            py = int(cy + (yr * cp - zr * sp) * f)
            if px < 0 or py < 0 or px >= pw - 1 or py >= ph:
                return
            cell = (py >> 2) * width + (px >> 1)
            bits[cell] |= dots[py & 3][px & 1]
            near = zr + back
            if near < depth[cell]:
                depth[cell] = near
                level = 2 + int((zr + ring) / span_r * 5.99) - flare
                keys[cell] = hue * _LEVELS + (0 if level < 0 else 7 if level > 7 else level)
            if wide and zr < 0:  # the half that faces you is drawn heavier
                px += 1
                cell = (py >> 2) * width + (px >> 1)
                bits[cell] |= dots[py & 3][px & 1]
                if near < depth[cell]:
                    depth[cell] = near
                    keys[cell] = keys[(py >> 2) * width + ((px - 1) >> 1)]

        def stroke(
            x0: float, y0: float, z0: float, x1: float, y1: float, z1: float,
            hue: int, flare: int = 0, wide: bool = False,
        ) -> None:
            """A solid line between two points of the scene."""
            za = z0 * cs - x0 * sn
            ya = y0 - cam
            fa = far / (far + ya * sp + za * cp) * unit
            ax, ay = cx + (x0 * cs + z0 * sn) * fa, cy + (ya * cp - za * sp) * fa
            zb = z1 * cs - x1 * sn
            yb = y1 - cam
            fb = far / (far + yb * sp + zb * cp) * unit
            bx, by = cx + (x1 * cs + z1 * sn) * fb, cy + (yb * cp - zb * sp) * fb
            if (ax < 0 and bx < 0) or (ay < 0 and by < 0) or (ax >= pw and bx >= pw) or (ay >= ph and by >= ph):
                return
            steps = int(max(abs(bx - ax), abs(by - ay))) + 1
            if steps > 400:
                return
            dx, dy, dz = (bx - ax) / steps, (by - ay) / steps, (zb - za) / steps
            for step in range(steps):
                px, py = int(ax + dx * step), int(ay + dy * step)
                if px < 0 or py < 0 or px >= pw - 1 or py >= ph:
                    continue
                zr = za + dz * step
                level = 2 + int((zr + ring) / span_r * 5.99) - flare
                key = hue * _LEVELS + (0 if level < 0 else 7 if level > 7 else level)
                cell = (py >> 2) * width + (px >> 1)
                bits[cell] |= dots[py & 3][px & 1]
                if zr < depth[cell]:
                    depth[cell] = zr
                    keys[cell] = key
                if wide and zr < 0:  # the half that faces you is drawn heavier
                    cell = (py >> 2) * width + ((px + 1) >> 1)
                    bits[cell] |= dots[py & 3][(px + 1) & 1]
                    if zr < depth[cell]:
                        depth[cell] = zr
                        keys[cell] = key

        # ---- the frame around the graph: cage, spire, floor, axis and dust, always behind it
        body_top, body_bottom = 0.0, count - 1 + 1.5
        lo, hi = max(top, body_top), min(bottom, body_bottom)
        level_y = math.ceil(lo / _CAGE_EVERY) * _CAGE_EVERY
        while level_y <= hi:  # rings
            for step in range(64):
                angle = step * tau / 64
                plot(ring * cos(angle), level_y, ring * sin(angle), _CAGE, 0, 1000.0)
            level_y += _CAGE_EVERY
        for strut in range(8):  # struts
            angle = strut * tau / 8
            x, z = ring * cos(angle), ring * sin(angle)
            y = math.ceil(lo * 2) / 2
            while y <= hi:
                plot(x, y, z, _CAGE, 0, 1000.0)
                y += 0.5
        if top < body_top:  # the spire above the newest commit
            for strut in range(8):
                angle = strut * tau / 8
                x, z = ring * cos(angle), ring * sin(angle)
                for step in range(1, 30):
                    t = step / 30
                    plot(x * (1 - t), -_SPIRE * t, z * (1 - t), _CAGE, 0, 1000.0)
            for band in (0.25, 0.5, 0.75):
                reach = ring * (1 - band)
                for step in range(int(48 * (1 - band)) + 8):
                    angle = step * tau / (int(48 * (1 - band)) + 8) + clock * 0.4 * (1 + band)
                    plot(reach * cos(angle), -_SPIRE * band, reach * sin(angle), _CAGE, 0, 1000.0)
            plot(0.0, -_SPIRE, 0.0, _SCAN, 2, 1000.0, True)
        if bottom > body_bottom:  # the floor under the first commit
            for band in (0.5, 1.0, 1.5, 2.0, 2.6):
                reach = ring * band
                steps = int(40 * band) + 16
                for step in range(steps):
                    angle = step * tau / steps
                    plot(reach * cos(angle), body_bottom, reach * sin(angle), _CAGE, 0, 1000.0)
            for spoke in range(16):
                angle = spoke * tau / 16
                x, z = cos(angle), sin(angle)
                for step in range(2, 27):
                    reach = ring * step * 0.1
                    plot(reach * x, body_bottom, reach * z, _CAGE, 0, 1000.0)
        y = math.ceil(max(top, -_SPIRE) * 2) / 2
        while y <= min(bottom, body_bottom):  # the axis
            plot(0.0, y, 0.0, _CAGE, 0, 1000.0)
            y += 0.5
        drift = clock * 0.3
        for angle, reach, height_at in _SPECKS:  # dust, drifting down
            angle += clock * 0.05 * (reach - 2.0)
            plot(
                radius * reach * cos(angle),
                top + (height_at * 2 * span + drift * reach) % (2 * span),
                radius * reach * sin(angle),
                _DUST, 0, 1000.0,
            )

        # ---- the selected commit: a scanner ring at its level and two gyroscope rings around it
        if rows:
            beat = ring * (1.0 + 0.03 * sin(clock * 3.0))
            sweep = clock * 1.3
            px, pz = beat, 0.0
            for step in range(1, 57):
                angle = step * tau / 56
                x, z = beat * cos(angle), beat * sin(angle)
                lit = (angle - sweep) % tau < 0.6  # a bright arc runs round the ring
                stroke(px, cursor, pz, x, cursor, z, _SCAN, 2 if lit else 0, lit)
                px, pz = x, z
            reach = ring * 1.32
            for tilt, turn, steps in ((0.55, clock * 0.8, 110), (-0.8, -clock * 0.55, 110)):
                ct, st = cos(tilt), sin(tilt)
                cq, sq = cos(turn), sin(turn)
                for step in range(steps):
                    if step % 4 == 3:
                        continue  # dashed
                    angle = step * tau / steps
                    x, lift, z = reach * cos(angle), reach * sin(angle) * st, reach * sin(angle) * ct
                    plot(x * cq + z * sq, cursor + lift, z * cq - x * sq, _SCAN, 0, 500.0)

        # ---- the lines between commits
        if not source.flat:
            wave = clock * 6.0  # a flare runs up every line, towards the newest commit
            for index in range(max(1, first), last + 1):
                for start, end, lane in rows[index].above:
                    r0, t0 = _polar(start)
                    r1, t1 = _polar(end)
                    hue = lane % _HUES
                    if start == end:
                        steps, turn = (1 if r0 == 0.0 else 3), 0.0
                    else:
                        steps = 9
                        if r0 == 0.0:
                            t0 = t1
                        elif r1 == 0.0:
                            t1 = t0
                        turn = (t1 - t0 + math.pi) % tau - math.pi  # the short way round
                    y = index - 1.0
                    angle = t0 + _TWIST * y
                    px, pz = r0 * radius * cos(angle), r0 * radius * sin(angle)
                    for step in range(1, steps + 1):
                        t = step / steps
                        ease = t * t * (3 - 2 * t)
                        ny = index - 1 + t
                        reach = (r0 + (r1 - r0) * ease) * radius
                        angle = t0 + turn * ease + _TWIST * ny
                        x, z = reach * cos(angle), reach * sin(angle)
                        phase = (ny + wave) % 13.0
                        stroke(px, y, pz, x, ny, z, hue, 2 if phase < 0.7 else 1 if phase < 1.5 else 0, True)
                        px, y, pz = x, ny, z

        # ---- every commit: a small ring around it, and a spoke back to the spine
        halo = radius * 0.11
        for index in range(first, last + 1):
            row = rows[index]
            r, angle = _polar(row.column)
            angle += _TWIST * index
            x, z = r * radius * cos(angle), r * radius * sin(angle)
            hue = row.column % _HUES
            flare = 1 if index == cursor or row.commit.head else 0
            for step in range(12):
                around = step * tau / 12 + clock
                plot(x + halo * cos(around), index, z + halo * sin(around), hue, flare, 0.0)
            if r:
                for step in range(2, 10):
                    plot(x * step * 0.1, index, z * step * 0.1, hue, -2, 200.0)

        # ---- compose: braille first, then commits, labels and the heads-up lines
        styles, blank = self._styles, self._blank
        chars = [" "] * cells
        looks = [blank] * cells
        for cell in range(cells):
            if bits[cell]:
                chars[cell] = chr(0x2800 + bits[cell])
                looks[cell] = styles[keys[cell]]

        def write(x: int, y: int, text: str, style: Style) -> int:
            """Put ``text`` at a cell, clipped to the row; returns the x after it."""
            if y < 0 or y >= height:
                return x
            base = y * width
            for char in text:
                if 0 <= x < width:
                    chars[base + x] = char
                    looks[base + x] = style
                x += 1
            return x

        nodes: list[tuple[float, int, int, int]] = []  # (distance, x, y, commit index)
        for index in range(first, last + 1):
            r, theta = _polar(rows[index].column)
            theta += _TWIST * index
            x, z = r * radius * cos(theta), r * radius * sin(theta)
            zr = z * cs - x * sn
            yr = index - cam
            f = far / (far + yr * sp + zr * cp) * unit
            px, py = int(cx + (x * cs + z * sn) * f), int(cy + (yr * cp - zr * sp) * f)
            if 0 <= px < pw and 4 <= py < ph - 4:  # the first and last rows belong to the heads-up lines
                nodes.append((zr, px >> 1, py >> 2, index))

        hits: list[tuple[int, int, int, int]] = []
        for zr, x, y, index in sorted(nodes, reverse=True):  # far to near: the nearest ends up on top
            row = rows[index]
            if index == cursor:
                style = Style(color=p.TEXT, bgcolor=p.CURSOR, bold=True)
            elif row.commit.head:
                style = Style(color=p.GREEN, bgcolor=p.SURFACE, bold=True)
            else:
                level = 2 + int((zr + radius) / (2 * radius) * 4.99)
                style = styles[(row.column % _HUES) * _LEVELS + level] + Style(bold=True)
            write(x, y, "○" if row.merge else "●", style)
            hits.append((y, x, x, index))

        taken: dict[int, list[tuple[int, int]]] = {}

        def label(index: int, x: int, y: int, zr: float) -> None:
            row = rows[index]
            selected = index == cursor
            near = zr < radius * 0.25
            parts: list[tuple[str, Style]] = []
            for ref in row.labels[:2]:
                if ref.kind == "current":
                    text, colour, tint = f" ● {ref.name} ", p.GREEN, p.GREEN_TINT
                elif ref.kind == "head":
                    text, colour, tint = " ● HEAD ", p.YELLOW, p.YELLOW_TINT
                elif ref.kind == "local":
                    text, colour, tint = f" {ref.name} ", p.BLUE, p.BLUE_TINT
                elif ref.kind == "tag":
                    text, colour, tint = f" {ref.name} ", p.YELLOW, p.YELLOW_TINT
                else:
                    text, colour, tint = f" {ref.name} ", p.MUTED, p.MUTED_TINT
                if near or selected:
                    parts.append((text, Style(color=colour, bgcolor=tint, bold=True)))
                else:  # at the back of the tower: there, but quiet
                    parts.append((text, Style(color=p.FAINT, bgcolor=p.SURFACE)))
            if len(row.labels) > 2:
                parts.append((f" +{len(row.labels) - 2}", Style(color=p.FAINT, bgcolor=p.SURFACE)))
            if selected:
                bar = Style(color=p.BLUE, bgcolor=p.CURSOR, bold=True)
                parts.append((f" {row.commit.short} ", bar))
                parts.append((f"{row.commit.subject[:34]} ", Style(color=p.TEXT, bgcolor=p.CURSOR)))
            if not parts:
                return
            start = x + 2
            end = min(width, start + sum(len(text) for text, _ in parts))
            if end - start < 4 or any(a < end and start < b for a, b in taken.get(y, ())):
                return
            taken.setdefault(y, []).append((start - 1, end + 1))
            at = start
            for text, style in parts:
                at = write(at, y, text, style)
            hits.append((y, start, end - 1, index))

        order = sorted(nodes, key=lambda node: (node[3] != cursor, not rows[node[3]].commit.head, node[0]))
        for zr, x, y, index in order:
            label(index, x, y, zr)
        self._hits = hits

        # ---- heads-up lines
        hint = Style(color=p.FAINT, bgcolor=p.SURFACE)
        at = write(1, 0, " 3D ", Style(color=p.BG, bgcolor=p.BLUE, bold=True))
        spin = "pause" if self.spinning else "spin"
        write(at + 1, 0, f"←→ turn · space {spin} · click a commit · z flat graph"[: width - at - 2], hint)
        if rows and 0 <= cursor < len(rows):
            row = rows[cursor]
            commit = row.commit
            count = f" {cursor + 1}/{len(rows)} "
            write(width - len(count), 0, count, hint)
            bar = Style(color=p.TEXT, bgcolor=p.CURSOR)
            write(0, height - 1, " " * width, bar)
            at = write(0, height - 1, "▌", Style(color=p.BLUE if self.has_focus else p.FAINT, bgcolor=p.CURSOR))
            at = write(at + 1, height - 1, commit.short, Style(color=p.BLUE, bgcolor=p.CURSOR, bold=True))
            tail = f"{commit.author.split(' ')[0]} · {relative_time(commit.timestamp)} "
            room = width - at - len(tail) - 4
            write(at + 2, height - 1, commit.subject[: max(0, room)], Style(color=p.TEXT, bgcolor=p.CURSOR, bold=commit.head))
            if room > 8:
                write(width - len(tail), height - 1, tail, Style(color=p.MUTED, bgcolor=p.CURSOR))
        else:
            write(3, 2, source.empty_message, hint)

        strips: list[Strip] = []
        for y in range(height):
            segments: list[Segment] = []
            start, stop = y * width, (y + 1) * width
            run, look = start, looks[start]
            for cell in range(start + 1, stop + 1):
                current = looks[cell] if cell < stop else None
                if current is not look:
                    segments.append(Segment("".join(chars[run:cell]), look))
                    run, look = cell, current
            strips.append(Strip(segments, width))
        self._strips = strips
        self.refresh()

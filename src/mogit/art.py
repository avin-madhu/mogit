"""The art tile: a tiny software 3D renderer drawing shaded, z-buffered ASCII.

Each shape is a cloud of surface points with normals.  Every frame the cloud
is rotated, lit, projected and splatted into a character grid: the character
comes from the brightness, the colour from the point's hue and the theme.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Callable

from rich.segment import Segment
from rich.style import Style
from textual import events
from textual.message import Message
from textual.strip import Strip
from textual.widget import Widget

from . import palette as p

RAMP = ".,-~:;=!*#$@"
LEVELS = len(RAMP)
HUES = 14  # two hue slots per accent colour, so neighbours blend

# hue slots that land exactly on one accent colour
H_BLUE, H_PURPLE, H_RED, H_ORANGE, H_YELLOW, H_GREEN, H_CYAN = 0, 2, 4, 6, 8, 10, 12

# x, y, z, normal x, normal y, normal z, hue slot
Point = tuple[float, float, float, float, float, float, int]
Vec = tuple[float, float, float]


@dataclass
class Shape:
    name: str
    label: str
    points: list[Point]
    half_width: float  # extents on screen, used to fit the shape to the tile
    half_height: float
    long: bool = False  # lies along the x axis and rolls around it, instead of tumbling


# ------------------------------------------------------------ geometry


def _norm(v: Vec) -> Vec:
    length = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]) or 1.0
    return (v[0] / length, v[1] / length, v[2] / length)


def _cross(a: Vec, b: Vec) -> Vec:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _tube(
    curve: Callable[[float], Vec],
    start: float,
    end: float,
    steps: int,
    ring: int,
    radius: float,
    hue: int | Callable[[float], int],
    closed: bool = False,
) -> list[Point]:
    """Sweep a circle of ``radius`` along ``curve(t)`` for t in [start, end]."""
    points: list[Point] = []
    steps = max(2, steps)
    ring = max(4, ring)
    span = end - start
    eps = span / steps * 0.5
    circle = [(math.cos(math.tau * j / ring), math.sin(math.tau * j / ring)) for j in range(ring)]
    for i in range(steps if closed else steps + 1):
        fraction = i / steps
        t = start + span * fraction
        cx, cy, cz = curve(t)
        ax, ay, az = curve(t - eps)
        bx, by, bz = curve(t + eps)
        tangent = _norm((bx - ax, by - ay, bz - az))
        reference = (1.0, 0.0, 0.0) if abs(tangent[0]) < 0.6 else (0.0, 1.0, 0.0)
        n1 = _norm(_cross(tangent, reference))
        n2 = _cross(tangent, n1)
        slot = hue(fraction) if callable(hue) else hue
        for ca, sa in circle:
            nx = ca * n1[0] + sa * n2[0]
            ny = ca * n1[1] + sa * n2[1]
            nz = ca * n1[2] + sa * n2[2]
            points.append((cx + radius * nx, cy + radius * ny, cz + radius * nz, nx, ny, nz, slot))
    return points


def _sphere(center: Vec, radius: float, hue: int, rings: int, segments: int) -> list[Point]:
    cx, cy, cz = center
    points: list[Point] = [
        (cx, cy + radius, cz, 0.0, 1.0, 0.0, hue),
        (cx, cy - radius, cz, 0.0, -1.0, 0.0, hue),
    ]
    for i in range(1, rings):
        latitude = math.pi * i / rings
        ny, around = math.cos(latitude), math.sin(latitude)
        for j in range(segments):
            longitude = math.tau * (j + 0.5 * (i % 2)) / segments
            nx, nz = around * math.cos(longitude), around * math.sin(longitude)
            points.append((cx + radius * nx, cy + radius * ny, cz + radius * nz, nx, ny, nz, hue))
    return points


# -------------------------------------------------------------- shapes
#
# Long shapes are built along the x axis so they fill a wide, short tile.


def _branches(q: float) -> list[Point]:
    """A commit graph in 3D: a trunk, with branches leaving it and merging back."""
    points: list[Point] = []
    rings, segments = max(4, round(8 * q)), max(8, round(16 * q))

    def commit(center: Vec, hue: int, size: float) -> None:
        points.extend(_sphere(center, size, hue, rings, segments))

    xs = [-4.3 + 8.6 * i / 9 for i in range(10)]  # the trunk's commits
    points += _tube(lambda t: (t, 0.0, 0.0), -4.6, 4.6, round(80 * q), 6, 0.09, H_BLUE)
    for x in xs:
        commit((x, 0.0, 0.0), H_BLUE, 0.33)

    # azimuth, start x, end x, reach, hue, merges back?, commit positions (0..1)
    branches = [
        (0.3, xs[1], xs[5], 1.5, H_PURPLE, True, (0.28, 0.5, 0.72)),
        (2.5, xs[6], 4.55, 1.3, H_GREEN, False, (0.45, 0.72, 1.0)),
        (4.4, xs[0], xs[3], 1.25, H_ORANGE, True, (0.35, 0.65)),
        (5.5, xs[4], xs[7], 1.5, H_CYAN, True, (0.3, 0.52, 0.74)),
        (1.6, xs[2], xs[2] + 2.0, 1.15, H_RED, False, (0.6, 1.0)),
        (3.5, xs[8], 4.6, 1.0, H_YELLOW, False, (0.55, 1.0)),
        (1.0, xs[5], xs[8], 1.3, H_PURPLE + 1, True, (0.4, 0.68)),
    ]
    for azimuth, x0, x1, reach, hue, merges, commits in branches:
        ca, sa = math.cos(azimuth), math.sin(azimuth)

        def curve(s: float, x0=x0, x1=x1, reach=reach, merges=merges, ca=ca, sa=sa) -> Vec:
            s = max(0.0, min(1.0, s))
            if merges:
                out = reach * math.sin(math.pi * s) ** 0.8
            else:
                out = reach * math.sin(math.pi / 2 * min(1.0, s * 1.5))
            return (x0 + (x1 - x0) * s, out * ca, out * sa)

        points += _tube(curve, 0.0, 1.0, round(46 * q), 6, 0.08, hue)
        for s in commits:
            commit(curve(s), hue, 0.28)
    return points


def _knot(q: float) -> list[Point]:
    """A trefoil knot, coloured all the way round the accent wheel."""

    def curve(t: float) -> Vec:
        return (
            math.sin(t) + 2 * math.sin(2 * t),
            math.cos(t) - 2 * math.cos(2 * t),
            -math.sin(3 * t),
        )

    return _tube(
        curve, 0.0, math.tau, round(260 * q), round(22 * q), 0.62,
        lambda f: int(f * HUES) % HUES, closed=True,
    )


def _donut(q: float) -> list[Point]:
    def curve(t: float) -> Vec:
        return (2.0 * math.cos(t), 0.0, 2.0 * math.sin(t))

    return _tube(
        curve, 0.0, math.tau, round(124 * q), round(36 * q), 0.95,
        lambda f: int(f * HUES) % HUES, closed=True,
    )


def _helix(q: float) -> list[Point]:
    """A double helix with paired rungs."""
    turns, length, reach = 3.4, 4.2, 1.1
    points: list[Point] = []

    def strand(offset: float) -> Callable[[float], Vec]:
        def curve(t: float) -> Vec:
            angle = t * turns * math.pi + offset
            return (t * length, reach * math.cos(angle), reach * math.sin(angle))

        return curve

    first, second = strand(0.0), strand(math.pi)
    points += _tube(first, -1.0, 1.0, round(190 * q), round(10 * q), 0.22, H_BLUE)
    points += _tube(second, -1.0, 1.0, round(190 * q), round(10 * q), 0.22, H_PURPLE)
    pairs = [(H_GREEN, H_YELLOW), (H_RED, H_CYAN), (H_YELLOW, H_GREEN), (H_CYAN, H_RED)]
    rungs = 25
    for index in range(rungs):
        t = -0.94 + 1.88 * index / (rungs - 1)
        a, b = first(t), second(t)
        middle = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2)
        left, right = pairs[index % len(pairs)]
        for end, hue in ((a, left), (b, right)):
            points += _tube(
                lambda s, end=end, middle=middle: (
                    middle[0] + (end[0] - middle[0]) * s,
                    middle[1] + (end[1] - middle[1]) * s,
                    middle[2] + (end[2] - middle[2]) * s,
                ),
                0.04, 0.82, round(8 * q), 5, 0.1, hue,
            )
    return points


# name: (label, builder, half width, half height, long)
_SPECS: dict[str, tuple[str, Callable[[float], list[Point]], float, float, bool]] = {
    "branches": ("commit graph", _branches, 4.75, 1.85, True),
    "knot": ("trefoil knot", _knot, 3.75, 3.75, False),
    "donut": ("torus", _donut, 3.05, 3.05, False),
    "helix": ("double helix", _helix, 4.45, 1.4, True),
}
SHAPES = tuple(_SPECS)
DEFAULT_SHAPE = "branches"
_cache: dict[tuple[str, float], Shape] = {}
_ASPECT = 2.0  # terminal cells are about twice as tall as they are wide


def label(name: str) -> str:
    return _SPECS.get(name, _SPECS[DEFAULT_SHAPE])[0]


def _fit(name: str, width: int, height: int) -> tuple[float, bool]:
    """(rows per model unit, stand upright?) that make the shape fill a ``width`` x ``height`` tile."""
    _, _, half_width, half_height, long = _SPECS[name]
    upright = False
    if long:
        half_width += 0.3 * half_height  # room for the gentle yaw
        upright = height * _ASPECT > width  # a tall tile: stand the shape on its end
        if upright:
            half_width, half_height = half_height, half_width
    return min(width / (2 * _ASPECT * half_width), height / (2 * half_height)) * 0.94, upright


def shape(name: str, quality: float = 1.0) -> Shape:
    """Build (and cache) a shape. ``quality`` scales how densely it is sampled."""
    if name not in _SPECS:
        name = DEFAULT_SHAPE
    key = (name, quality)
    if key not in _cache:
        text, builder, half_width, half_height, long = _SPECS[name]
        _cache[key] = Shape(name, text, builder(quality), half_width, half_height, long)
    return _cache[key]


def fitted(name: str, width: int, height: int) -> Shape:
    """The shape, sampled densely enough for a tile of this size."""
    if name not in _SPECS:
        name = DEFAULT_SHAPE
    quality = round(max(0.5, min(1.5, _fit(name, width, height)[0] / 3.0)) * 4) / 4
    return shape(name, quality)


# ------------------------------------------------------------ renderer

_LIGHT = _norm((-0.45, 0.65, -0.62))  # from the surface towards the light; the viewer is at -z


def _rotation(model: Shape, t: float) -> tuple[float, ...]:
    """Row-major 3x3 rotation for time ``t``."""
    if model.long:
        # roll around the long axis, with a slow yaw so it is never seen flat-on
        roll, yaw = t * 0.8, 0.3 * math.sin(t * 0.4)
        cr, sr, cy, sy = math.cos(roll), math.sin(roll), math.cos(yaw), math.sin(yaw)
        return (cy, sy * sr, sy * cr, 0.0, cr, -sr, -sy, cy * sr, cy * cr)
    tilt, spin = t * 0.55, t * 0.8
    ca, sa, cb, sb = math.cos(tilt), math.sin(tilt), math.cos(spin), math.sin(spin)
    return (cb, 0.0, sb, sa * sb, ca, -sa * cb, -ca * sb, sa, ca * cb)


def render(model: Shape, width: int, height: int, t: float) -> tuple[list[str], list[int]]:
    """One frame: per-cell characters and colour indexes (``hue * LEVELS + level``, -1 = empty)."""
    size = width * height
    chars = [" "] * size
    colours = [-1] * size
    depth = [1e9] * size

    m00, m01, m02, m10, m11, m12, m20, m21, m22 = _rotation(model, t)
    scale, upright = _fit(model.name, width, height)
    if upright:  # quarter turn in the screen plane
        m00, m01, m02, m10, m11, m12 = -m10, -m11, -m12, m00, m01, m02
    lx, ly, lz = _LIGHT
    distance = max(model.half_width, model.half_height) * 3.2
    xscale = scale * _ASPECT
    cx, cy = width / 2.0, height / 2.0
    top = LEVELS - 1
    ramp = RAMP

    for x, y, z, nx, ny, nz, hue in model.points:
        rnz = m20 * nx + m21 * ny + m22 * nz
        if rnz > 0.12:  # facing away from the viewer
            continue
        rz = m20 * x + m21 * y + m22 * z
        f = distance / (distance + rz)
        col = int(cx + (m00 * x + m01 * y + m02 * z) * f * xscale)
        if col < 0 or col >= width:
            continue
        row = int(cy - (m10 * x + m11 * y + m12 * z) * f * scale)
        if row < 0 or row >= height:
            continue
        cell = row * width + col
        if rz >= depth[cell]:
            continue
        depth[cell] = rz
        light = (m00 * nx + m01 * ny + m02 * nz) * lx + (m10 * nx + m11 * ny + m12 * nz) * ly + rnz * lz
        level = int((0.1 + 0.9 * light) * top + 0.5) if light > 0 else 0
        if level > top:
            level = top
        chars[cell] = ramp[level]
        colours[cell] = hue * LEVELS + level
    return chars, colours


def colour_table() -> list[Style]:
    """Styles for every (hue, level) pair, from the active theme."""
    accents = p.ACCENTS
    count = len(accents)
    styles: list[Style] = []
    for hue in range(HUES):
        position = hue / HUES * count
        index = int(position)
        base = p.blend(accents[(index + 1) % count], accents[index % count], position - index)
        for level in range(LEVELS):
            brightness = level / (LEVELS - 1)
            colour = p.blend(base, p.SURFACE, 0.3 + 0.7 * brightness)
            if brightness > 0.8:
                colour = p.blend(p.TEXT, colour, (brightness - 0.8) * 1.6)
            styles.append(Style(color=colour, bgcolor=p.SURFACE, bold=brightness > 0.7))
    return styles


# -------------------------------------------------------------- widget


class ArtTile(Widget):
    """Plays a rotating 3D shape. Click it for the next shape."""

    DEFAULT_CSS = """
    ArtTile {
        background: $surface;
    }
    """
    FPS = 12

    class ShapeChanged(Message):
        def __init__(self, name: str) -> None:
            self.name = name
            super().__init__()

    def __init__(self, shape_name: str = DEFAULT_SHAPE, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self.shape_name = shape_name if shape_name in SHAPES else DEFAULT_SHAPE
        self.playing = True
        self._time = 0.0
        self._last = 0.0
        self._strips: list[Strip] = []
        self._styles: list[Style] = []
        self._blank = Style()

    def on_mount(self) -> None:
        self.retheme()
        self.set_interval(1 / self.FPS, self._step)

    def retheme(self) -> None:
        self._styles = colour_table()
        self._blank = Style(bgcolor=p.SURFACE)
        self._draw()

    def next_shape(self) -> str:
        index = SHAPES.index(self.shape_name)
        self.shape_name = SHAPES[(index + 1) % len(SHAPES)]
        self._draw()
        self.post_message(self.ShapeChanged(self.shape_name))
        return self.shape_name

    def on_click(self, event: events.Click) -> None:
        self.next_shape()

    def on_resize(self, event: events.Resize) -> None:
        self._draw()

    def _step(self) -> None:
        now = time.monotonic()
        elapsed, self._last = min(0.25, now - self._last), now
        if not self.playing:
            return
        self._time += elapsed
        self._draw()

    def _draw(self) -> None:
        width, height = self.size
        if width < 6 or height < 3 or not self._styles:
            self._strips = []
            return
        model = fitted(self.shape_name, width, height)
        chars, colours = render(model, width, height, self._time)
        styles, blank = self._styles, self._blank
        strips: list[Strip] = []
        for row in range(height):
            segments: list[Segment] = []
            start, stop = row * width, (row + 1) * width
            run_start, run_colour = start, colours[start]
            for cell in range(start + 1, stop + 1):
                colour = colours[cell] if cell < stop else -2  # -2 flushes the last run
                if colour != run_colour:
                    text = "".join(chars[run_start:cell])
                    segments.append(Segment(text, blank if run_colour < 0 else styles[run_colour]))
                    run_start, run_colour = cell, colour
            strips.append(Strip(segments, width))
        self._strips = strips
        self.refresh()

    def render_line(self, y: int) -> Strip:
        if y < len(self._strips):
            return self._strips[y]
        return Strip.blank(self.size.width, self._blank)

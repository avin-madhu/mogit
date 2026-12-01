"""Colour themes, shared by the Textual theme and the hand-drawn Rich output.

The module-level names (``BG``, ``TEXT``, ``BLUE``…) always hold the *active*
theme's colours.  Rendering code reads them at draw time (``p.TEXT``), so
``apply()`` followed by a repaint is all a theme switch needs.
"""

from __future__ import annotations

from dataclasses import dataclass

from textual.theme import Theme


@dataclass(frozen=True)
class Palette:
    name: str
    label: str
    blurb: str
    dark: bool
    bg: str
    surface: str
    panel: str
    border: str
    text: str
    muted: str
    faint: str
    blue: str  # primary accent: focus, keys, hashes
    purple: str
    green: str
    yellow: str
    orange: str
    red: str
    cyan: str

    @property
    def accents(self) -> tuple[str, ...]:
        return (self.blue, self.purple, self.red, self.orange, self.yellow, self.green, self.cyan)


PALETTES: dict[str, Palette] = {
    palette.name: palette
    for palette in (
        Palette(
            "midnight", "Midnight", "deep blue, the default", True,
            bg="#0d1017", surface="#12151f", panel="#191e2c", border="#2a3047",
            text="#cdd6f4", muted="#8189a8", faint="#4d5575",
            blue="#7aa2f7", purple="#bb9af7", green="#9ece6a", yellow="#e0af68",
            orange="#ff9e64", red="#f7768e", cyan="#7dcfff",
        ),
        Palette(
            "mocha", "Mocha", "soft pastels on warm dark", True,
            bg="#11111b", surface="#181825", panel="#1e1e2e", border="#313244",
            text="#cdd6f4", muted="#9399b2", faint="#585b70",
            blue="#89b4fa", purple="#cba6f7", green="#a6e3a1", yellow="#f9e2af",
            orange="#fab387", red="#f38ba8", cyan="#89dceb",
        ),
        Palette(
            "dracula", "Dracula", "purple and pink on slate", True,
            bg="#1e1f29", surface="#282a36", panel="#313442", border="#44475a",
            text="#f8f8f2", muted="#a9abc0", faint="#6272a4",
            blue="#bd93f9", purple="#ff79c6", green="#50fa7b", yellow="#f1fa8c",
            orange="#ffb86c", red="#ff5555", cyan="#8be9fd",
        ),
        Palette(
            "nord", "Nord", "cool arctic blues", True,
            bg="#242933", surface="#2e3440", panel="#3b4252", border="#4c566a",
            text="#eceff4", muted="#a3adc2", faint="#667189",
            blue="#88c0d0", purple="#b48ead", green="#a3be8c", yellow="#ebcb8b",
            orange="#d08770", red="#bf616a", cyan="#8fbcbb",
        ),
        Palette(
            "gruvbox", "Gruvbox", "retro earth tones", True,
            bg="#1d2021", surface="#282828", panel="#32302f", border="#504945",
            text="#ebdbb2", muted="#a89984", faint="#7c6f64",
            blue="#83a598", purple="#d3869b", green="#b8bb26", yellow="#fabd2f",
            orange="#fe8019", red="#fb4934", cyan="#8ec07c",
        ),
        Palette(
            "neon", "Neon", "synthwave glow", True,
            bg="#150d24", surface="#1c1230", panel="#261a40", border="#3d2a63",
            text="#f2e9ff", muted="#a394c9", faint="#65548f",
            blue="#36e0f9", purple="#ff7edb", green="#72f1b8", yellow="#fede5d",
            orange="#ff8b39", red="#fe4450", cyan="#03edf9",
        ),
        Palette(
            "phosphor", "Phosphor", "green CRT terminal", True,
            bg="#050a06", surface="#081009", panel="#0d1a0f", border="#1c3a21",
            text="#b6f5c0", muted="#5fae6e", faint="#2f6a3b",
            blue="#5fff9f", purple="#a5e86f", green="#39ff6a", yellow="#d7ff5f",
            orange="#ffc24b", red="#ff5f5f", cyan="#5fffd7",
        ),
        Palette(
            "paper", "Paper", "light, for bright rooms", False,
            bg="#f2efe9", surface="#faf8f4", panel="#e9e5dc", border="#cfc9bc",
            text="#2b2a33", muted="#6c6a76", faint="#a19d94",
            blue="#2f5fd0", purple="#7c3aed", green="#2f7d32", yellow="#a66a00",
            orange="#c2500a", red="#c62828", cyan="#0e7490",
        ),
    )
}

DEFAULT = "midnight"
NAMES = tuple(PALETTES)


def blend(colour: str, onto: str, amount: float) -> str:
    """Mix ``amount`` (0..1) of ``colour`` into ``onto``; both are #rrggbb."""
    mixed = (
        round(int(onto[i : i + 2], 16) + (int(colour[i : i + 2], 16) - int(onto[i : i + 2], 16)) * amount)
        for i in (1, 3, 5)
    )
    return "#" + "".join(f"{max(0, min(255, channel)):02x}" for channel in mixed)


# The active theme. Filled in by apply() below.
current = DEFAULT
BG = SURFACE = PANEL = BORDER = CURSOR = ""
TEXT = MUTED = FAINT = ""
BLUE = PURPLE = GREEN = YELLOW = ORANGE = RED = CYAN = ""
BLUE_TINT = PURPLE_TINT = GREEN_TINT = YELLOW_TINT = RED_TINT = MUTED_TINT = ""
ACCENTS: tuple[str, ...] = ()


def apply(name: str) -> Palette:
    """Make ``name`` the active theme (unknown names fall back to the default)."""
    global current, BG, SURFACE, PANEL, BORDER, CURSOR, TEXT, MUTED, FAINT
    global BLUE, PURPLE, GREEN, YELLOW, ORANGE, RED, CYAN, ACCENTS
    global BLUE_TINT, PURPLE_TINT, GREEN_TINT, YELLOW_TINT, RED_TINT, MUTED_TINT
    palette = PALETTES.get(name) or PALETTES[DEFAULT]
    current = palette.name
    BG, SURFACE, PANEL, BORDER = palette.bg, palette.surface, palette.panel, palette.border
    TEXT, MUTED, FAINT = palette.text, palette.muted, palette.faint
    BLUE, PURPLE, GREEN, YELLOW = palette.blue, palette.purple, palette.green, palette.yellow
    ORANGE, RED, CYAN = palette.orange, palette.red, palette.cyan
    ACCENTS = palette.accents
    CURSOR = blend(palette.blue, palette.surface, 0.16)
    # tints used as pill backgrounds
    tint = 0.18
    BLUE_TINT = blend(palette.blue, palette.surface, tint)
    PURPLE_TINT = blend(palette.purple, palette.surface, tint)
    GREEN_TINT = blend(palette.green, palette.surface, tint)
    YELLOW_TINT = blend(palette.yellow, palette.surface, tint)
    RED_TINT = blend(palette.red, palette.surface, tint)
    MUTED_TINT = blend(palette.muted, palette.surface, tint)
    return palette


def theme_name(name: str) -> str:
    """Name of the Textual theme registered for a palette."""
    return f"mogit-{name if name in PALETTES else DEFAULT}"


# Variables mogit's own CSS uses on top of Textual's; every theme sets them.
VARIABLE_DEFAULTS = {
    "mogit-border": PALETTES[DEFAULT].border,
    "mogit-muted": PALETTES[DEFAULT].muted,
    "mogit-faint": PALETTES[DEFAULT].faint,
}


def textual_theme(palette: Palette) -> Theme:
    return Theme(
        name=theme_name(palette.name),
        primary=palette.blue,
        secondary=palette.purple,
        accent=palette.purple,
        foreground=palette.text,
        background=palette.bg,
        surface=palette.surface,
        panel=palette.panel,
        success=palette.green,
        warning=palette.yellow,
        error=palette.red,
        dark=palette.dark,
        variables={
            "mogit-border": palette.border,
            "mogit-muted": palette.muted,
            "mogit-faint": palette.faint,
            "border": palette.blue,
            "border-blurred": palette.border,
            "footer-background": palette.panel,
            "footer-foreground": palette.muted,
            "footer-key-foreground": palette.blue,
            "footer-key-background": palette.panel,
            "footer-description-foreground": palette.muted,
            "footer-description-background": palette.panel,
            "footer-item-background": palette.panel,
            "scrollbar": palette.border,
            "scrollbar-hover": palette.faint,
            "scrollbar-active": palette.blue,
            "scrollbar-background": palette.surface,
            "scrollbar-background-hover": palette.surface,
            "scrollbar-background-active": palette.surface,
            "input-cursor-background": palette.text,
            "input-cursor-foreground": palette.bg,
            "input-selection-background": f"{palette.blue} 35%",
        },
    )


THEMES = [textual_theme(palette) for palette in PALETTES.values()]

apply(DEFAULT)

"""One palette, shared by the Textual theme and the hand-drawn Rich output."""

from __future__ import annotations

from textual.theme import Theme

BG = "#0d1017"
SURFACE = "#12151f"
PANEL = "#191e2c"
BORDER = "#2a3047"
CURSOR = "#222a42"

TEXT = "#cdd6f4"
MUTED = "#8189a8"
FAINT = "#4d5575"

BLUE = "#7aa2f7"
PURPLE = "#bb9af7"
GREEN = "#9ece6a"
YELLOW = "#e0af68"
ORANGE = "#ff9e64"
RED = "#f7768e"
CYAN = "#7dcfff"

# dark tints used as pill backgrounds
BLUE_TINT = "#1d2947"
PURPLE_TINT = "#2b2545"
GREEN_TINT = "#1f2e22"
YELLOW_TINT = "#383020"
RED_TINT = "#3b1f2b"
MUTED_TINT = "#232838"

THEME = Theme(
    name="mogit",
    primary=BLUE,
    secondary=PURPLE,
    accent=PURPLE,
    foreground=TEXT,
    background=BG,
    surface=SURFACE,
    panel=PANEL,
    success=GREEN,
    warning=YELLOW,
    error=RED,
    dark=True,
    variables={
        "border": BLUE,
        "border-blurred": BORDER,
        "footer-background": PANEL,
        "footer-foreground": MUTED,
        "footer-key-foreground": BLUE,
        "footer-key-background": PANEL,
        "footer-description-foreground": MUTED,
        "footer-description-background": PANEL,
        "footer-item-background": PANEL,
        "scrollbar": BORDER,
        "scrollbar-hover": FAINT,
        "scrollbar-active": BLUE,
        "scrollbar-background": SURFACE,
        "scrollbar-background-hover": SURFACE,
        "scrollbar-background-active": SURFACE,
        "input-cursor-background": TEXT,
        "input-cursor-foreground": BG,
        "input-selection-background": f"{BLUE} 35%",
    },
)
